from __future__ import annotations

import shutil
import tempfile
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from audio_engine import (
    KEYS, asset_id, create_master, detect_key, expected_asset_hash, key_mode_mismatch, master_status,
    read_settings, render_transposed, replace_asset_transaction,
    recover_pending_transaction, transpose_semitones, validate_audio, write_settings,
    sha256_file,
)

APP_NAME = "Casa Pâinii Music Prep"
DEFAULT_AUDIO = Path.home() / "Desktop/ProPresenter/Media/Assets/intro sound.mp3"


class MusicPrep:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("800x820")
        self.root.minsize(700, 760)
        self.root.configure(bg="#101722")
        settings = read_settings()
        self.audio_path = Path(settings.get("audio_path", str(DEFAULT_AUDIO))).expanduser()
        raw_assets = settings.get("assets", [])
        self.asset_paths = []
        if isinstance(raw_assets, list):
            for item in raw_assets:
                try:
                    candidate = Path(item).expanduser()
                    if candidate.suffix.lower() == ".mp3" and not any(
                        existing.resolve() == candidate.resolve() for existing in self.asset_paths
                    ):
                        self.asset_paths.append(candidate)
                except (TypeError, ValueError):
                    pass
        if self.audio_path.suffix.lower() == ".mp3" and self.audio_path not in self.asset_paths:
            self.asset_paths.insert(0, self.audio_path)
        per_asset = settings.get("asset_keys", {})
        saved = per_asset.get(asset_id(self.audio_path), {}) if isinstance(per_asset, dict) else {}
        saved_key = saved.get("key", "C Major")
        self.original_key = tk.StringVar(value=saved_key if saved_key in KEYS else "C Major")
        self.key_confirmed = bool(saved.get("confirmed")) and saved_key in KEYS
        self.target_key = tk.StringVar(value="D Major")
        self.busy = False
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build()
        self._refresh_asset_list()
        self._refresh_path()

    def _on_close(self):
        if self.busy:
            messagebox.showwarning(APP_NAME, "Audio processing is still running. Please wait until it finishes before closing the app.")
            return
        self.root.destroy()

    def _build(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground="#202b3a", background="#202b3a", foreground="#f4f7fb")
        style.configure("TButton", font=("Helvetica Neue", 11), padding=9)
        style.configure("Accent.TButton", font=("Helvetica Neue", 12, "bold"), padding=14,
                        background="#f28c28", foreground="#101722")
        style.map("Accent.TButton", background=[("active", "#ffad55")])
        outer = tk.Frame(self.root, bg="#101722", padx=28, pady=22)
        outer.pack(fill="both", expand=True)
        self._text(outer, "CASA PÂINII", 11, "#f28c28", True).pack(anchor="w")
        self._text(outer, "Music Prep", 29, "#ffffff", True).pack(anchor="w", pady=(3, 0))
        self._text(outer, "Prepare the Sunday intro and safely update its existing ProPresenter media.", 11, "#aab7c7").pack(anchor="w", pady=(5, 18))

        file_box = self._panel(outer)
        file_box.pack(fill="x", pady=(0, 12))
        file_inner = tk.Frame(file_box, bg="#1a2635", padx=16, pady=14)
        file_inner.pack(fill="x")
        self._text(file_inner, "PROPRESENTER MP3", 9, "#f28c28", True).pack(anchor="w")
        self.path_label = self._text(file_inner, "", 10, "#ffffff")
        self.path_label.pack(anchor="w", pady=(7, 9))
        asset_row = tk.Frame(file_inner, bg="#1a2635")
        asset_row.pack(fill="x", pady=(0, 8))
        self.asset_list = tk.Listbox(asset_row, height=5, bg="#202b3a", fg="#f4f7fb",
                                     selectbackground="#f28c28", selectforeground="#101722",
                                     relief="flat", highlightthickness=0, font=("Helvetica Neue", 10))
        self.asset_list.pack(side="left", fill="both", expand=True)
        self.asset_list.bind("<<ListboxSelect>>", self._on_asset_selected)
        asset_actions = tk.Frame(asset_row, bg="#1a2635")
        asset_actions.pack(side="left", padx=(10, 0), fill="y")
        self.add_button = ttk.Button(asset_actions, text="Add MP3s…", command=self._add_assets)
        self.add_button.pack(fill="x", pady=(0, 6))
        self.scan_button = ttk.Button(asset_actions, text="Scan folder…", command=self._scan_folder)
        self.scan_button.pack(fill="x")
        row = tk.Frame(file_inner, bg="#1a2635")
        row.pack(fill="x")
        self.path_status = self._text(row, "", 9, "#aab7c7")
        self.path_status.pack(side="left")

        master_box = self._panel(outer)
        master_box.pack(fill="x", pady=(0, 12))
        master_inner = tk.Frame(master_box, bg="#1a2635", padx=16, pady=13)
        master_inner.pack(fill="x")
        self._text(master_inner, "ORIGINAL MASTER", 9, "#f28c28", True).pack(anchor="w")
        self.master_status = self._text(master_inner, "", 10, "#ffffff")
        self.master_status.pack(anchor="w", pady=(6, 8))
        self.master_button = ttk.Button(master_inner, text="Set Original Master…", command=self._set_master)
        self.master_button.pack(anchor="w")

        columns = tk.Frame(outer, bg="#101722")
        columns.pack(fill="x", pady=(0, 12))
        left = self._panel(columns)
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        right = self._panel(columns)
        right.pack(side="left", fill="both", expand=True, padx=(6, 0))
        lp = tk.Frame(left, bg="#1a2635", padx=15, pady=15)
        lp.pack(fill="both", expand=True)
        rp = tk.Frame(right, bg="#1a2635", padx=15, pady=15)
        rp.pack(fill="both", expand=True)
        self._text(lp, "ORIGINAL KEY", 9, "#aab7c7", True).pack(anchor="w")
        self.original_combo = ttk.Combobox(lp, textvariable=self.original_key, values=KEYS, state="readonly")
        self.original_combo.pack(fill="x", pady=(8, 8))
        self.detect_button = ttk.Button(lp, text="Detect key from master", command=self._detect)
        self.detect_button.pack(fill="x")
        self.detect_hint = self._text(lp, "Detection is an estimate. Verify by ear and correct it manually.", 8, "#aab7c7")
        self.detect_hint.pack(anchor="w", pady=(8, 0))
        self.key_confirm_button = ttk.Button(lp, text="Confirm original key", command=self._confirm_original_key)
        self.key_confirm_button.pack(fill="x", pady=(8, 0))
        self.key_confirmation_label = self._text(lp, "", 8, "#ffb45c")
        self.key_confirmation_label.pack(anchor="w", pady=(5, 0))
        self._text(rp, "SUNDAY'S FIRST SONG", 9, "#aab7c7", True).pack(anchor="w")
        self.target_combo = ttk.Combobox(rp, textvariable=self.target_key, values=KEYS, state="readonly")
        self.target_combo.pack(fill="x", pady=(8, 8))
        self.shift_label = self._text(rp, "", 13, "#f28c28", True)
        self.shift_label.pack(anchor="w", pady=(8, 0))
        self.original_key.trace_add("write", self._on_original_key_changed)
        self.target_key.trace_add("write", self._update_shift)

        self._text(outer, "SAFETY", 9, "#f28c28", True).pack(anchor="w", pady=(4, 5))
        self._text(outer, "The original master is never overwritten. The app checks for unexpected changes and keeps one recovery copy before replacing the ProPresenter file.", 9, "#aab7c7").pack(anchor="w", pady=(0, 10))
        self.generate_button = ttk.Button(outer, text="Generate & Update ProPresenter", style="Accent.TButton", command=self._generate)
        self.generate_button.pack(fill="x", pady=(3, 10))
        self.status = self._text(outer, "Choose your MP3 and set its original master to begin.", 10, "#aab7c7")
        self.status.pack(anchor="w", pady=(5, 8))
        self._text(outer, "ProPresenter may cache audio already loaded in memory. Always verify playback before service; a media reload or restart may be required.", 9, "#8291a4").pack(anchor="w", pady=(8, 0))

    def _text(self, parent, text, size, color, bold=False):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Helvetica Neue", size, "bold" if bold else "normal"),
                        wraplength=660, justify="left")

    def _panel(self, parent):
        return tk.Frame(parent, bg="#1a2635", highlightbackground="#2c3b4e", highlightthickness=1)

    def _refresh_path(self):
        self.path_label.config(text=str(self.audio_path))
        exists = self.audio_path.is_file()
        self.path_status.config(text="File found" if exists else "File not found — choose it",
                                fg="#72d69a" if exists else "#ffb45c")
        master, manifest = master_status(self.audio_path)
        if manifest:
            self.master_status.config(text=f"Protected master ready · {master.name}", fg="#72d69a")
            self.master_button.config(state="disabled", text="Original Master Protected")
            self.key_confirm_button.config(state="normal")
            warning = recover_pending_transaction(self.audio_path, manifest)
            if warning:
                self.status.config(text=warning, fg="#ffb45c")
        else:
            self.key_confirmed = False
            self.master_status.config(text="No verified master for this MP3. Set one before generating.", fg="#ffb45c")
            self.master_button.config(state="normal", text="Set Original Master…")
            self.key_confirm_button.config(state="disabled")
        self._update_key_confirmation()
        self._update_shift()

    def _update_key_confirmation(self):
        if self.key_confirmed:
            self.key_confirmation_label.config(text=f"Verified original key: {self.original_key.get()}", fg="#72d69a")
            self.key_confirm_button.config(text="Original key verified")
        else:
            self.key_confirmation_label.config(text="Original key has not been confirmed.", fg="#ffb45c")
            self.key_confirm_button.config(text="Confirm original key")

    def _on_original_key_changed(self, *_):
        self.key_confirmed = False
        self._update_key_confirmation()
        self._update_shift()

    def _confirm_original_key(self):
        if not master_status(self.audio_path)[1]:
            messagebox.showwarning(APP_NAME, "Set the original master before confirming its key.")
            return
        try:
            from audio_engine import key_parts
            key_parts(self.original_key.get())
        except ValueError as error:
            messagebox.showerror(APP_NAME, str(error))
            return
        self.key_confirmed = True
        settings = read_settings()
        asset_keys = settings.get("asset_keys")
        if not isinstance(asset_keys, dict):
            asset_keys = {}
            settings["asset_keys"] = asset_keys
        asset_keys[asset_id(self.audio_path)] = {"key": self.original_key.get(), "confirmed": True}
        settings["audio_path"] = str(self.audio_path)
        write_settings(settings)
        self._update_key_confirmation()
        self.status.config(text=f"Original key confirmed: {self.original_key.get()}.", fg="#72d69a")

    def _save_asset_settings(self):
        settings = read_settings()
        settings["assets"] = [str(path) for path in self.asset_paths]
        settings["audio_path"] = str(self.audio_path)
        write_settings(settings)

    def _refresh_asset_list(self):
        self.asset_list.delete(0, tk.END)
        for path in self.asset_paths:
            marker = "  ✓" if path.is_file() else "  (missing)"
            # Include the parent folder so same-named assets remain distinguishable.
            self.asset_list.insert(tk.END, f"{path.name}  —  {path.parent.name}{marker}")
        selected_index = next((i for i, path in enumerate(self.asset_paths)
                               if path.expanduser().resolve() == self.audio_path.expanduser().resolve()), None)
        if selected_index is not None:
            self.asset_list.selection_set(selected_index)
            self.asset_list.activate(selected_index)

    def _register_asset(self, path: Path):
        path = Path(path).expanduser()
        if path.suffix.lower() != ".mp3" or not path.is_file():
            return False
        canonical = path.resolve()
        if not any(existing.resolve() == canonical for existing in self.asset_paths):
            self.asset_paths.append(path)
        return True

    def _add_assets(self):
        selected = filedialog.askopenfilenames(
            title="Add ProPresenter MP3 assets",
            filetypes=[("MP3 audio", "*.mp3")]
        )
        if not selected:
            return
        added = 0
        for item in selected:
            added += int(self._register_asset(Path(item)))
        if added:
            self._save_asset_settings()
            self._refresh_asset_list()
            self.status.config(text=f"Added {added} MP3 asset(s). Select one from the list to prepare it.", fg="#72d69a")

    def _scan_folder(self):
        folder = filedialog.askdirectory(title="Choose a ProPresenter media folder")
        if not folder:
            return
        candidates = sorted(Path(folder).glob("*.mp3"), key=lambda item: item.name.casefold())
        added = sum(int(self._register_asset(item)) for item in candidates)
        self._save_asset_settings()
        self._refresh_asset_list()
        if added:
            self.status.config(text=f"Found and added {added} MP3 asset(s) from {folder}.", fg="#72d69a")
        else:
            self.status.config(text="No new MP3 files were found in that folder.", fg="#aab7c7")

    def _on_asset_selected(self, _event=None):
        selection = self.asset_list.curselection()
        if not selection:
            return
        new_path = self.asset_paths[selection[0]]
        if new_path.expanduser().resolve() == self.audio_path.expanduser().resolve():
            return
        self.audio_path = new_path
        settings = read_settings()
        asset_keys = settings.get("asset_keys", {})
        saved = asset_keys.get(asset_id(self.audio_path), {}) if isinstance(asset_keys, dict) else {}
        saved_key = saved.get("key", "C Major")
        self.original_key.set(saved_key if saved_key in KEYS else "C Major")
        self.key_confirmed = bool(saved.get("confirmed")) and saved_key in KEYS
        self.detect_hint.config(text="Verify this asset's original key. Detection is only a suggestion.")
        self._save_asset_settings()
        self._refresh_path()

    def _choose_file(self):
        # Backwards-compatible helper for the saved single-file setting.
        self._add_assets()

    def _set_master(self):
        if not self.audio_path.is_file():
            messagebox.showerror(APP_NAME, "Choose an existing MP3 first.")
            return
        if master_status(self.audio_path)[1]:
            messagebox.showinfo(APP_NAME, "A protected original master already exists for this asset.")
            return
        confirm = messagebox.askyesno(APP_NAME,
            "Create a protected original master from this exact MP3?\n\n"
            f"{self.audio_path}\n\n"
            "Only do this if the file is the untouched, original intro. "
            "The app will use this copy for every future Sunday and will never overwrite it.")
        if not confirm:
            return
        def task():
            return create_master(self.audio_path)
        def done(result, error):
            self._set_busy(False, "")
            if error:
                self._finish(None, error)
                return
            settings = read_settings()
            settings["audio_path"] = str(self.audio_path)
            settings["original_key"] = self.original_key.get()
            write_settings(settings)
            self._refresh_path()
            self.status.config(text="Original master created and protected. Detect or enter its key.", fg="#72d69a")
        self._background(task, done)

    def _update_shift(self, *_):
        try:
            shift = transpose_semitones(self.original_key.get(), self.target_key.get())
            self.shift_label.config(text="No pitch change needed" if shift == 0 else
                                    f"{shift:+d} semitone" + ("" if abs(shift) == 1 else "s"), fg="#f28c28")
        except ValueError:
            self.shift_label.config(text="Choose valid keys", fg="#ff8888")
        else:
            if key_mode_mismatch(self.original_key.get(), self.target_key.get()):
                source_mode = self.original_key.get().rsplit(" ", 1)[1]
                self.shift_label.config(text=f"{self.shift_label.cget('text')} · keeps {source_mode} mode", fg="#ffb45c")

    def _set_busy(self, busy, text):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.generate_button.config(state=state)
        self.detect_button.config(state=state)
        self.key_confirm_button.config(state="disabled" if busy or not master_status(self.audio_path)[1] else "normal")
        self.add_button.config(state=state)
        self.scan_button.config(state=state)
        self.asset_list.config(state="disabled" if busy else "normal")
        self.master_button.config(state="disabled" if busy or master_status(self.audio_path)[1] else "normal")
        self.status.config(text=text, fg="#f2a34b" if busy else "#aab7c7")

    def _background(self, task, callback):
        if self.busy:
            return
        self._set_busy(True, "Working… please keep the app open.")
        def worker():
            try:
                result = task()
                self.root.after(0, lambda: callback(result, None))
            except Exception as error:
                self.root.after(0, lambda message=str(error): callback(None, message))
        threading.Thread(target=worker, daemon=True).start()

    def _finish(self, result, error):
        self._set_busy(False, "")
        if error:
            self.status.config(text=error, fg="#ff8888")
            messagebox.showerror(APP_NAME, error)
        else:
            self.status.config(text=result, fg="#72d69a")
            self._refresh_path()

    def _detect(self):
        master, manifest = master_status(self.audio_path)
        if not manifest:
            messagebox.showwarning(APP_NAME, "Set the original master first. Key detection must analyze the protected original, not last Sunday's transposed file.")
            return
        def task():
            return detect_key(master)
        def done(result, error):
            self._set_busy(False, "")
            if error:
                self._finish(None, error)
                return
            key, confidence = result
            self.original_key.set(key)
            self.key_confirmed = False
            self.detect_hint.config(text=f"Master estimate: {key} · {confidence} confidence. Verify by ear, then confirm.")
            self._update_key_confirmation()
            self.status.config(text=f"Key detection suggests {key}. Confirm it after checking by ear.", fg="#72d69a")
        self._background(task, done)

    def _generate(self):
        master, manifest = master_status(self.audio_path)
        if not self.audio_path.is_file():
            messagebox.showerror(APP_NAME, f"MP3 not found:\n{self.audio_path}")
            return
        if not manifest:
            messagebox.showerror(APP_NAME, "No verified original master exists. Set the original master first.")
            return
        if not self.key_confirmed:
            messagebox.showwarning(APP_NAME, "Confirm the original key first. Automatic detection is only a suggestion.")
            return
        try:
            original, target = self.original_key.get(), self.target_key.get()
            shift = transpose_semitones(original, target)
        except ValueError as error:
            messagebox.showerror(APP_NAME, str(error))
            return
        question = (f"Update this existing ProPresenter asset?\n\n{self.audio_path}\n\n"
                    f"{original} → {target} ({shift:+d} semitones)\n\n"
                    "The render will be generated from the protected original master. "
                    "A recovery copy of the current file will be saved before replacement.")
        if not messagebox.askyesno(APP_NAME, question):
            return
        if key_mode_mismatch(original, target):
            source_mode = original.rsplit(" ", 1)[1]
            target_mode = target.rsplit(" ", 1)[1]
            proceed = messagebox.askyesno(
                APP_NAME,
                f"Mode warning: {original} → {target} changes the tonic, but pitch shifting cannot change "
                f"the intro's {source_mode} harmony into {target_mode}.\n\n"
                "The intro will keep its original mode. Continue anyway?"
            )
            if not proceed:
                return
        settings = read_settings()
        settings["audio_path"] = str(self.audio_path)
        settings["original_key"] = original
        write_settings(settings)

        def task():
            current_manifest = master_status(self.audio_path)[1]
            if not current_manifest:
                raise RuntimeError("The protected original master is missing or has changed. No update was made.")
            warning = recover_pending_transaction(self.audio_path, current_manifest)
            if warning and "needs attention" in warning:
                raise RuntimeError(warning)
            if sha256_file(self.audio_path) != expected_asset_hash(current_manifest):
                raise RuntimeError("The ProPresenter MP3 was changed outside this app. Nothing was replaced; inspect it before proceeding.")
            with tempfile.TemporaryDirectory(prefix="casa-painii-output-") as work:
                if shift == 0:
                    rendered = Path(work) / "validated-output.mp3"
                    shutil.copy2(master, rendered)
                    validate_audio(rendered)
                else:
                    rendered = render_transposed(master, shift, Path(work))
                replace_asset_transaction(rendered, self.audio_path, current_manifest)
            return f"Updated successfully: {original} → {target} ({shift:+d} semitones). Recovery copy saved."
        self._background(task, self._finish)


if __name__ == "__main__":
    root = tk.Tk()
    MusicPrep(root)
    root.mainloop()

import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import imageio_ffmpeg
import librosa
import numpy as np
import soundfile as sf

APP_NAME = "Casa Pâinii Music Prep"
DEFAULT_AUDIO = Path.home() / "Desktop/ProPresenter/Media/Assets/intro sound.mp3"
APP_DATA = Path.home() / "Library/Application Support/CasaPainiiMusicPrep"
MASTER_DIR = APP_DATA / "Master"
MASTER_FILE = MASTER_DIR / "intro sound original.mp3"
SETTINGS_FILE = APP_DATA / "settings.json"

NOTES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]
KEYS = [f"{n} Major" for n in NOTES] + [f"{n} Minor" for n in NOTES]
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def read_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def write_settings(original_key, audio_path):
    APP_DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps({
        "original_key": original_key,
        "audio_path": str(audio_path)
    }, indent=2))


def key_parts(key):
    note, mode = key.rsplit(" ", 1)
    return NOTES.index(note), mode


def transpose_semitones(source_key, target_key):
    source_note, _ = key_parts(source_key)
    target_note, _ = key_parts(target_key)
    # Choose the shortest chromatic move. This keeps changes within +/- 6 semitones.
    return (target_note - source_note + 6) % 12 - 6


def detect_key(audio_path):
    y, sr = librosa.load(str(audio_path), sr=22050, mono=True, duration=180)
    if len(y) < sr * 5:
        raise ValueError("The intro is shorter than five seconds; automatic key detection may not be reliable.")
    harmonic = librosa.effects.harmonic(y)
    chroma = librosa.feature.chroma_cqt(y=harmonic, sr=sr, hop_length=1024)
    profile = np.mean(chroma, axis=1)
    profile = (profile - profile.mean()) / (profile.std() + 1e-9)

    candidates = []
    for mode, template in (("Major", MAJOR_PROFILE), ("Minor", MINOR_PROFILE)):
        template = (template - template.mean()) / (template.std() + 1e-9)
        for tonic in range(12):
            score = float(np.corrcoef(profile, np.roll(template, tonic))[0, 1])
            candidates.append((score, f"{NOTES[tonic]} {mode}"))
    candidates.sort(reverse=True)
    best_score, best_key = candidates[0]
    gap = best_score - candidates[1][0]
    confidence = "Higher" if gap >= 0.08 else "Medium" if gap >= 0.035 else "Low"
    return best_key, confidence


def encode_mp3(wav_path, mp3_path):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path), "-codec:a", "libmp3lame", "-q:a", "2",
        "-map_metadata", "-1", str(mp3_path)
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-1000:] or "MP3 encoding failed.")


def atomic_replace(source, destination):
    destination = Path(destination)
    if not destination.is_file():
        raise FileNotFoundError(f"ProPresenter asset does not exist: {destination}")
    if not os.access(destination.parent, os.W_OK):
        raise PermissionError(f"No write permission for folder: {destination.parent}")
    fd, temporary = tempfile.mkstemp(prefix=".intro-transpose-", suffix=".mp3", dir=destination.parent)
    os.close(fd)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def render_transposed(master, output, semitones):
    audio, sr = librosa.load(str(master), sr=None, mono=False)
    shifted = librosa.effects.pitch_shift(y=audio, sr=sr, n_steps=semitones)
    with tempfile.TemporaryDirectory(prefix="casa-painii-render-") as work:
        wav = Path(work) / "transposed.wav"
        mp3 = Path(work) / "transposed.mp3"
        sf.write(str(wav), shifted.T if shifted.ndim == 2 else shifted, sr, subtype="PCM_24")
        encode_mp3(wav, mp3)
        info = sf.info(str(wav))
        if info.frames < 1 or not mp3.is_file() or mp3.stat().st_size < 1024:
            raise RuntimeError("The rendered audio did not pass validation. The ProPresenter file was not changed.")
        atomic_replace(mp3, output)


class MusicPrep:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("720x660")
        self.root.minsize(650, 610)
        self.root.configure(bg="#101722")
        settings = read_settings()
        self.audio_path = Path(settings.get("audio_path", str(DEFAULT_AUDIO))).expanduser()
        self.original_key = tk.StringVar(value=settings.get("original_key", "C Major"))
        self.target_key = tk.StringVar(value="D Major")
        self.busy = False
        self._build()
        self._refresh_path()
        self._update_shift()

    def _build(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground="#202b3a", background="#202b3a", foreground="#f4f7fb")
        style.configure("TButton", font=("Helvetica Neue", 11), padding=9)
        style.configure("Accent.TButton", font=("Helvetica Neue", 12, "bold"), padding=14,
                        background="#f28c28", foreground="#101722")
        style.map("Accent.TButton", background=[("active", "#ffad55")])

        outer = tk.Frame(self.root, bg="#101722", padx=28, pady=24)
        outer.pack(fill="both", expand=True)
        self._text(outer, "CASA PÂINII", 11, "#f28c28", True).pack(anchor="w")
        self._text(outer, "Music Prep", 29, "#ffffff", True).pack(anchor="w", pady=(3, 0))
        self._text(outer, "Transpose the Sunday intro and update its existing ProPresenter media file.", 11, "#aab7c7").pack(anchor="w", pady=(5, 20))

        file_box = self._panel(outer)
        file_box.pack(fill="x", pady=(0, 12))
        file_inner = tk.Frame(file_box, bg="#1a2635", padx=16, pady=14)
        file_inner.pack(fill="x")
        self._text(file_inner, "PROPRESENTER ASSET", 9, "#f28c28", True).pack(anchor="w")
        self.path_label = self._text(file_inner, "", 10, "#ffffff")
        self.path_label.pack(anchor="w", pady=(7, 9))
        file_row = tk.Frame(file_inner, bg="#1a2635")
        file_row.pack(fill="x")
        ttk.Button(file_row, text="Choose MP3…", command=self._choose_file).pack(side="left")
        self.path_status = self._text(file_row, "", 9, "#aab7c7")
        self.path_status.pack(side="left", padx=12)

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
        self.detect_button = ttk.Button(lp, text="Detect original key", command=self._detect)
        self.detect_button.pack(fill="x")
        self.detect_hint = self._text(lp, "Detection is an estimate. Verify it by ear and correct it if needed.", 8, "#aab7c7")
        self.detect_hint.pack(anchor="w", pady=(8, 0))

        self._text(rp, "SUNDAY'S FIRST SONG", 9, "#aab7c7", True).pack(anchor="w")
        self.target_combo = ttk.Combobox(rp, textvariable=self.target_key, values=KEYS, state="readonly")
        self.target_combo.pack(fill="x", pady=(8, 8))
        self.shift_label = self._text(rp, "", 13, "#f28c28", True)
        self.shift_label.pack(anchor="w", pady=(8, 0))
        self.original_key.trace_add("write", self._update_shift)
        self.target_key.trace_add("write", self._update_shift)

        self.master_hint = self._text(outer, "", 9, "#aab7c7")
        self.master_hint.pack(anchor="w", pady=(2, 10))
        self.generate_button = ttk.Button(outer, text="Generate & Update ProPresenter", style="Accent.TButton", command=self._generate)
        self.generate_button.pack(fill="x", pady=(3, 10))
        self.status = self._text(outer, "Ready. Choose Sunday's target key.", 10, "#aab7c7")
        self.status.pack(anchor="w", pady=(5, 8))
        self._text(outer, "Note: ProPresenter may cache imported audio. After replacing the file, verify playback; a media reload or ProPresenter restart may be needed.", 9, "#8291a4").pack(anchor="w", pady=(8, 0))

    def _text(self, parent, text, size, color, bold=False):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Helvetica Neue", size, "bold" if bold else "normal"),
                        wraplength=620, justify="left")

    def _panel(self, parent):
        return tk.Frame(parent, bg="#1a2635", highlightbackground="#2c3b4e", highlightthickness=1)

    def _refresh_path(self):
        self.path_label.config(text=str(self.audio_path))
        exists = self.audio_path.is_file()
        self.path_status.config(text="File found" if exists else "File not found — choose it",
                                fg="#72d69a" if exists else "#ffb45c")
        self.master_hint.config(text="Private original master is ready." if MASTER_FILE.exists()
                                else "The app will save a pristine master on first successful update.")

    def _choose_file(self):
        selected = filedialog.askopenfilename(title="Select intro sound.mp3",
                    filetypes=[("MP3 audio", "*.mp3"), ("All files", "*.*")])
        if selected:
            self.audio_path = Path(selected)
            self._refresh_path()
            write_settings(self.original_key.get(), self.audio_path)

    def _update_shift(self, *_):
        try:
            shift = transpose_semitones(self.original_key.get(), self.target_key.get())
            self.shift_label.config(text="No pitch change needed" if shift == 0 else
                                    f"{shift:+d} semitone" + ("" if abs(shift) == 1 else "s"))
        except (ValueError, IndexError):
            self.shift_label.config(text="Choose both keys")

    def _set_busy(self, busy, text):
        self.busy = busy
        self.generate_button.config(state="disabled" if busy else "normal")
        self.detect_button.config(state="disabled" if busy else "normal")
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
        if not self.audio_path.is_file():
            messagebox.showerror(APP_NAME, f"MP3 not found:\n{self.audio_path}")
            return
        def task():
            return detect_key(self.audio_path)
        def done(result, error):
            self._set_busy(False, "")
            if error:
                self._finish(None, error)
                return
            key, confidence = result
            self.original_key.set(key)
            self.detect_hint.config(text=f"Estimated: {key} · {confidence} confidence. Please verify by ear.")
            write_settings(key, self.audio_path)
            self.status.config(text=f"Key detection suggests {key}. Check it before generating.", fg="#72d69a")
        self._background(task, done)

    def _generate(self):
        if not self.audio_path.is_file():
            messagebox.showerror(APP_NAME, f"MP3 not found:\n{self.audio_path}")
            return
        if not self.audio_path.name.lower().endswith(".mp3"):
            messagebox.showerror(APP_NAME, "Please select an MP3 file.")
            return
        original = self.original_key.get()
        target = self.target_key.get()
        shift = transpose_semitones(original, target)
        question = (f"Replace the existing ProPresenter asset?\n\n{self.audio_path}\n\n"
                    f"{original} → {target} ({shift:+d} semitones)\n\n"
                    "The app will render from its pristine master and keep the same filename and path.")
        if not messagebox.askyesno(APP_NAME, question):
            return

        def task():
            APP_DATA.mkdir(parents=True, exist_ok=True)
            MASTER_DIR.mkdir(parents=True, exist_ok=True)
            if not MASTER_FILE.exists():
                shutil.copy2(self.audio_path, MASTER_FILE)
            if shift == 0:
                atomic_replace(MASTER_FILE, self.audio_path)
            else:
                render_transposed(MASTER_FILE, self.audio_path, shift)
            write_settings(original, self.audio_path)
            return f"Updated successfully: {original} → {target} ({shift:+d} semitones)."
        self._background(task, self._finish)


if __name__ == "__main__":
    root = tk.Tk()
    MusicPrep(root)
    root.mainloop()

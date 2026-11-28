from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import audio_engine as engine

app = FastAPI(title="Casa Pâinii Music Prep")
selected_path: Path | None = None
preview_path: Path | None = None
preview_asset: str | None = None
preview_signature: tuple[str, str, str] | None = None
DEFAULT_AUDIO = Path.home() / "Desktop/ProPresenter/Media/Assets/intro sound.mp3"


class PickRequest(BaseModel):
    mode: str


class PathRequest(BaseModel):
    path: str


class KeyRequest(BaseModel):
    path: str
    field: str
    value: str


def settings() -> dict:
    return engine.read_settings()


def save_settings(data: dict) -> None:
    engine.write_settings(data)


def current_path() -> Path:
    global selected_path
    if selected_path is None:
        saved_path = settings().get("audio_path", str(DEFAULT_AUDIO))
        if not isinstance(saved_path, str) or not saved_path:
            saved_path = str(DEFAULT_AUDIO)
        selected_path = Path(saved_path).expanduser()
    return selected_path


def registered_assets() -> list[Path]:
    """Return registered, existing MP3s; reject symlinks before resolving them."""
    saved = settings()
    candidates = saved.get("assets", [])
    if not isinstance(candidates, list):
        candidates = []
    if saved.get("audio_path"):
        candidates = [*candidates, saved["audio_path"]]
    selected = current_path()
    if selected:
        candidates.append(str(selected))

    result: list[Path] = []
    for value in candidates:
        try:
            candidate = Path(value).expanduser()
            if candidate.is_symlink() or candidate.suffix.lower() != ".mp3" or not candidate.is_file():
                continue
            resolved = candidate.resolve()
            if resolved not in result:
                result.append(resolved)
        except (OSError, TypeError, ValueError):
            continue
    return result


def require_current() -> Path:
    path = current_path()
    if path.is_symlink() or path.suffix.lower() != ".mp3" or not path.is_file():
        raise HTTPException(400, "The selected MP3 is missing or is not a supported file.")
    return path.resolve()


def key_data(path: Path) -> tuple[dict, str]:
    saved = settings()
    asset_key = engine.asset_id(path)
    original_rows = saved.get("asset_keys", {})
    target_rows = saved.get("target_keys", {})
    if not isinstance(original_rows, dict):
        original_rows = {}
    if not isinstance(target_rows, dict):
        target_rows = {}
    original = original_rows.get(asset_key, {})
    if not isinstance(original, dict):
        original = {}
    if original.get("key") not in engine.KEYS:
        original = {"key": "C Major", "confirmed": False}
    target = target_rows.get(asset_key, "D Major")
    if target not in engine.KEYS:
        target = "D Major"
    return original, target


def clear_preview() -> None:
    global preview_path, preview_asset, preview_signature
    old_preview = preview_path
    preview_path = None
    preview_asset = None
    preview_signature = None
    if old_preview is not None:
        try:
            old_preview.unlink(missing_ok=True)
            old_preview.parent.rmdir()
        except OSError:
            # Cleanup must never interrupt a safe asset operation.
            pass


def choose_native(mode: str) -> list[Path]:
    if not Path("/usr/bin/osascript").exists():
        raise HTTPException(501, "The native file picker is supported on macOS only.")

    if mode == "files":
        script = (
            'set fs to choose file with prompt "Choose ProPresenter MP3 files" '
            'of type {"public.mp3"} with multiple selections allowed\n'
            'set out to ""\nrepeat with f in fs\n'
            'set out to out & POSIX path of f & linefeed\nend repeat\nreturn out'
        )
    elif mode == "folder":
        script = (
            'set f to choose folder with prompt "Choose a ProPresenter media folder"\n'
            'return POSIX path of f'
        )
    else:
        raise HTTPException(400, "Unsupported file-picker mode.")

    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(408, "The file picker timed out.") from error

    if result.returncode:
        if "User canceled" in result.stderr:
            return []
        raise HTTPException(400, result.stderr.strip() or "The file picker could not be opened.")

    if mode == "files":
        raw_paths = [Path(line) for line in result.stdout.splitlines() if line.strip()]
    else:
        folder = Path(result.stdout.strip())
        if not folder.is_dir():
            raise HTTPException(400, "The selected folder could not be accessed.")
        try:
            raw_paths = [item for item in folder.iterdir() if item.suffix.lower() == ".mp3"]
        except OSError as error:
            raise HTTPException(400, f"Could not scan the selected folder: {error}") from error

    found: list[Path] = []
    for candidate in raw_paths:
        try:
            if candidate.is_symlink() or candidate.suffix.lower() != ".mp3" or not candidate.is_file():
                continue
            resolved = candidate.resolve()
            if resolved not in found:
                found.append(resolved)
        except OSError:
            continue
    return sorted(found, key=lambda path: path.name.casefold())


@app.get("/api/state")
def get_state():
    selected = current_path()
    rows = registered_assets()
    if not selected.is_symlink() and selected.is_file() and selected.suffix.lower() == ".mp3":
        resolved_selected = selected.resolve()
        if resolved_selected not in rows:
            rows.insert(0, resolved_selected)
    assets = []
    for path in rows:
        _, manifest = engine.master_status(path)
        original, target = key_data(path)
        assets.append({
            "path": str(path),
            "name": path.name,
            "exists": path.is_file(),
            "master_ready": bool(manifest),
            "original_key": original.get("key", "C Major"),
            "target_key": target,
            "key_confirmed": bool(original.get("confirmed")),
        })
    selected_value = str(selected.resolve()) if selected.exists() and not selected.is_symlink() else str(selected)
    return {
        "assets": assets,
        "selected": selected_value,
        "keys": engine.KEYS,
        "status": "Ready when you are.",
    }


@app.post("/api/assets/choose")
def choose_assets(request: PickRequest):
    global selected_path
    found = choose_native(request.mode)
    if not found:
        return {"added": 0}

    existing = registered_assets()
    for path in found:
        if path not in existing:
            existing.append(path)

    saved = settings()
    saved["assets"] = [str(path) for path in existing]
    selected_path = found[0]
    saved["audio_path"] = str(selected_path)
    save_settings(saved)
    clear_preview()
    return {"added": len(found)}


@app.post("/api/assets/select")
def select_asset(request: PathRequest):
    global selected_path
    candidate = Path(request.path).expanduser()
    if candidate.is_symlink():
        raise HTTPException(403, "Symbolic-link audio files are not supported.")
    resolved = candidate.resolve()
    if resolved not in registered_assets():
        raise HTTPException(403, "Choose an audio file using Add MP3 files or Scan folder.")

    selected_path = resolved
    saved = settings()
    saved["audio_path"] = str(resolved)
    save_settings(saved)
    clear_preview()
    return {"selected": str(resolved)}


@app.post("/api/master")
def create_original_master():
    path = require_current()
    if engine.master_status(path)[1]:
        raise HTTPException(409, "A protected original master already exists for this asset.")
    try:
        engine.create_master(path)
    except Exception as error:
        raise HTTPException(400, str(error)) from error
    return {"master_ready": True}


@app.post("/api/detect")
def detect_original_key():
    path = require_current()
    master, manifest = engine.master_status(path)
    if not manifest:
        raise HTTPException(400, "Set the original master first.")
    try:
        key, confidence = engine.detect_key(master)
    except Exception as error:
        raise HTTPException(400, str(error)) from error
    return {"key": key, "confidence": confidence}


@app.post("/api/keys")
def update_key(request: KeyRequest):
    path = require_current()
    if str(path) != request.path:
        raise HTTPException(409, "The selected audio changed. Refresh and try again.")
    if request.field not in ("original_key", "target_key") or request.value not in engine.KEYS:
        raise HTTPException(400, "Invalid musical key selection.")

    saved = settings()
    asset_key = engine.asset_id(path)
    if request.field == "original_key":
        rows = saved.setdefault("asset_keys", {})
        if not isinstance(rows, dict):
            rows = {}
            saved["asset_keys"] = rows
        rows[asset_key] = {"key": request.value, "confirmed": False}
    else:
        rows = saved.setdefault("target_keys", {})
        if not isinstance(rows, dict):
            rows = {}
            saved["target_keys"] = rows
        rows[asset_key] = request.value
    save_settings(saved)
    clear_preview()
    return {"saved": True}


@app.post("/api/keys/confirm")
def confirm_original_key():
    path = require_current()
    if not engine.master_status(path)[1]:
        raise HTTPException(400, "Set the original master first.")
    saved = settings()
    rows = saved.setdefault("asset_keys", {})
    if not isinstance(rows, dict):
        rows = {}
        saved["asset_keys"] = rows
    asset_key = engine.asset_id(path)
    item = rows.get(asset_key, {})
    if not isinstance(item, dict):
        item = {}
    original_key = item.get("key", "C Major")
    if original_key not in engine.KEYS:
        raise HTTPException(400, "Choose a valid original key first.")
    item["key"] = original_key
    item["confirmed"] = True
    rows[asset_key] = item
    save_settings(saved)
    return {"confirmed": True}


@app.get("/api/audio/original")
def original_audio():
    path = require_current()
    if path not in registered_assets():
        raise HTTPException(403, "The selected audio is not registered.")
    master, manifest = engine.master_status(path)
    source = master if manifest else path
    try:
        engine.validate_audio(source)
    except Exception as error:
        raise HTTPException(400, str(error)) from error
    return FileResponse(
        source,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/transpose")
def generate_transposed_preview():
    global preview_path, preview_asset, preview_signature
    clear_preview()
    path = require_current()
    master, manifest = engine.master_status(path)
    if not manifest:
        raise HTTPException(400, "Set the original master first.")

    original_data, target = key_data(path)
    if not original_data.get("confirmed"):
        raise HTTPException(400, "Confirm the original key before transposing.")
    original = original_data.get("key")
    if original not in engine.KEYS or target not in engine.KEYS:
        raise HTTPException(400, "Choose valid original and target keys.")

    try:
        warning = engine.recover_pending_transaction(path, manifest)
        if warning and "needs attention" in warning:
            raise RuntimeError(warning)
        if engine.sha256_file(path) != engine.expected_asset_hash(manifest):
            raise RuntimeError("The ProPresenter MP3 changed outside this app. No update was made.")

        semitones = engine.transpose_semitones(original, target)
        preview_root = engine.APP_DATA / "Previews" / engine.asset_id(path)
        preview_root.mkdir(parents=True, exist_ok=True)
        for stale in preview_root.iterdir():
            if stale.is_dir():
                shutil.rmtree(stale, ignore_errors=True)
            elif stale.is_file():
                stale.unlink(missing_ok=True)
        folder = preview_root / uuid.uuid4().hex
        folder.mkdir(parents=True, exist_ok=False)
        output = folder / "validated-output.mp3"
        if semitones == 0:
            shutil.copy2(master, output)
            engine.validate_audio(output)
        else:
            output = engine.render_transposed(master, semitones, folder)
            engine.validate_audio(output)

        preview_path = output
        preview_asset = str(path)
        preview_signature = (original, target, manifest["master_sha256"])
    except Exception as error:
        clear_preview()
        raise HTTPException(400, str(error)) from error

    return {
        "preview_url": "/api/audio/preview",
        "status": (
            f"Preview ready · {original} → {target} "
            f"({semitones:+d} semitones). Listen before updating ProPresenter."
        ),
    }


@app.get("/api/audio/preview")
def transposed_preview_audio():
    if preview_path is None or not preview_path.is_file():
        raise HTTPException(404, "Generate a transposed preview first.")
    return FileResponse(
        preview_path,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/replace")
def replace_selected_asset():
    global preview_path, preview_asset, preview_signature
    path = require_current()
    master, manifest = engine.master_status(path)
    if not manifest or preview_path is None or not preview_path.is_file():
        raise HTTPException(400, "Generate and listen to a transposed preview first.")
    if preview_asset != str(path):
        raise HTTPException(409, "The preview belongs to a different audio file. Generate it again.")

    original_data, target = key_data(path)
    expected_signature = (original_data.get("key"), target, manifest["master_sha256"])
    if preview_signature != expected_signature:
        raise HTTPException(409, "The selected keys or original master changed. Generate a fresh preview.")

    try:
        latest_manifest = engine.master_status(path)[1]
        if not latest_manifest:
            raise RuntimeError("The protected original master is no longer valid.")
        recovery = engine.recover_pending_transaction(path, latest_manifest)
        if recovery and "needs attention" in recovery:
            raise RuntimeError(recovery)
        if recovery and "safely finalized" in recovery:
            clear_preview()
            return {
                "updated": True,
                "message": "A previous replacement was safely finalized. ProPresenter audio is already updated.",
            }
        engine.replace_asset_transaction(preview_path, path, latest_manifest)
    except Exception as error:
        raise HTTPException(400, str(error)) from error

    clear_preview()
    return {"updated": True, "message": "ProPresenter audio updated. Recovery copy saved."}


@app.get("/api/health")
def health():
    return {"ok": True, "app": "Casa Pâinii Music Prep"}


# FastAPI serves the production React build from the same localhost-only server.
WEB_DIST = Path(__file__).parent / "webapp" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

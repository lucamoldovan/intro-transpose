"""Safe audio and file operations for Casa Painii Music Prep."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
import librosa
import numpy as np
import soundfile as sf

APP_DATA = Path.home() / "Library/Application Support/CasaPainiiMusicPrep"
MASTER_ROOT = APP_DATA / "Masters"
BACKUP_ROOT = APP_DATA / "Recovery"
SETTINGS_FILE = APP_DATA / "settings.json"
NOTES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]
KEYS = [f"{n} Major" for n in NOTES] + [f"{n} Minor" for n in NOTES]
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def canonical_asset_path(path: Path) -> str:
    # macOS media paths are commonly case-insensitive; normalize case for stable identity.
    return os.path.normpath(str(Path(path).expanduser().resolve())).casefold()


def asset_id(path: Path) -> str:
    return hashlib.sha256(canonical_asset_path(path).encode("utf-8")).hexdigest()[:20]


def paths_for(path: Path) -> tuple[Path, Path, Path]:
    folder = MASTER_ROOT / asset_id(path)
    return folder / "original.mp3", folder / "manifest.json", BACKUP_ROOT / asset_id(path) / "last-known-good.mp3"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_settings(data: dict) -> None:
    APP_DATA.mkdir(parents=True, exist_ok=True)
    atomic_write_text(SETTINGS_FILE, json.dumps(data, indent=2, ensure_ascii=False))


def atomic_write_text(destination: Path, text: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".settings-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, destination)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def key_parts(key: str) -> tuple[int, str]:
    try:
        note, mode = key.rsplit(" ", 1)
        if mode not in ("Major", "Minor") or note not in NOTES:
            raise ValueError
        return NOTES.index(note), mode
    except (ValueError, AttributeError):
        raise ValueError(f"Unsupported musical key: {key}") from None


def key_mode_mismatch(source_key: str, target_key: str) -> bool:
    return key_parts(source_key)[1] != key_parts(target_key)[1]


def transpose_semitones(source_key: str, target_key: str) -> int:
    source_note, _ = key_parts(source_key)
    target_note, _ = key_parts(target_key)
    # Pitch shifting moves the tonic but preserves the source harmony/mode.
    # At a tritone both directions are equally short; choose +6 consistently.
    return (target_note - source_note + 6) % 12 - 6


def validate_audio(path: Path, minimum_bytes: int = 1024) -> dict:
    path = Path(path)
    if not path.is_file() or path.stat().st_size < minimum_bytes:
        raise ValueError("The audio file is missing or unexpectedly small.")
    info = sf.info(str(path))
    if info.frames < 1 or info.samplerate < 8000 or info.channels not in (1, 2):
        raise ValueError("Audio must be a valid mono or stereo file with a usable sample rate.")
    if info.duration <= 0 or info.duration > 3600:
        raise ValueError("Audio duration is invalid or longer than one hour.")
    probe, _ = librosa.load(str(path), sr=None, mono=False, duration=min(5.0, info.duration))
    if probe.size == 0 or not np.isfinite(probe).all():
        raise ValueError("The audio container is readable, but its audio data cannot be decoded.")
    return {"duration": float(info.duration), "sample_rate": int(info.samplerate),
            "channels": int(info.channels), "frames": int(info.frames)}


def load_manifest(manifest_path: Path) -> dict | None:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def create_master(source: Path) -> tuple[Path, dict]:
    source = Path(source).expanduser()
    if source.is_symlink():
        raise ValueError("Symbolic-link media paths are not supported. Select the actual MP3 file.")
    source = source.resolve()
    if source.suffix.lower() != ".mp3":
        raise ValueError("Please select an MP3 file as the original master.")
    if not source.is_file():
        raise FileNotFoundError(f"Audio file not found: {source}")
    validate_audio(source)
    master, manifest_path, _ = paths_for(source)
    if master.exists() or manifest_path.exists():
        raise FileExistsError("An original master already exists for this asset. It will not be overwritten.")
    master.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".original-", suffix=".mp3", dir=master.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        shutil.copy2(source, temp)
        validate_audio(temp)
        source_hash = sha256_file(temp)
        os.replace(temp, master)
        manifest = {
            "version": 1,
            "asset_path": canonical_asset_path(source),
            "master_sha256": source_hash,
            "baseline_asset_sha256": sha256_file(source),
            "last_output_sha256": None,
        }
        atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
        return master, manifest
    finally:
        if temp.exists():
            temp.unlink()


def master_status(source: Path) -> tuple[Path, dict | None]:
    master, manifest_path, _ = paths_for(Path(source))
    manifest = load_manifest(manifest_path)
    if not master.is_file() or not manifest:
        return master, None
    if manifest.get("asset_path") != canonical_asset_path(source):
        return master, None
    if sha256_file(master) != manifest.get("master_sha256"):
        return master, None
    return master, manifest


def detect_key(audio_path: Path) -> tuple[str, str]:
    y, sr = librosa.load(str(audio_path), sr=22050, mono=True, duration=180)
    if len(y) < sr * 5:
        raise ValueError("The audio is shorter than five seconds; automatic key detection is unreliable.")
    if not np.isfinite(y).all() or float(np.max(np.abs(y))) < 1e-5:
        raise ValueError("The audio is silent or contains invalid samples.")
    harmonic = librosa.effects.harmonic(y)
    chroma = librosa.feature.chroma_cqt(y=harmonic, sr=sr, hop_length=1024)
    profile = np.mean(chroma, axis=1)
    if not np.isfinite(profile).all() or float(profile.std()) < 1e-9:
        raise ValueError("There is not enough tonal information to estimate a key.")
    profile = (profile - profile.mean()) / (profile.std() + 1e-9)
    candidates = []
    for mode, template in (("Major", MAJOR_PROFILE), ("Minor", MINOR_PROFILE)):
        template = (template - template.mean()) / (template.std() + 1e-9)
        for tonic in range(12):
            score = float(np.corrcoef(profile, np.roll(template, tonic))[0, 1])
            if np.isfinite(score):
                candidates.append((score, f"{NOTES[tonic]} {mode}"))
    candidates.sort(reverse=True)
    if len(candidates) < 2:
        raise ValueError("Key detection could not find a reliable tonal profile.")
    best_score, best_key = candidates[0]
    gap = best_score - candidates[1][0]
    confidence = "Higher" if gap >= 0.08 else "Medium" if gap >= 0.035 else "Low"
    return best_key, confidence


def encode_mp3(wav_path: Path, mp3_path: Path) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
               "-i", str(wav_path), "-map_metadata", "-1", "-codec:a", "libmp3lame",
               "-q:a", "2", str(mp3_path)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-1200:] or "MP3 encoding failed.")


def render_transposed(master: Path, semitones: int, output_folder: Path) -> Path:
    validate_audio(master)
    audio, sr = librosa.load(str(master), sr=None, mono=False)
    if not np.isfinite(audio).all():
        raise ValueError("The original audio contains invalid samples.")
    shifted = audio if semitones == 0 else librosa.effects.pitch_shift(y=audio, sr=sr, n_steps=semitones)
    if not np.isfinite(shifted).all():
        raise RuntimeError("Pitch shifting produced invalid audio.")
    peak = float(np.max(np.abs(shifted))) if shifted.size else 0.0
    if peak < 1e-8:
        raise RuntimeError("The rendered audio is silent.")
    # Keep a little digital headroom if the pitch-shift algorithm creates overs.
    if peak > 0.999:
        shifted = shifted * (0.98 / peak)
    output_folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="casa-painii-render-") as work:
        wav = Path(work) / "render.wav"
        mp3 = Path(work) / "render.mp3"
        sf.write(str(wav), shifted.T if shifted.ndim == 2 else shifted, sr, subtype="PCM_24")
        encode_mp3(wav, mp3)
        rendered = validate_audio(mp3)
        original = validate_audio(master)
        if abs(rendered["duration"] - original["duration"]) > max(1.0, original["duration"] * 0.02):
            raise RuntimeError("Rendered audio duration changed unexpectedly; original asset was not touched.")
        check, _ = librosa.load(str(mp3), sr=None, mono=False, duration=10)
        if not np.isfinite(check).all() or check.size == 0:
            raise RuntimeError("The encoded MP3 could not be decoded; original asset was not touched.")
        final = output_folder / "validated-output.mp3"
        shutil.copy2(mp3, final)
        return final


def atomic_replace(source: Path, destination: Path, expected_current_hash: str) -> tuple[str, str]:
    source, destination = Path(source), Path(destination).expanduser()
    if destination.is_symlink():
        raise ValueError("The selected ProPresenter asset is a symbolic link. Replacement was stopped for safety.")
    if not destination.is_file():
        raise FileNotFoundError(f"ProPresenter asset does not exist: {destination}")
    if source.resolve() == destination.resolve():
        raise ValueError("The source and destination cannot be the same file.")
    if not os.access(destination.parent, os.W_OK):
        raise PermissionError(f"No write permission for folder: {destination.parent}")
    current_hash = sha256_file(destination)
    if current_hash != expected_current_hash:
        raise RuntimeError(
            "The ProPresenter MP3 has changed since the app last verified it. "
            "Nothing was replaced. Check the file before continuing."
        )
    backup = BACKUP_ROOT / asset_id(destination) / "last-known-good.mp3"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup_temp = backup.with_suffix(".tmp")
    shutil.copy2(destination, backup_temp)
    validate_audio(backup_temp)
    os.replace(backup_temp, backup)

    fd, temp_name = tempfile.mkstemp(prefix=".intro-transpose-", suffix=".mp3", dir=destination.parent)
    os.close(fd)
    try:
        shutil.copy2(source, temp_name)
        validate_audio(Path(temp_name))
        with open(temp_name, "rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temp_name, destination)
        try:
            dir_fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return sha256_file(destination), str(backup)


def update_manifest(path: Path, manifest: dict, output_hash: str) -> None:
    _, manifest_path, _ = paths_for(path)
    manifest["last_output_sha256"] = output_hash
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))


def expected_asset_hash(manifest: dict) -> str:
    return manifest.get("last_output_sha256") or manifest["baseline_asset_sha256"]


def recover_pending_transaction(destination: Path, manifest: dict) -> str | None:
    """Finish or clear a journaled replacement after an interrupted app run."""
    pending = manifest.get("pending_output_sha256")
    if not pending:
        return None
    current = sha256_file(destination) if Path(destination).is_file() else None
    if current == pending:
        manifest["last_output_sha256"] = pending
        manifest["pending_output_sha256"] = None
        update_manifest(destination, manifest, pending)
        return "A previously completed replacement was safely finalized."
    expected = expected_asset_hash(manifest)
    if current == expected:
        manifest["pending_output_sha256"] = None
        _, manifest_path, _ = paths_for(destination)
        atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
        return "An interrupted replacement had not been committed; the original asset is still intact."
    return "An interrupted update needs attention. The current asset differs from both the previous and pending versions."


def replace_asset_transaction(source: Path, destination: Path, manifest: dict) -> tuple[str, str]:
    """Journal intent before replacing; recover_pending_transaction resolves crashes."""
    source_hash = sha256_file(source)
    _, manifest_path, _ = paths_for(destination)
    manifest["pending_output_sha256"] = source_hash
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    output_hash, backup = atomic_replace(source, destination, expected_asset_hash(manifest))
    manifest["last_output_sha256"] = output_hash
    manifest["pending_output_sha256"] = None
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    return output_hash, backup

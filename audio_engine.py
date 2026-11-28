"""Safe audio processing and transactional file operations for Casa Painii Music Prep."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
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
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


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
        _fsync_directory(destination.parent)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _fsync_directory(folder: Path) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        # Some filesystems do not support syncing directory descriptors.
        pass


def _validate_hash(value: object, label: str) -> str:
    if not isinstance(value, str) or not _HASH_RE.fullmatch(value):
        raise ValueError(f"The original-master manifest has an invalid {label}.")
    return value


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
    return (target_note - source_note + 5) % 12 - 5


def _decode_entire_file(path: Path) -> None:
    """Decode the entire stream and measure it, rather than sampling only its start."""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-nostats", "-xerror",
        "-i", str(path), "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired as error:
        raise ValueError("Audio validation timed out while decoding the complete MP3.") from error
    if result.returncode:
        detail = result.stderr.strip()[-1200:]
        raise ValueError("The MP3 could not be decoded completely." + (f"\n{detail}" if detail else ""))
    match = re.search(r"max_volume:\s*(-inf|[-+]?\d+(?:\.\d+)?)\s*dB", result.stderr)
    if not match:
        raise ValueError("The MP3 decoded, but its audio level could not be verified.")
    measured_peak_db = float("-inf") if match.group(1) == "-inf" else float(match.group(1))
    # MP3 encoders can turn digital silence into a tiny quantization-noise floor
    # (commonly around -91 dBFS), so exact -inf is not a sufficient silence test.
    if measured_peak_db <= -90.0:
        raise ValueError("The MP3 is silent or effectively silent.")


def validate_audio(path: Path, minimum_bytes: int = 1024) -> dict:
    path = Path(path)
    if not path.is_file() or path.stat().st_size < minimum_bytes:
        raise ValueError("The audio file is missing or unexpectedly small.")
    try:
        info = sf.info(str(path))
    except (RuntimeError, OSError) as error:
        raise ValueError("The file is not a readable audio stream.") from error
    if info.frames < 1 or info.samplerate < 8000 or info.channels not in (1, 2):
        raise ValueError("Audio must be a valid mono or stereo file with a usable sample rate.")
    if info.duration <= 0 or info.duration > 3600:
        raise ValueError("Audio duration is invalid or longer than one hour.")
    _decode_entire_file(path)
    # Also inspect decoded samples for NaN/Inf. FFmpeg above verifies the
    # complete stream; this sample check keeps validation reasonably fast.
    probe, _ = librosa.load(str(path), sr=None, mono=False, duration=min(5.0, info.duration))
    if probe.size == 0 or not np.isfinite(probe).all():
        raise ValueError("The audio container is readable, but its audio data contains invalid samples.")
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
    if master.parent.exists():
        raise FileExistsError("An original-master folder already exists for this asset. It will not be overwritten.")

    # Build the master and manifest together in a staging directory, then
    # atomically publish the complete folder. A crash cannot leave just one
    # half of the master/manifest pair at the final asset location.
    source_hash_before = sha256_file(source)
    MASTER_ROOT.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{asset_id(source)}-init-", dir=MASTER_ROOT))
    staged_master = staging / "original.mp3"
    staged_manifest = staging / "manifest.json"
    try:
        shutil.copy2(source, staged_master)
        validate_audio(staged_master)
        copied_hash = sha256_file(staged_master)
        source_hash_after = sha256_file(source)
        if copied_hash != source_hash_before or source_hash_after != source_hash_before:
            raise RuntimeError("The selected MP3 changed while its original master was being created. No master was saved.")
        # Read-only by default: accidental edits are caught before use as well.
        staged_master.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        with staged_master.open("rb") as stream:
            os.fsync(stream.fileno())
        manifest = {
            "version": 1,
            "asset_path": canonical_asset_path(source),
            "master_sha256": copied_hash,
            "baseline_asset_sha256": source_hash_before,
            "last_output_sha256": None,
            "pending_output_sha256": None,
        }
        atomic_write_text(staged_manifest, json.dumps(manifest, indent=2))
        os.replace(staging, master.parent)
        _fsync_directory(MASTER_ROOT)
        return master, manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def master_status(source: Path) -> tuple[Path, dict | None]:
    master, manifest_path, _ = paths_for(Path(source))
    manifest = load_manifest(manifest_path)
    if not master.is_file() or not isinstance(manifest, dict):
        return master, None
    try:
        if manifest.get("version") != 1:
            return master, None
        if manifest.get("asset_path") != canonical_asset_path(source):
            return master, None
        _validate_hash(manifest.get("master_sha256"), "master hash")
        _validate_hash(manifest.get("baseline_asset_sha256"), "baseline asset hash")
        last_output = manifest.get("last_output_sha256")
        if last_output is not None:
            _validate_hash(last_output, "last output hash")
        pending = manifest.get("pending_output_sha256")
        if pending is not None:
            _validate_hash(pending, "pending output hash")
        if sha256_file(master) != manifest["master_sha256"]:
            return master, None
    except (OSError, ValueError, KeyError):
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
        normalized = (template - template.mean()) / (template.std() + 1e-9)
        for tonic in range(12):
            score = float(np.corrcoef(profile, np.roll(normalized, tonic))[0, 1])
            if np.isfinite(score):
                candidates.append((score, f"{NOTES[tonic]} {mode}"))
    candidates.sort(reverse=True)
    if len(candidates) < 2:
        raise ValueError("Key detection could not find a reliable tonal profile.")
    best_score, best_key = candidates[0]
    gap = best_score - candidates[1][0]
    # This is a relative template-score margin, not a calibrated probability.
    confidence = "Higher" if gap >= 0.08 else "Medium" if gap >= 0.035 else "Low"
    return best_key, confidence


def encode_mp3(wav_path: Path, mp3_path: Path, metadata_source: Path | None = None) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path)
    ]
    if metadata_source is not None:
        # Keep the original ID3 tags and any embedded cover-art stream while
        # taking audio only from the newly rendered WAV.
        command += [
            "-i", str(metadata_source), "-map", "0:a:0", "-map", "1:v?",
            "-map_metadata", "1"
        ]
    else:
        command += ["-map_metadata", "-1", "-map", "0:a:0"]
    command += ["-codec:a", "libmp3lame", "-q:a", "2"]
    if metadata_source is not None:
        command += ["-codec:v", "copy", "-disposition:v", "attached_pic"]
    command.append(str(mp3_path))
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("MP3 encoding timed out.") from error
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-1200:] or "MP3 encoding failed.")


def render_transposed(master: Path, semitones: int, output_folder: Path) -> Path:
    original_info = validate_audio(master)
    if isinstance(semitones, bool) or not isinstance(semitones, int) or not -12 <= semitones <= 12:
        raise ValueError("The pitch shift must be a whole number between -12 and +12 semitones.")
    audio, sr = librosa.load(str(master), sr=None, mono=False)
    if audio.size == 0 or not np.isfinite(audio).all():
        raise ValueError("The original audio contains invalid or empty samples.")
    # librosa handles mono and multi-channel arrays on the final sample axis;
    # its pitch_shift API does not accept an axis keyword.
    shifted = audio if semitones == 0 else librosa.effects.pitch_shift(
        y=audio, sr=sr, n_steps=semitones
    )
    if not np.isfinite(shifted).all():
        raise RuntimeError("Pitch shifting produced invalid audio.")
    peak = float(np.max(np.abs(shifted))) if shifted.size else 0.0
    if peak < 1e-8:
        raise RuntimeError("The rendered audio is silent.")
    # Keep codec headroom rather than waiting until the PCM signal is already
    # at full scale. This also reduces the chance of lossy MP3 inter-sample overs.
    if peak > 0.95:
        shifted = shifted * (0.95 / peak)

    output_folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="casa-painii-render-") as work:
        wav = Path(work) / "render.wav"
        mp3 = Path(work) / "render.mp3"
        sf.write(str(wav), shifted.T if shifted.ndim == 2 else shifted, sr, subtype="PCM_24")
        encode_mp3(wav, mp3, metadata_source=master)
        rendered_info = validate_audio(mp3)
        tolerance = max(0.20, original_info["duration"] * 0.005)
        if abs(rendered_info["duration"] - original_info["duration"]) > tolerance:
            raise RuntimeError("Rendered audio duration changed unexpectedly; original asset was not touched.")

        # Check the decoded lossy output too: MP3 encoding can create small
        # reconstruction peaks that were not present in the WAV input.
        decoded, _ = librosa.load(str(mp3), sr=None, mono=False)
        decoded_peak = float(np.max(np.abs(decoded))) if decoded.size else 0.0
        if not np.isfinite(decoded_peak) or decoded_peak < 1e-8:
            raise RuntimeError("The encoded MP3 is silent or contains invalid samples.")
        if decoded_peak > 0.999:
            corrected = decoded * (0.98 / decoded_peak)
            sf.write(str(wav), corrected.T if corrected.ndim == 2 else corrected, sr, subtype="PCM_24")
            encode_mp3(wav, mp3, metadata_source=master)
            validate_audio(mp3)
            decoded_check, _ = librosa.load(str(mp3), sr=None, mono=False)
            if not np.isfinite(decoded_check).all() or float(np.max(np.abs(decoded_check))) > 0.999:
                raise RuntimeError("The encoded MP3 still exceeds the safe peak ceiling.")

        final = output_folder / "validated-output.mp3"
        shutil.copy2(mp3, final)
        return final


def atomic_replace(source: Path, destination: Path, expected_current_hash: str) -> tuple[str, str]:
    source, destination = Path(source), Path(destination).expanduser()
    if destination.is_symlink():
        raise ValueError("The selected ProPresenter asset is a symbolic link. Replacement was stopped for safety.")
    if source.is_symlink():
        raise ValueError("The replacement audio is a symbolic link. Replacement was stopped for safety.")
    if source.suffix.lower() != ".mp3" or destination.suffix.lower() != ".mp3":
        raise ValueError("Only MP3-to-MP3 replacement is supported.")
    if not source.is_file():
        raise FileNotFoundError(f"Replacement audio does not exist: {source}")
    if not destination.is_file():
        raise FileNotFoundError(f"ProPresenter asset does not exist: {destination}")
    try:
        if os.path.samefile(source, destination):
            raise ValueError("The source and destination cannot be the same file.")
    except FileNotFoundError:
        raise FileNotFoundError("The replacement source or destination disappeared.") from None
    if not os.access(destination.parent, os.W_OK):
        raise PermissionError(f"No write permission for folder: {destination.parent}")
    _validate_hash(expected_current_hash, "expected current asset hash")
    validate_audio(source)
    source_hash = sha256_file(source)
    current_hash = sha256_file(destination)
    if current_hash != expected_current_hash:
        raise RuntimeError(
            "The ProPresenter MP3 has changed since the app last verified it. "
            "Nothing was replaced. Check the file before continuing."
        )

    backup = BACKUP_ROOT / asset_id(destination) / "last-known-good.mp3"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup_temp = backup.with_name(backup.name + ".tmp")
    try:
        shutil.copy2(destination, backup_temp)
        validate_audio(backup_temp)
        if sha256_file(backup_temp) != current_hash:
            raise RuntimeError("The recovery copy does not match the current ProPresenter asset. Replacement was stopped.")
        with backup_temp.open("rb") as stream:
            os.fsync(stream.fileno())
        # Detect a concurrent edit that happened during the backup operation.
        if sha256_file(destination) != expected_current_hash:
            raise RuntimeError("The ProPresenter MP3 changed while its recovery copy was being made. Nothing was replaced.")
        os.replace(backup_temp, backup)
        _fsync_directory(backup.parent)

        fd, temp_name = tempfile.mkstemp(prefix=".intro-transpose-", suffix=".mp3", dir=destination.parent)
        os.close(fd)
        staged = Path(temp_name)
        try:
            shutil.copy2(source, staged)
            validate_audio(staged)
            if sha256_file(staged) != source_hash:
                raise RuntimeError("The rendered MP3 changed while it was being staged. Nothing was replaced.")
            # Preserve the destination's access permissions while retaining the
            # newly-rendered file's timestamp so media software can notice it.
            staged.chmod(stat.S_IMODE(destination.stat().st_mode))
            with staged.open("rb") as stream:
                os.fsync(stream.fileno())
            # Last possible check before the atomic swap.
            if sha256_file(destination) != expected_current_hash:
                raise RuntimeError("The ProPresenter MP3 changed immediately before replacement. Nothing was replaced.")
            os.replace(staged, destination)
            _fsync_directory(destination.parent)
        finally:
            if staged.exists():
                staged.unlink()
    finally:
        if backup_temp.exists():
            backup_temp.unlink()

    output_hash = sha256_file(destination)
    if output_hash != source_hash:
        raise RuntimeError("The replaced MP3 does not match the validated render. Restore the recovery copy before continuing.")
    return output_hash, str(backup)


def update_manifest(path: Path, manifest: dict, output_hash: str) -> None:
    _, manifest_path, _ = paths_for(path)
    manifest["last_output_sha256"] = output_hash
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))


def expected_asset_hash(manifest: dict) -> str:
    last_output = manifest.get("last_output_sha256")
    return _validate_hash(last_output, "last output hash") if last_output else _validate_hash(
        manifest.get("baseline_asset_sha256"), "baseline asset hash"
    )


def recover_pending_transaction(destination: Path, manifest: dict) -> str | None:
    """Finish or clear a journaled replacement after an interrupted app run."""
    pending = manifest.get("pending_output_sha256")
    if not pending:
        return None
    _validate_hash(pending, "pending output hash")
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
    """Journal intent before replacing; recovery resolves crashes around the atomic swap."""
    if manifest.get("asset_path") != canonical_asset_path(destination):
        raise ValueError("The original-master manifest does not belong to this ProPresenter asset.")
    source_hash = sha256_file(source)
    _, manifest_path, _ = paths_for(destination)
    manifest["pending_output_sha256"] = source_hash
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    output_hash, backup = atomic_replace(source, destination, expected_asset_hash(manifest))
    manifest["last_output_sha256"] = output_hash
    manifest["pending_output_sha256"] = None
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    return output_hash, backup

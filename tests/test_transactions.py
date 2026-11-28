import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import librosa
import numpy as np
import soundfile as sf

import audio_engine as engine


class AssetTransactionTests(unittest.TestCase):
    def make_mp3(self, folder: Path, name: str, frequency: float, duration: float = 3.0) -> Path:
        sample_rate = 44100
        time = np.arange(int(sample_rate * duration), dtype=np.float32) / sample_rate
        audio = 0.25 * np.sin(2 * np.pi * frequency * time)
        wav = folder / (name + ".wav")
        mp3 = folder / (name + ".mp3")
        sf.write(wav, audio, sample_rate)
        engine.encode_mp3(wav, mp3)
        return mp3

    def dominant_frequency(self, audio: np.ndarray, sample_rate: int) -> float:
        audio = np.asarray(audio, dtype=np.float64)
        audio = audio - np.mean(audio)
        window = np.hanning(len(audio))
        spectrum = np.abs(np.fft.rfft(audio * window))
        frequencies = np.fft.rfftfreq(len(audio), 1 / sample_rate)
        return float(frequencies[int(np.argmax(spectrum))])

    def test_master_is_separate_and_replacement_keeps_recovery_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            masters = root / "Masters"
            recovery = root / "Recovery"
            with patch.object(engine, "MASTER_ROOT", masters), patch.object(engine, "BACKUP_ROOT", recovery):
                destination = self.make_mp3(root, "managed-intro", 440)
                replacement = self.make_mp3(root, "new-intro", 523)
                master, manifest = engine.create_master(destination)
                original_hash = engine.sha256_file(master)
                output_hash, backup_path = engine.replace_asset_transaction(replacement, destination, manifest)
                self.assertEqual(engine.sha256_file(destination), output_hash)
                self.assertEqual(engine.sha256_file(master), original_hash)
                self.assertEqual(engine.sha256_file(Path(backup_path)), manifest["baseline_asset_sha256"])
                self.assertEqual(manifest["last_output_sha256"], output_hash)
                self.assertIsNone(manifest["pending_output_sha256"])

    def test_two_assets_have_independent_masters_and_recovery_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            masters = root / "Masters"
            recovery = root / "Recovery"
            folder_a = root / "Intro A"
            folder_b = root / "Intro B"
            folder_a.mkdir()
            folder_b.mkdir()
            with patch.object(engine, "MASTER_ROOT", masters), patch.object(engine, "BACKUP_ROOT", recovery):
                asset_a = self.make_mp3(folder_a, "intro", 440)
                asset_b = self.make_mp3(folder_b, "intro", 523)
                master_a, manifest_a = engine.create_master(asset_a)
                master_b, manifest_b = engine.create_master(asset_b)
                self.assertNotEqual(master_a, master_b)
                self.assertNotEqual(engine.asset_id(asset_a), engine.asset_id(asset_b))
                self.assertNotEqual(manifest_a["master_sha256"], manifest_b["master_sha256"])
                output = self.make_mp3(root, "rendered", 659)
                engine.replace_asset_transaction(output, asset_a, manifest_a)
                self.assertEqual(engine.sha256_file(asset_b), manifest_b["baseline_asset_sha256"])
                self.assertTrue(master_a.is_file())
                self.assertTrue(master_b.is_file())

    def test_external_change_stops_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(engine, "MASTER_ROOT", root / "Masters"), patch.object(engine, "BACKUP_ROOT", root / "Recovery"):
                destination = self.make_mp3(root, "managed-intro", 440)
                replacement = self.make_mp3(root, "new-intro", 523)
                _, manifest = engine.create_master(destination)
                shutil.copy2(replacement, destination)
                changed_hash = engine.sha256_file(destination)
                with self.assertRaisesRegex(RuntimeError, "changed since the app last verified"):
                    engine.atomic_replace(replacement, destination, engine.expected_asset_hash(manifest))
                self.assertEqual(engine.sha256_file(destination), changed_hash)

    def test_render_transposed_changes_pitch_and_preserves_timing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(engine, "MASTER_ROOT", root / "Masters"), patch.object(engine, "BACKUP_ROOT", root / "Recovery"):
                source = self.make_mp3(root, "original", 440, duration=8.0)
                master, _ = engine.create_master(source)
                output = engine.render_transposed(master, 3, root / "render")
                info = engine.validate_audio(output)
                rendered, sample_rate = librosa.load(str(output), sr=None, mono=True)
                measured = self.dominant_frequency(rendered, sample_rate)
                expected = 440.0 * (2.0 ** (3.0 / 12.0))
                self.assertAlmostEqual(measured, expected, delta=8.0)
                self.assertAlmostEqual(info["duration"], 8.0, delta=0.20)

    def test_render_preserves_original_mp3_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_rate = 44100
            time = np.arange(sample_rate * 8, dtype=np.float32) / sample_rate
            wav = root / "tagged.wav"
            source = root / "tagged.mp3"
            sf.write(wav, 0.2 * np.sin(2 * np.pi * 440 * time), sample_rate)
            ffmpeg = engine.imageio_ffmpeg.get_ffmpeg_exe()
            subprocess.run(
                [ffmpeg, "-y", "-i", str(wav), "-metadata", "title=Casa Painii Intro",
                 "-metadata", "artist=Casa Painii", "-codec:a", "libmp3lame", "-q:a", "2", str(source)],
                check=True, capture_output=True, text=True
            )
            with patch.object(engine, "MASTER_ROOT", root / "Masters"), patch.object(engine, "BACKUP_ROOT", root / "Recovery"):
                master, _ = engine.create_master(source)
                output = engine.render_transposed(master, 2, root / "render")
                metadata = subprocess.run(
                    [ffmpeg, "-i", str(output), "-f", "ffmetadata", "-"],
                    check=True, capture_output=True, text=True
                )
                self.assertIn("title=Casa Painii Intro", metadata.stdout)
                self.assertIn("artist=Casa Painii", metadata.stdout)

    def test_render_preserves_stereo_channels(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_rate = 44100
            time = np.arange(sample_rate * 8, dtype=np.float32) / sample_rate
            stereo = np.column_stack((
                0.2 * np.sin(2 * np.pi * 440 * time),
                0.2 * np.sin(2 * np.pi * 330 * time),
            ))
            wav = root / "stereo.wav"
            source = root / "stereo.mp3"
            sf.write(wav, stereo, sample_rate)
            engine.encode_mp3(wav, source)
            with patch.object(engine, "MASTER_ROOT", root / "Masters"), patch.object(engine, "BACKUP_ROOT", root / "Recovery"):
                master, _ = engine.create_master(source)
                output = engine.render_transposed(master, 2, root / "render")
                info = engine.validate_audio(output)
                self.assertEqual(info["channels"], 2)
                decoded, sr = librosa.load(str(output), sr=None, mono=False)
                self.assertEqual(decoded.shape[0], 2)
                left = self.dominant_frequency(decoded[0], sr)
                right = self.dominant_frequency(decoded[1], sr)
                self.assertAlmostEqual(left, 440.0 * (2.0 ** (2.0 / 12.0)), delta=8.0)
                self.assertAlmostEqual(right, 330.0 * (2.0 ** (2.0 / 12.0)), delta=8.0)

    def test_key_detection_identifies_a_clear_synthetic_c_major_progression(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_rate = 22050
            chords = (
                (261.63, 329.63, 392.00),  # C major
                (174.61, 220.00, 261.63),  # F major
                (196.00, 246.94, 293.66),  # G major
                (261.63, 329.63, 392.00),  # C major
                (261.63, 329.63, 392.00),  # C major
                (174.61, 220.00, 261.63),  # F major
            )
            segments = []
            time = np.arange(sample_rate * 2, dtype=np.float32) / sample_rate
            for chord in chords:
                segment = sum(np.sin(2 * np.pi * frequency * time) for frequency in chord)
                segments.append((segment * 0.1).astype(np.float32))
            wav = root / "c-major.wav"
            mp3 = root / "c-major.mp3"
            sf.write(wav, np.concatenate(segments), sample_rate)
            engine.encode_mp3(wav, mp3)
            key, confidence = engine.detect_key(mp3)
            self.assertEqual(key, "C Major")
            self.assertEqual(confidence, "Higher")

    def test_key_detection_identifies_a_clear_synthetic_a_minor_progression(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_rate = 22050
            chords = (
                (220.00, 261.63, 329.63),  # A minor
                (146.83, 174.61, 220.00),  # D minor
                (164.81, 196.00, 246.94),  # E minor
                (220.00, 261.63, 329.63),  # A minor
                (220.00, 261.63, 329.63),  # A minor
                (146.83, 174.61, 220.00),  # D minor
            )
            segments = []
            time = np.arange(sample_rate * 2, dtype=np.float32) / sample_rate
            for chord in chords:
                segment = sum(np.sin(2 * np.pi * frequency * time) for frequency in chord)
                segments.append((segment * 0.1).astype(np.float32))
            wav = root / "a-minor.wav"
            mp3 = root / "a-minor.mp3"
            sf.write(wav, np.concatenate(segments), sample_rate)
            engine.encode_mp3(wav, mp3)
            key, confidence = engine.detect_key(mp3)
            self.assertEqual(key, "A Minor")
            self.assertEqual(confidence, "Higher")

    def test_audio_with_silent_leadin_is_not_misclassified_as_silent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_rate = 44100
            lead = np.zeros(sample_rate * 6, dtype=np.float32)
            time = np.arange(sample_rate * 2, dtype=np.float32) / sample_rate
            tone = 0.2 * np.sin(2 * np.pi * 440 * time)
            wav = root / "leadin.wav"
            mp3 = root / "leadin.mp3"
            sf.write(wav, np.concatenate((lead, tone)), sample_rate)
            engine.encode_mp3(wav, mp3)
            info = engine.validate_audio(mp3)
            self.assertAlmostEqual(info["duration"], 8.0, delta=0.20)

    def test_completely_silent_audio_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wav = root / "silence.wav"
            mp3 = root / "silence.mp3"
            sf.write(wav, np.zeros(44100 * 6, dtype=np.float32), 44100)
            engine.encode_mp3(wav, mp3)
            with self.assertRaisesRegex(ValueError, "silent"):
                engine.validate_audio(mp3)

    def test_master_manifest_detects_corrupt_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(engine, "MASTER_ROOT", root / "Masters"), patch.object(engine, "BACKUP_ROOT", root / "Recovery"):
                source = self.make_mp3(root, "managed-intro", 440)
                master, manifest = engine.create_master(source)
                self.assertEqual(master.stat().st_mode & 0o222, 0)
                _, manifest_path, _ = engine.paths_for(source)
                manifest["master_sha256"] = "not-a-hash"
                manifest_path.write_text(__import__("json").dumps(manifest), encoding="utf-8")
                self.assertIsNone(engine.master_status(source)[1])


if __name__ == "__main__":
    unittest.main()

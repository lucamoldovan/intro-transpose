import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

import audio_engine as engine


class AssetTransactionTests(unittest.TestCase):
    def make_mp3(self, folder: Path, name: str, frequency: float) -> Path:
        sample_rate = 44100
        time = np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
        audio = 0.25 * np.sin(2 * np.pi * frequency * time)
        wav = folder / (name + ".wav")
        mp3 = folder / (name + ".mp3")
        sf.write(wav, audio, sample_rate)
        engine.encode_mp3(wav, mp3)
        return mp3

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


if __name__ == "__main__":
    unittest.main()

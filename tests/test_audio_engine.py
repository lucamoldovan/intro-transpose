import unittest

from audio_engine import NOTES, asset_id, key_mode_mismatch, key_parts, transpose_semitones


class KeyMathTests(unittest.TestCase):
    def test_all_twelve_major_keys_parse(self):
        for note in NOTES:
            self.assertEqual(key_parts(f"{note} Major"), (NOTES.index(note), "Major"))

    def test_all_twelve_minor_keys_parse(self):
        for note in NOTES:
            self.assertEqual(key_parts(f"{note} Minor"), (NOTES.index(note), "Minor"))

    def test_transposition_uses_shortest_interval(self):
        self.assertEqual(transpose_semitones("C Major", "D Major"), 2)
        self.assertEqual(transpose_semitones("B Major", "C Major"), 1)
        self.assertEqual(transpose_semitones("C Major", "B Major"), -1)
        self.assertEqual(transpose_semitones("C Major", "F♯ Major"), -6)

    def test_same_key_is_zero(self):
        self.assertEqual(transpose_semitones("A Minor", "A Minor"), 0)

    def test_mode_change_warns_but_tonic_can_still_move(self):
        self.assertEqual(transpose_semitones("C Major", "D Minor"), 2)
        self.assertTrue(key_mode_mismatch("C Major", "D Minor"))
        self.assertFalse(key_mode_mismatch("C Major", "D Major"))

    def test_invalid_key_is_rejected(self):
        with self.assertRaises(ValueError):
            key_parts("H Major")

    def test_asset_id_is_stable_and_path_specific(self):
        from pathlib import Path
        first = asset_id(Path("/tmp/intro.mp3"))
        self.assertEqual(first, asset_id(Path("/tmp/intro.mp3")))
        self.assertNotEqual(first, asset_id(Path("/tmp/other.mp3")))
        self.assertEqual(asset_id(Path("/tmp/Intro.mp3")), asset_id(Path("/tmp/intro.mp3")))


if __name__ == "__main__":
    unittest.main()

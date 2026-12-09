"""Tests for liven_midi.py's send checks (no MIDI port is opened).
Run: python3 -B -m unittest discover -s tools -p "test_liven_midi.py" -v"""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import liven_backup as lb
import liven_midi as lm

ROOT = Path(__file__).resolve().parent.parent
BNB_SYX = ROOT / "firmware/other/LIVEN_BnB_SYSTEM_1_1_27.syx"
L8_PRESET_SYX = ROOT / "firmware/other/LIVEN_8SYSTEM_3_0_76.syx"


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


class SendChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, blob):
        path = self.dir / name
        path.write_bytes(blob)
        return path

    def test_backup_kind6_passes_and_tampering_is_refused(self):
        data = bytes(range(256)) * 20
        capture = lb.build_capture(data, "bnb")
        path = self.put("b.syx", capture)
        _, messages, summary, gap, _, category = lm.check_send(path, sha(capture), 4, False, None)
        self.assertEqual((category, gap), (0x60, 100))
        self.assertIn("kind 6", summary)
        bad = bytearray(capture)
        bad[200] ^= 1
        path = self.put("bad.syx", bytes(bad))
        with self.assertRaises(lm.Refused):
            lm.check_send(path, sha(bytes(bad)), 4, False, None)

    def test_plain_crc_content_and_wrong_device(self):
        data = b"WSQT" + bytes(5000)
        capture = lb.build_capture(data, "ambient-noise")          # device 13, plain CRC
        path = self.put("n.syx", capture)
        with self.assertRaises(lm.Refused):                         # this session sends to device 4 only
            lm.check_send(path, sha(capture), 4, False, None)
        self.assertIn("plain CRC-32", lm.check_send(path, sha(capture), 13, False, None)[2])

    def test_hash_and_framing_are_enforced(self):
        capture = lb.build_capture(bytes(500), "bnb")
        path = self.put("c.syx", capture)
        with self.assertRaises(lm.Refused):
            lm.check_send(path, "0" * 64, 4, False, None)
        junk = b"\x01" + capture
        with self.assertRaises(lm.Refused):
            lm.check_send(self.put("j.syx", junk), sha(junk), 4, False, None)

    @unittest.skipUnless(BNB_SYX.exists(), "official Bass&Beats .syx not present")
    def test_update_needs_flag_and_gap(self):
        raw = BNB_SYX.read_bytes()
        with self.assertRaises(lm.Refused):
            lm.check_send(BNB_SYX, sha(raw), 4, False, 50)
        with self.assertRaises(lm.Refused):
            lm.check_send(BNB_SYX, sha(raw), 4, True, None)
        summary = lm.check_send(BNB_SYX, sha(raw), 4, True, 50)[2]
        self.assertIn("system image only", summary)
        self.assertIn("verify with the (provisional)", summary)

    @unittest.skipUnless(L8_PRESET_SYX.exists(), "8bit 3.0.76 .syx not present")
    def test_preset_bundled_update_refused(self):
        raw = L8_PRESET_SYX.read_bytes()
        with self.assertRaises(lm.Refused):
            lm.check_send(L8_PRESET_SYX, sha(raw), 2, True, 50)

    def test_dry_run_cli(self):
        capture = lb.build_capture(bytes(300), "bnb")
        path = self.put("d.syx", capture)
        self.assertEqual(lm.main(["send", str(path), "--sha256", sha(capture), "--dry-run"]), 0)
        self.assertEqual(lm.main(["send", str(path), "--sha256", "f" * 64, "--dry-run"]), 1)


if __name__ == "__main__":
    unittest.main()

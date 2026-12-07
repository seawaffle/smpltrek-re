"""Tests for liven_backup.py on synthetic captures (no device capture exists yet; none needs firmware/).
Run: python3 -B -m unittest discover -s tools -p "test_liven_backup.py" -v"""
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import liven_backup as lb


def sample(length=lb.PRODUCTS["bnb"]["length"]):
    return bytes((i * 131 + (i >> 12)) & 0xFF for i in range(length))


class Framing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = sample()
        cls.capture = lb.build_capture(cls.data, "bnb")

    def test_full_backup_is_the_manuals_size(self):
        """0x5AA000 raw bytes frame to exactly the 7,070,513 bytes the Bass&Beats manual states."""
        self.assertEqual(len(self.capture), 7_070_513)

    def test_check_passes_and_round_trips(self):
        ok, lines, parsed = lb.check(self.capture, "bnb")
        self.assertTrue(ok, "\n".join(lines))
        self.assertEqual(parsed["data"], self.data)

    def test_realtime_bytes_are_ignored(self):
        noisy = self.capture[:1000] + b"\xf8\xfe" + self.capture[1000:]
        ok, lines, parsed = lb.check(noisy, "bnb")
        self.assertTrue(ok, "\n".join(lines))
        self.assertEqual(parsed["realtime_dropped"], 2)

    def test_wrong_kind_crc_and_truncation_fail(self):
        small = sample(5000)
        ok, _, _ = lb.check(lb.build_capture(small, "bnb", kind=4), "bnb")
        self.assertFalse(ok)
        corrupted = bytearray(self.capture)
        corrupted[5000] ^= 0x01   # one payload bit in a data message
        ok, lines, _ = lb.check(bytes(corrupted), "bnb")
        self.assertFalse(ok)
        self.assertIn("alternative conventions matching: none", "\n".join(lines))
        with self.assertRaises(lb.BackupError):
            lb.check(self.capture[:-15], "bnb")   # end message lost

    def test_alternative_convention_is_named(self):
        """If the unit used the big-endian constant, check fails but says which convention fits."""
        data = sample(4200)
        capture = bytearray(lb.build_capture(data, "bnb"))
        end = lb.SYSEX_HEADER + bytes([4, 0x60, 3])
        at = capture.rindex(end) + len(end)
        crc = lb.backup_crc(data, lb.PRODUCTS["bnb"]["magic"], ">")
        capture[at:] = lb.pack7(struct.pack("<I", crc)) + b"\xf7"
        ok, lines, _ = lb.check(bytes(capture), "bnb")
        self.assertFalse(ok)
        self.assertIn("constant stored big-endian", "\n".join(lines))


    def test_leading_fragment_is_skipped(self):
        """An unterminated message tail before the begin message (as in Sonicware's NOISE backup) is dropped."""
        fragment = lb.SYSEX_HEADER + bytes([4, 0x60, 2, 0x7F, 0x7F, 0x7F])
        ok, lines, parsed = lb.check(fragment + self.capture, "bnb")
        self.assertTrue(ok, "\n".join(lines))
        self.assertEqual(parsed["dropped"], len(fragment))
        self.assertIn("resynchronised", "\n".join(lines))
        with self.assertRaises(lb.BackupError):
            lb.check(b"\x01\x02\xf7" + self.capture, "bnb")   # stray bytes with no F0 at all


class PlainCrc(unittest.TestCase):
    def test_kind_without_constant(self):
        data = sample(5000)
        capture = lb.build_capture(data, "ambient-noise")
        parsed = lb.parse_capture(capture, "ambient-noise")
        self.assertEqual(parsed["crc_stored"], lb.zlib.crc32(data))
        ok, lines, _ = lb.check(capture, "ambient-noise")
        self.assertFalse(ok)                                       # short: length checks fail
        self.assertIn("OK      end CRC", "\n".join(lines))         # but the CRC rule holds
        self.assertIn("plain CRC-32", "\n".join(lines))


NOISE = Path(__file__).resolve().parent.parent / "firmware/other/downloads/ambient0-noise-backup/Noise_backup.syx"


@unittest.skipUnless(NOISE.exists(), "Sonicware's Ambient NOISE backup not in firmware/other/downloads/")
class SonicwareNoiseBackup(unittest.TestCase):
    def test_published_file_checks(self):
        ok, lines, parsed = lb.check(NOISE.read_bytes(), "ambient-noise")
        self.assertTrue(ok, "\n".join(lines))
        self.assertEqual(parsed["dropped"], 12)                    # the capture artefact at the start
        self.assertEqual(parsed["data"][0x80:0x85], b"N1.09")      # ninth NOISE table entry
        self.assertEqual(struct.unpack_from("<I", parsed["data"], 8)[0], 512000)   # slot size


class Diff(unittest.TestCase):
    def test_sector_runs_and_cli(self):
        a = sample()
        b = bytearray(a)
        b[0x10] ^= 1                     # sector 0
        b[0x1FFF] ^= 1                   # sector 1: joins the run
        b[0x401000:0x401004] = b"\0\0\0\0"   # flash 0xE57000 if the base inference holds
        runs = lb.diff(a, bytes(b), "bnb")
        self.assertEqual([(r[0], r[1], r[2]) for r in runs], [(0, 0x2000, 2), (0x401000, 0x402000, 1)])
        self.assertEqual(lb.region_name(0xA56000 + 0x401000, "bnb"), "0xE57000 16 KiB entries")
        with tempfile.TemporaryDirectory() as tmp:
            pa, pb = Path(tmp) / "a.syx", Path(tmp) / "b.bin"
            pa.write_bytes(lb.build_capture(a, "bnb"))
            pb.write_bytes(bytes(b))
            self.assertEqual(lb.main(["diff", str(pa), str(pa)]), 0)
            self.assertEqual(lb.main(["diff", str(pa), str(pb)]), 1)
            out = Path(tmp) / "raw.bin"
            self.assertEqual(lb.main(["extract", str(pa), str(out)]), 0)
            self.assertEqual(out.read_bytes(), a)
            self.assertEqual(lb.main(["extract", str(pa), str(out)]), 2)   # never overwrites


if __name__ == "__main__":
    unittest.main()

import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import liven_backup
import liven_dump as dump
import liven_midi
import sonicware_integrity as integrity

SYX = dump.probes.FIRMWARE / dump.probes.SOURCES["bnb"]["file"]


def transfer(data, kind=dump.KIND, length=None):
    def message(command, payload):
        return bytes.fromhex("f000480400000460") + bytes([command]) + integrity.pack7(payload) + b"\xf7"
    return (message(1, struct.pack("<II", kind, len(data) if length is None else length))
            + b"".join(message(2, data[i:i + 210]) for i in range(0, len(data), 210))
            + message(3, struct.pack("<I", zlib.crc32(data))))


class Captures(unittest.TestCase):
    def setUp(self):
        self.saved = dump.LENGTH, dict(dump.BUILDS), dump.TOP
        dump.LENGTH, dump.TOP = 1000, 1700
        dump.BUILDS = {"LOW": (0, b""), "HIGH": (700, b"")}
        self.flash = bytes(i * 7 & 255 for i in range(1700))

    def tearDown(self):
        dump.LENGTH, dump.BUILDS, dump.TOP = self.saved

    def test_two_captures_join_to_the_flash(self):
        low, high = (dump.parse_dump(transfer(self.flash[at:at + 1000])) for at in (0, 700))
        self.assertEqual(dump.join(low, high), self.flash)
        with self.assertRaisesRegex(ValueError, "overlap"):
            dump.join(low, b"\0" + high[1:])

    def test_damaged_captures_are_refused(self):
        good = transfer(self.flash[:1000])
        bad = bytearray(good); bad[60] ^= 1
        for raw in (bytes(bad), good[:-20], good[30:], transfer(self.flash[:1000], kind=6), transfer(self.flash[:900])):
            with self.assertRaises(ValueError):
                dump.parse_dump(raw)

    def test_a_dump_is_never_taken_for_a_backup(self):
        raw = transfer(self.flash[:1000])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "dump.syx"; path.write_bytes(raw)
            with self.assertRaisesRegex(liven_midi.Refused, "flash dump"):
                liven_midi.check_send(path, dump.digest(raw), 4, False, 100)
            self.assertNotEqual(liven_backup.main(["check", str(path)]), 0)


@unittest.skipUnless(SYX.is_file(), "official Bass&Beats .syx not present")
class Builds(unittest.TestCase):
    def test_only_the_listed_words_change_and_both_crcs_verify(self):
        source = integrity.unwrap_sysex(SYX.read_bytes())
        for build in dump.BUILDS:
            syx, recipe = dump.build_file(build)
            container = integrity.unwrap_sysex(syx)
            changed = sum(a != b for a, b in zip(source, container))
            self.assertEqual(len(container), len(source))
            self.assertLessEqual(changed, 30)
            self.assertTrue(all(a == b for _, a, b in integrity.verify(container, "livenbnb", provisional=True)))
            self.assertEqual(recipe["output"]["sha256"], dump.digest(syx))


if __name__ == "__main__":
    unittest.main()

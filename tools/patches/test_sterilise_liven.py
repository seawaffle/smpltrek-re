"""Tests for sterilise_liven.py. Skipped per donor when its official .syx is not in firmware/other/.
Run: python3 -B -m unittest discover -s tools/patches -p "test_sterilise_liven.py" -v"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sterilise_liven as sl

BINUTILS = (sl.BINUTILS / "tic6x-elf-objdump").exists()


def present(donor):
    return (sl.FIRMWARE / sl.DONORS[donor]["file"]).exists()


class Sterilise(unittest.TestCase):
    def test_system_only_donors_build_and_check(self):
        built = 0
        for donor in ("xfm", "8bit", "lofi12", "mega"):
            if not present(donor):
                continue
            with self.subTest(donor=donor):
                syx, recipe = sl.build(donor)
                lines = sl.check(donor, syx, decode=BINUTILS)
                self.assertEqual(sum("early-exit" in line for line in lines), 2)
                self.assertEqual(len(recipe["edits"]), 5)
                container = sl.integrity.unwrap_sysex(syx)
                source = sl.read_source(donor)
                changed = [i for i in range(len(source)) if source[i] != container[i]]
                self.assertLessEqual(len(changed), 2 + 1 + 8)   # two predicate bytes, family, two CRCs
                built += 1
        if not built:
            self.skipTest("no Liven donor .syx present")

    @unittest.skipUnless(present("xfm"), "XFM 3.0.46 not present")
    def test_tampering_is_refused(self):
        syx, _ = sl.build("xfm")
        container = bytearray(sl.integrity.unwrap_sysex(syx))
        container[0x1000] ^= 1                                   # an extra change, CRCs resealed
        resealed = sl.integrity.reseal(bytes(container), "livenbnb", provisional=True)
        with self.assertRaises(ValueError):
            sl.check("xfm", sl.integrity.wrap_sysex(resealed, 4))
        unpatched = sl.integrity.reseal(sl.read_source("xfm")[:16] + b"\x04\0\0\0" + sl.read_source("xfm")[20:],
                                        "livenbnb", provisional=True)
        with self.assertRaises(ValueError):                      # sealed for BnB but not sterilised
            sl.check("xfm", sl.integrity.wrap_sysex(unpatched, 4))
        with self.assertRaises(ValueError):                      # wrong device byte
            sl.check("xfm", sl.integrity.wrap_sysex(sl.integrity.unwrap_sysex(syx), 3))

    @unittest.skipUnless(present("ambient"), "Ambient 1.5.45 not present")
    def test_content_bundled_donor_refused(self):
        with self.assertRaises(ValueError):
            sl.build("ambient")


if __name__ == "__main__":
    unittest.main()

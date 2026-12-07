"""Tests for liven_probes.py. Skipped when the two official .syx sources are not in firmware/other/.
Run: python3 -B -m unittest discover -s tools -p "test_liven_probes.py" -v"""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import liven_probes as lp
import sonicware_integrity as integrity

present = all((lp.FIRMWARE / s["file"]).exists() for s in lp.SOURCES.values())


def crc_state(container):
    """(outer ok, inner ok) under the provisional Bass&Beats seeds, ignoring the family word."""
    checks = integrity.verify(container, "livenbnb", allow_family_mismatch=True, provisional=True)
    return tuple(stored == calculated for _, stored, calculated in checks)


@unittest.skipUnless(present, "official Liven .syx sources not present")
class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = {probe: lp.build(probe) for probe in lp.PROBES}
        cls.source = integrity.unwrap_sysex(lp.read_source("bnb"))

    def container(self, probe):
        return integrity.unwrap_sysex(self.built[probe][0])

    def test_each_probe_has_the_intended_crc_state_and_device(self):
        expected = {"P1": (False, True), "P2": (True, True), "P3": (True, True), "P4": (True, True),
                    "P5": (True, False), "H1": (True, True), "P6": (True, True)}
        for probe, state in expected.items():
            with self.subTest(probe=probe):
                self.assertEqual(crc_state(self.container(probe)), state)
                syx, recipe = self.built[probe]
                self.assertEqual(integrity.sysex_device(syx), 3 if probe == "P2" else 4)
                self.assertEqual(recipe["device"], integrity.sysex_device(syx))

    def test_header_words(self):
        self.assertEqual(self.container("P2"), self.source)                 # payload untouched
        self.assertEqual(integrity.word(self.container("P3"), 16), 3)
        self.assertEqual(integrity.word(self.container("P6"), 16), 4)
        for probe in ("P1", "P4", "P5", "H1"):
            self.assertEqual(integrity.word(self.container(probe), 16), 4)

    def test_payload_changes_are_exactly_the_planned_ones(self):
        p4 = self.container("P4")
        self.assertEqual(p4.count(b"P.BNB\0"), 1)
        self.assertEqual(p4.count(b"L.BNB\0"), 0)
        h1 = [e for e in self.built["H1"][1]["edits"] if "entry" in e["reason"]]
        self.assertEqual([e["new_hex"] for e in h1], ["1200000000800000"])
        for probe, (syx, recipe) in self.built.items():
            with self.subTest(probe=probe):
                self.assertLessEqual(sum(len(e["new_hex"]) // 2 for e in recipe["edits"]), 16)
                self.assertTrue(lp.check(recipe, syx))
        self.assertTrue(self.built["P5"][1]["do_not_execute"])
        self.assertIn("DO_NOT_EXECUTE", self.built["P5"][1]["name"])

    def test_tampered_file_or_recipe_refused(self):
        syx, recipe = self.built["P4"]
        broken = bytearray(syx)
        broken[5000] ^= 1
        with self.assertRaises(ValueError):
            lp.check(recipe, bytes(broken))
        bad = json.loads(json.dumps(recipe))
        bad["edits"].append({"offset": 0x1000, "old_hex": self.source[0x1000:0x1001].hex(),
                             "new_hex": "%02x" % (self.source[0x1000] ^ 1), "reason": "extra"})
        with self.assertRaises(ValueError):
            lp.check(bad, syx)

    def test_cli_build_writes_recipes_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(lp.main(["build", "P1", tmp]), 0)
            recipe = Path(tmp) / "P1_outer_crc_bit_flipped.recipe.json"
            self.assertEqual(lp.main(["check", str(recipe)]), 0)
            self.assertEqual(lp.main(["build", "P1", tmp]), 2)


if __name__ == "__main__":
    unittest.main()

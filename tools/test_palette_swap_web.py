"""Tests for the web port of the palette swap (site/palette-swap/palette-swap.js), run under Node and compared
byte for byte with tools/palette_swap.py. Skipped with a notice when node or the firmware corpus is absent.
Run: python3 -B -m unittest discover -s tools -p "test_palette*.py" -v"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import palette_swap as ps
import sonicware_integrity as integrity

MODULE = ROOT / "site/palette-swap/palette-swap.js"
NODE = shutil.which("node")

# argv: module, input file, target, output file. Prints one JSON line; writes the converted file on success.
DRIVER = r"""
const fs = require('fs');
const [modulePath, input, target, output] = process.argv.slice(1);
const swap = require(modulePath);
(async () => {
  try {
    const raw = new Uint8Array(fs.readFileSync(input));
    const { name, bytes } = await swap.readFirmware(input, raw);
    const { info, source } = swap.inspect(bytes);
    const result = { name, source, version: info.version, entry: info.entry, sections: info.sections };
    if (target !== source) {
      const { bytes: converted, changed } = swap.convert(bytes, info, target);
      fs.writeFileSync(output, converted);
      result.changed = changed;
    }
    console.log(JSON.stringify(result));
  } catch (error) {
    if (!(error instanceof swap.Refused)) throw error;
    console.log(JSON.stringify({ refused: error.message }));
  }
})();
"""

SYSTEM_ONLY = {   # official system-only releases, by the device they are sealed for
    "smpltrek": ["firmware/smpltrek/SmplTrek v3.0.148.zip", "firmware/smpltrek/SmplTrek v3.2.174.zip"],
    "lofi12": ["firmware/lofi12/Lofi-12XT_v1.1.156.zip", "firmware/lofi12/Lofi-12XT_v1.2.179.zip",
               "firmware/lofi12/Lofi-12XT_v1.5.205.zip"],
    "cydrums": ["firmware/cydrums/CyDrums_v1.1.84.zip", "firmware/cydrums/CyDrums_v2.0.97beta.zip"],
}
W1_SHA256 = "ed72341d53dc68e97acd747c3dcfae18cf5159ebd91d324ac5ff88cb827488d7"   # as tools/test_palette_swap.py

present = all((ROOT / path).exists() for paths in SYSTEM_ONLY.values() for path in paths)
needs = unittest.skipUnless(NODE and present, "node or the official firmware corpus (firmware/) not present")


@needs
class WebPort(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_js(self, path, target):
        output = self.dir / "out.bin"
        output.unlink(missing_ok=True)
        done = subprocess.run([NODE, "-e", DRIVER, str(MODULE), str(path), target, str(output)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout), (output.read_bytes() if output.exists() else None)

    def test_every_system_only_release_to_every_other_device_matches_python(self):
        for source, paths in SYSTEM_ONLY.items():
            for path in paths:
                data = next(integrity.inputs([ROOT / path]))[1]
                info = ps.parse_system_update(data)
                for target in ps.DEVICES:
                    with self.subTest(path=path, target=target):
                        result, converted = self.run_js(ROOT / path, target)
                        self.assertEqual(result.get("source"), source, result)
                        self.assertEqual(tuple(result["version"]), info["version"])
                        self.assertEqual((result["entry"], result["sections"]), (info["entry"], info["sections"]))
                        if target == source:
                            self.assertIsNone(converted)
                            continue
                        expected, changed = ps.convert(data, info, target)
                        self.assertEqual(converted, expected)
                        self.assertEqual(result["changed"], changed)

    def test_w1_image_by_hash(self):
        _, converted = self.run_js(ROOT / "firmware/lofi12/Lofi-12XT_v1.5.205.zip", "smpltrek")
        self.assertEqual(hashlib.sha256(converted).hexdigest(), W1_SHA256)

    def test_bare_bin_gives_the_same_file_as_the_zip(self):
        archive = ROOT / "firmware/cydrums/CyDrums_v1.1.84.zip"
        bare = self.dir / "CyDrums.bin"
        bare.write_bytes(next(integrity.inputs([archive]))[1])
        self.assertEqual(self.run_js(bare, "lofi12")[1], self.run_js(archive, "lofi12")[1])

    def test_stored_zip_member(self):
        data = next(integrity.inputs([ROOT / "firmware/lofi12/Lofi-12XT_v1.1.156.zip"]))[1]
        stored = self.dir / "stored.zip"
        with zipfile.ZipFile(stored, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("notes.txt", "x")
            archive.writestr("folder/Lofi-12 XT.bin", data)
        result, converted = self.run_js(stored, "cydrums")
        self.assertEqual(result.get("name"), "folder/Lofi-12 XT.bin", result)
        self.assertEqual(converted, ps.convert(data, ps.parse_system_update(data), "cydrums")[0])

    def refusal(self, path, target="smpltrek"):
        result, converted = self.run_js(path, target)
        self.assertIn("refused", result, result)
        self.assertIsNone(converted)
        return result["refused"]

    def test_refuses_content_bundled_release(self):
        path = ROOT / "firmware/smpltrek/SmplTrek v2.0.129.zip"
        if path.exists():
            self.assertIn("factory content", self.refusal(path, "lofi12"))

    def test_refuses_other_products(self):
        for name in ("firmware/other/ELZ_1_play_V3_1_149.zip", "firmware/other/MINIMAL_v1.0.58.zip",
                     "firmware/other/ELZ_1 v7.0.zip"):
            if (ROOT / name).exists():
                with self.subTest(name=name):
                    self.refusal(ROOT / name)

    def test_refuses_zip_without_an_update(self):
        path = ROOT / "firmware/cydrums/CyDrums_folder.zip"
        if path.exists():
            self.assertIn("no Sonicware update", self.refusal(path))

    def test_refuses_an_already_converted_file(self):
        data = next(integrity.inputs([ROOT / "firmware/lofi12/Lofi-12XT_v1.5.205.zip"]))[1]
        converted = self.dir / "SmplTrek.bin"
        converted.write_bytes(ps.convert(data, ps.parse_system_update(data), "smpltrek")[0])
        self.assertIn("converted already", self.refusal(converted, "cydrums"))

    def test_refuses_a_modified_file_and_junk(self):
        data = bytearray(next(integrity.inputs([ROOT / "firmware/smpltrek/SmplTrek v3.2.174.zip"]))[1])
        data[len(data) // 2] ^= 1
        flipped = self.dir / "flipped.bin"
        flipped.write_bytes(data)
        self.assertIn("does not check out", self.refusal(flipped, "lofi12"))
        junk = self.dir / "junk.bin"
        junk.write_bytes(b"NOPE" + bytes(64))
        self.assertIn("not a Sonicware", self.refusal(junk))
        junk.write_bytes(b"")
        self.refusal(junk)

    def test_refuses_a_damaged_zip(self):
        raw = bytearray((ROOT / "firmware/lofi12/Lofi-12XT_v1.2.179.zip").read_bytes())
        raw[len(raw) // 2] ^= 0x55                       # inside the compressed update
        damaged = self.dir / "damaged.zip"
        damaged.write_bytes(raw)
        self.assertIn("damaged", self.refusal(damaged))


if __name__ == "__main__":
    unittest.main()

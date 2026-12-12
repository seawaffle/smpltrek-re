"""The official Bass&Beats 1.1.27 app on the Liven board model (emulator/liven.py). It needs Sonicware's update file, and
the export comparison a unit's backup; neither is in the repository, and each test is skipped without them."""
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build import ROOT
import liven

SYX = liven.FIRMWARE / liven.PRODUCTS["livenbnb"]
CAPTURE = ROOT / "work/liven/bnb_expt_1.syx"


@unittest.skipUnless(shutil.which("g++") and SYX.is_file(), "needs the official Bass&Beats update")
class App(unittest.TestCase):
    def test_boots_to_a_running_panel_and_audio(self):
        with liven.Liven() as app:
            app.go(1.5)
            panel, audio = app.panel(), app.cpu.audio_output()[1]
            self.assertEqual(sorted(panel), list(range(7)))
            self.assertTrue(any(panel[0]))
            self.assertGreater(audio["transmitted_words"], 10000)
            self.assertEqual(audio["underruns"], 0)

    @unittest.skipUnless(CAPTURE.is_file(), "needs a backup captured from a unit")
    def test_export_sends_what_the_unit_sent(self):
        # The opening 2 s only; `liven.py --export` compares the whole 7,070,513 bytes (identical, 2026-12-09).
        real = CAPTURE.read_bytes()
        with liven.Liven(backup=liven.backup_bytes(CAPTURE)) as app:
            app.cpu.key_input(liven.PRM_LOCK, True); app.go(2)
            app.cpu.key_input(liven.PRM_LOCK, False); app.go(0.5)
            self.assertEqual(app.text(), "EXPT")
            self.assertEqual(app.cpu.uart_sent(0)[1], 0)
            app.cpu.key_input(liven.OK, True); app.go(0.1); app.cpu.key_input(liven.OK, False)
            sent = b""
            for _ in range(10):                                   # the model keeps the last 4096 bytes
                app.go(0.2)
                sent += app.cpu.uart_sent(0, len(sent))[0]
            self.assertEqual(len(sent), app.cpu.uart_sent(0)[1])
            self.assertGreater(len(sent), 5000)
            self.assertEqual(sent, real[:len(sent)])


if __name__ == "__main__":
    unittest.main()

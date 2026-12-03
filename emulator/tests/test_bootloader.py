"""BOOT 1.0.17 run from a power-on and re-entered through a local reset (emulator/bootloader.py). The bootloader
and the flash dump are Sonicware's and not in the repository: every test here is skipped without work/a4."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bootloader
from bootloader import Bootloader

present = bootloader.DUMP.is_file() and (bootloader.SECTIONS / "manifest.json").is_file()


@unittest.skipUnless(present, "needs the flash dump and its extracted bootloader (work/a4)")
class Boot(unittest.TestCase):
    def test_power_on_boots_the_installed_system(self):
        with Bootloader() as boot:
            boot.trace_waits()
            self.assertFalse(boot.power_hold())                      # every pin an input at a power-on
            self.assertEqual(boot.run(1200, until=lambda b: b.at("running SYSTEM") is not None), "until")
            self.assertEqual(boot.at("power_on_check returned 1"), 0.5076)   # ten 50 ms looks at the POWER key
            self.assertEqual(boot.at("power hold GP4[11] driven high"), 0.5076)
            self.assertAlmostEqual(boot.at("display: new picture"), 0.572, places=2)   # the logo
            self.assertLess(boot.at("running SYSTEM"), 1.0)
            self.assertEqual([ms for _, ms, _ in boot.sleeps], [50] * 11 + [2, 5])
            self.assertTrue(all(result == 0 and timeout == 1000 for _, _, timeout, _, _, result in boot.waits))
            self.assertEqual(sum(caller == 0xc7096a60 for _, _, _, caller, _, _ in boot.waits), 1)   # the logo's frame
            self.assertEqual((boot.failed(), boot.power_hold()), (False, True))
            self.assertEqual(boot.cpu.uart_sent(1)[1], 0)             # nothing sent to the panel MCU

    def test_power_key_not_held_does_nothing(self):
        with Bootloader(power_held=False) as boot:
            boot.trace_waits()
            boot.run(1500)
            self.assertIsNotNone(boot.at("power_on_check returned 0"))
            self.assertIsNone(boot.at("display: new picture"))
            self.assertFalse(boot.power_hold())

    def test_no_system_shows_the_logo_and_stays_on(self):
        with Bootloader(erase_system=True) as boot:
            boot.run(3000)
            self.assertIsNotNone(boot.at("display: new picture"))
            self.assertIsNone(boot.at("running SYSTEM"))
            self.assertEqual((boot.failed(), boot.power_hold()), (True, True))

    def reenter(self, teardown):
        boot = Bootloader(erase_system=True)
        boot.run(1500)
        boot.hold()
        self.assertEqual(boot.read32(bootloader.PSC0 + bootloader.MDCTL + 60) & 0x100, 0)
        boot.run(5)                                                   # held: time passes, nothing runs
        if teardown:
            boot.teardown()
            self.assertEqual([boot.read32(bootloader.PSC0 + bootloader.MDSTAT + 4 * m) & 63 for m in (0, 1)], [0, 0])
        boot.release()
        boot.trace_waits()
        boot.run(2500)
        return boot

    def test_reentry_finds_its_own_leftovers(self):
        for teardown in (True, False):
            with self.subTest(teardown=teardown), self.reenter(teardown) as boot:
                # power_on_check's "already passed" byte survives: it returns 2 at once, and the caller then waits 1 s
                self.assertEqual(boot.at("power_on_check returned 2"), 0.0076)
                self.assertEqual([ms for _, ms, _ in boot.sleeps], [50, 1000])
                self.assertEqual(len(boot.waits), 2)                  # the logo's frame and SYSTEM's header
                self.assertTrue(all(1.05 < start < 1.07 and result == 0 for start, _, _, _, _, result in boot.waits))
                self.assertEqual((boot.failed(), boot.power_hold()), (True, True))


if __name__ == "__main__":
    unittest.main()

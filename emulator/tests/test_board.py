import shutil
import math
import struct
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from cpu import CPU, CoreFault
from ir import Instruction, instruction


@unittest.skipUnless(shutil.which("g++"), "host g++ required")
class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="smpltrek-board-")
        cls.work = Path(cls.temporary.name)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def machine(self, texts=None):
        cpu = CPU(self.work, decode=False)
        cpu.enable_board()
        cpu.map(0x1000, 4096, 7)
        if texts is None:
            rows = [(0x1000, "b .S1 00001000", 0x1004), (0x1004, "nop 5", 0x1008)]
        else:
            texts = [*texts, "b .S2 b3", "nop 5"]
            rows = [(0x1000 + i * 4, text, 0x1004 + i * 4) for i, text in enumerate(texts)]
        for address, text, following in rows:
            compiled = (Instruction * 1)(instruction(address, text))
            cpu.install(address, following, False, address & ~31, 32, compiled)
        cpu.reset(0x1000, return_address=None if texts is None else 0xdead0000)
        return cpu

    @staticmethod
    def get(cpu, address):
        return struct.unpack("<I", cpu.read(address, 4))[0]

    @staticmethod
    def put(cpu, address, value):
        cpu.write(address, struct.pack("<I", value))

    def test_local_reset_restarts_the_cpu_and_keeps_time_and_the_board(self):
        with self.machine() as cpu:
            self.put(cpu, 0x01800104, 0x07060524)                     # INTMUX1: megamodule state, kept
            self.put(cpu, 0x01c20018, 24000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
            cpu.set_register("a4", 5); cpu.set_register("ier", 0x4003); cpu.set_register("istp", 0x2000)
            before = cpu.run(100000)
            cpu.map(0x3000, 4096, 7)
            cpu.install(0x3000, 0x3004, False, 0x3000, 32, (Instruction * 1)(instruction(0x3000, "b .S1 00003000")))
            cpu.install(0x3004, 0x3008, False, 0x3000, 32, (Instruction * 1)(instruction(0x3004, "nop 5")))
            cpu.local_reset(0x3000)
            state = cpu.state()
            self.assertEqual((state["pc"], state["cycles"]), (0x3000, before["cycles"]))
            r = state["registers"]
            self.assertEqual((r["a4"], r["ier"], r["istp"], r["csr"] & 3), (0, 1, 0, 0))   # CPU registers at reset
            self.assertEqual(self.get(cpu, 0x01800104), 0x07060524)
            self.assertEqual(self.get(cpu, 0x01c20020), 0x80)         # the timer still runs
            self.put(cpu, 0x01800040, 1 << 4)                         # EVTCLR0: the timer's event flag
            self.assertEqual(cpu.run(400000)["cycles"], before["cycles"] + 400000)   # a 1 ms period is 372000 cycles
            self.assertEqual(self.get(cpu, 0x01800000) >> 4 & 1, 1)   # and still raises its event
            self.assertEqual(cpu.state()["pc"] & ~31, 0x3000)        # in the new loop

    def test_liven_key_matrix_rows_are_driven_high(self):
        with self.machine() as cpu:
            with self.assertRaisesRegex(ValueError, "key index"):
                cpu.key_input(48, True)                                                # the SmplTrek board has 48 keys
            cpu.enable_board(3)
            self.enable_module(cpu, 0x01e27000, 3)
            gpio = 0x01e26000
            self.put(cpu, gpio + 0x10, 0xfffffff0); self.put(cpu, gpio + 0x1c, 15)     # GP0[0..3] outputs, all low
            # key, its row (GP0 pin), its column's bit in the GP4:GP5 pair
            for key, row, bit in ((0, 2, 16), (21, 3, 21), (31, 3, 31), (32, 0, 0), (58, 1, 10)):
                with self.subTest(key=key):
                    cpu.key_input(key, True)
                    self.assertEqual(self.get(cpu, gpio + 0x70), 0)
                    for driven in range(4):
                        self.put(cpu, gpio + 0x18, 1 << driven)
                        self.assertEqual(self.get(cpu, gpio + 0x70), 1 << bit if driven == row else 0)
                        self.put(cpu, gpio + 0x1c, 1 << driven)
                    cpu.key_input(key, False)

    def test_tim34_counts_on_its_own_in_dual_32_bit_mode(self):
        # Each half has its own period and event: T64P0_TINT34 64, T64P1_TINT34 48, TINTALL 25 and 86.
        for base, number, tick in ((0x01c20000, 64, 15.5), (0x01c21000, 48, 15.5), (0x01f0c000, 25, 2), (0x01f0d000, 86, 2)):
            with self.subTest(base=hex(base)), self.machine() as cpu:
                self.put(cpu, 0x01800104, 0x07060000 | number << 8 | 0x7f)            # interrupt 5 takes the event
                self.put(cpu, base + 0x18, 24000); self.put(cpu, base + 0x1c, 9)
                self.put(cpu, base + 0x24, 7); self.put(cpu, base + 0x20, 0x80)       # as the SmplTrek leaves it: off
                cpu.run(1000)
                self.assertEqual((self.get(cpu, base + 0x14), self.get(cpu, base + 0x44) >> 17 & 1), (0, 0))
                before = self.get(cpu, base + 0x10)
                self.put(cpu, base + 0x20, 0x00800080)
                cpu.run(math.ceil(9 * tick) - 1)
                self.assertEqual((self.get(cpu, base + 0x14), cpu.state()["registers"]["ifr"]), (8, 0))
                cpu.run(1)
                self.assertEqual((self.get(cpu, base + 0x14), cpu.state()["registers"]["ifr"]), (9, 1 << 5))
                self.assertEqual(self.get(cpu, base + 0x44) >> 17 & 1, 1)
                cpu.set_register("ifr", 0)
                cpu.run(int(10 * tick))                                               # PRD34 + 1 ticks later, again
                self.assertEqual((self.get(cpu, base + 0x14), cpu.state()["registers"]["ifr"]), (9, 1 << 5))
                self.assertGreater(self.get(cpu, base + 0x10), before)                # the 1:2 half isn't disturbed
                self.put(cpu, base + 0x20, 0x80); cpu.run(500)
                self.assertEqual(self.get(cpu, base + 0x14), 9)                       # stopped
                self.put(cpu, base + 0x24, 5)
                self.assertEqual(self.get(cpu, base + 0x14), 0)                       # held in reset
        with self.machine() as cpu:      # one shot: stops at the period
            base = 0x01c20000
            self.put(cpu, base + 0x1c, 3); self.put(cpu, base + 0x24, 6); self.put(cpu, base + 0x20, 0x00400000)
            cpu.run(1000)
            self.assertEqual((self.get(cpu, base + 0x14), self.get(cpu, base + 0x20)), (3, 0))
        with self.machine() as cpu:      # the prescaler isn't modelled, so it stops the run
            self.put(cpu, 0x01c2001c, 3); self.put(cpu, 0x01c20024, 0x1006)
            with self.assertRaisesRegex(ValueError, "prescaler"):
                self.put(cpu, 0x01c20020, 0x00800000)

    def test_timer0_tim34_requests_edma_channel_11(self):
        with self.machine() as cpu:
            cpu.map(0x2000, 4096, 7)
            cpu.write(0x2000, struct.pack("<4I", 1, 2, 3, 4))
            self.enable_module(cpu, 0x01c10000, 0)
            for i, value in enumerate((0, 0x2000, 4 << 16 | 4, 0x2100, 4 << 16 | 4, 0xffff, 0, 1)):
                self.put(cpu, 0x01c04000 + 11 * 32 + i * 4, value)
            self.put(cpu, 0x01c01030, 1 << 11)                                        # EESR
            self.put(cpu, 0x01c2001c, 9); self.put(cpu, 0x01c20024, 7); self.put(cpu, 0x01c20020, 0x00800000)
            cpu.run(150)
            self.assertEqual(struct.unpack("<4I", cpu.read(0x2100, 16)), (1, 0, 0, 0))
            cpu.run(160)
            self.assertEqual(struct.unpack("<4I", cpu.read(0x2100, 16)), (1, 2, 0, 0))

    def test_tim34_is_not_a_second_timer_in_64_bit_mode(self):
        with self.machine() as cpu:      # in the 64-bit mode ENAMODE34 is not a second timer (StarterWare sets both)
            base = 0x01c21000
            self.put(cpu, base + 0x18, 0xffffffff); self.put(cpu, base + 0x1c, 0xffffffff)
            self.put(cpu, base + 0x24, 3); self.put(cpu, base + 0x20, 0x00800080)
            cpu.run(372000)
            self.assertEqual(self.get(cpu, base + 0x10), 24000)

    def test_host1cfg_is_stored_under_the_kick_lock_and_intxclr_is_accepted(self):
        with self.machine() as cpu:
            self.assertEqual(self.get(cpu, 0x01c14044), 0x00700001)   # the boot ROM, as the unit reads it
            self.put(cpu, 0x01c14038, 0)                              # locked: the write is dropped
            self.put(cpu, 0x01c14044, 0xc0400800)
            self.assertEqual(self.get(cpu, 0x01c14044), 0x00700001)
            self.put(cpu, 0x01c14038, 0x83e70b13)
            self.put(cpu, 0x01c14044, 0xc0400800)
            self.assertEqual(self.get(cpu, 0x01c14044), 0xc0400801)   # bits 31-10; bit 0 as the unit reads it
            self.put(cpu, 0x01800184, 1)                              # INTXCLR
            self.assertEqual((self.get(cpu, 0x01800180), self.get(cpu, 0x01800184)), (0, 0))

    def test_a_psc_module_reset_puts_the_peripheral_back_to_its_reset_values(self):
        def move(cpu, psc, module, state):
            self.put(cpu, psc + 0xa00 + 4 * module, state); self.put(cpu, psc + 0x120, 1)
            cpu.run(32)
            self.assertEqual(self.get(cpu, psc + 0x800 + 4 * module) & 63, state)
        with self.machine() as cpu:
            move(cpu, 0x01e27000, 10, 3)                              # SPI1 on
            self.put(cpu, 0x01f0e000, 1); self.put(cpu, 0x01f0e004, 3); self.put(cpu, 0x01f0e050, 0x00010208)
            self.assertEqual(self.get(cpu, 0x01f0e050), 0x00010208)
            move(cpu, 0x01e27000, 10, 2)                              # Disable: the clock stops, nothing is reset
            move(cpu, 0x01e27000, 10, 3)
            self.assertEqual(self.get(cpu, 0x01f0e050), 0x00010208)
            move(cpu, 0x01e27000, 10, 0)                              # SwRstDisable: the module is reset
            move(cpu, 0x01e27000, 10, 3)
            self.assertEqual((self.get(cpu, 0x01f0e000), self.get(cpu, 0x01f0e004), self.get(cpu, 0x01f0e050)), (0, 0, 0))
            move(cpu, 0x01c10000, 0, 3)                               # EDMA3 CC0
            self.put(cpu, 0x01c00348, 0xffffffff); self.put(cpu, 0x01c01060, 0x00040000)   # DRAE1, IESR
            self.assertEqual((self.get(cpu, 0x01c00348), self.get(cpu, 0x01c01050)), (0xffffffff, 0x00040000))
            move(cpu, 0x01c10000, 0, 1)                               # SyncReset resets too
            move(cpu, 0x01c10000, 0, 3)
            self.assertEqual((self.get(cpu, 0x01c00348), self.get(cpu, 0x01c01050)), (0, 0))

    def test_power_on_profile(self):
        cpu = CPU(self.work, decode=False)
        with cpu:
            cpu.enable_board(profile=2)
            self.assertEqual([self.get(cpu, 0x01840000 + off) & 7 for off in (0, 0x20, 0x40)], [0, 7, 7])   # L2CFG, L1PCFG, L1DCFG
            self.assertEqual([self.get(cpu, 0x01848000 + 4 * n) for n in (128, 192, 199)], [0, 0, 0])       # MAR
            self.assertEqual((self.get(cpu, 0x01c14038), self.get(cpu, 0x01c1403c)), (0, 0))                 # KICK locked
            states = {(row["psc"], row["module"]): row["state"] for row in cpu.psc_modules()}
            self.assertEqual((states[0, 4], states[1, 6], states[1, 3], states[0, 0]),
                             ("Enable", "Enable", "SwRstDisable", "SwRstDisable"))                           # SPI0, DDR2; GPIO, EDMA off
            self.assertEqual(cpu.gpio_trace()[0], [])                                                        # GP4[11] not driven

    def test_interrupt_mux_event_latches_masks_and_clear(self):
        with self.machine() as cpu:
            self.assertEqual(self.get(cpu, 0x01800104), 0x07060504)
            self.put(cpu, 0x01800024, 1 << 4)  # event 36
            self.assertEqual(self.get(cpu, 0x01800004), 1 << 4)
            self.assertEqual(self.get(cpu, 0x018000a4), 0)
            self.put(cpu, 0x01800084, 0xffffffef)
            self.assertEqual(self.get(cpu, 0x018000a4), 1 << 4)
            self.put(cpu, 0x01800044, 1 << 4)
            self.assertEqual(self.get(cpu, 0x01800004), 0)

    def test_access_to_a_peripheral_whose_psc_module_is_off_is_recorded_and_faults_only_when_strict(self):
        program = ["ldbu .D1T1 *a4,a5", "nop 4", "ldw .D1T1 *a6,a7", "nop 4"]
        with self.machine(program) as cpu:
            cpu.set_register("a4", 0x01e00401)                            # USB0 POWER: PSC1 module 1, off at reset
            cpu.set_register("a6", 0x01c2201c)                            # I2C0 ICSAR: no PSC module
            self.assertEqual(cpu.run(100)["status"], "returned")
            rows, following = cpu.psc_violations()
            self.assertEqual([(r["address"], r["write"], r["psc"], r["module"], r["state"], r["pc"]) for r in rows],
                             [(0x01e00401, False, 1, 1, "SwRstDisable", 0x1000)])
            self.assertEqual(cpu.psc_violations(following), ([], following))
            modules = {(m["psc"], m["module"]): m for m in cpu.psc_modules()}
            self.assertEqual((modules[(1, 1)]["state"], modules[(1, 1)]["assumed"]), ("SwRstDisable", False))
            self.assertEqual((modules[(1, 6)]["state"], modules[(1, 6)]["assumed"]), ("Enable", True))   # DDR: hand-off
        with self.machine(program) as cpu:
            cpu.set_register("a4", 0x01e00401); cpu.set_register("a6", 0x01c2201c)
            cpu.psc_strict()
            with self.assertRaisesRegex(CoreFault, "PSC1 module 1 in state 0"):
                cpu.run(100)
        with self.machine(["nop 8"] * 4 + program) as cpu:                 # the transition takes 16 cycles
            self.put(cpu, 0x01e27a04, 3); self.put(cpu, 0x01e27120, 1)    # module 1 to Enable, then GO
            cpu.set_register("a4", 0x01e00401); cpu.set_register("a6", 0x01c2201c)
            cpu.psc_strict()
            self.assertEqual(cpu.run(200)["status"], "returned")
            self.assertEqual(cpu.psc_violations()[0], [])

    def test_mmio_capture_keeps_whole_sequences_folds_polls_and_filters(self):
        program = ["stw .D1T1 a5,*a4", "ldw .D1T1 *a4,a6", "nop 4", "ldw .D1T1 *a4,a6", "nop 4", "ldw .D1T1 *a4,a6",
                   "nop 4", "stw .D1T1 a5,*a7", "stw .D1T1 a8,*a4", "ldw .D1T1 *a4,a6", "nop 4"]
        with self.machine(program) as cpu:
            self.configure_i2c(cpu, pins=False)
            cpu.capture_start([(0x01c22000, 0x01c22004)])                # ICOAR only: the ICSAR store is outside
            for register, value in (("a4", 0x01c22000), ("a5", 0x55), ("a7", 0x01c2201c), ("a8", 0x66)):
                cpu.set_register(register, value)
            self.assertEqual(cpu.run(200)["status"], "returned")
            rows = cpu.capture_take(stop=True)
            self.assertEqual([(row["write"], row["value"], row["repeat"], row["pc"]) for row in rows],
                             [(True, 0x55, 1, 0x1000), (False, 0x55, 1, 0x1004), (False, 0x55, 1, 0x100c),
                              (False, 0x55, 1, 0x1014), (True, 0x66, 1, 0x1020), (False, 0x66, 1, 0x1024)])
            self.assertEqual(cpu.capture_take(), [])
        with self.machine(["stw .D1T1 a5,*a4", "ldw .D1T1 *a4,a6", "nop 4", "b .S1 00001004", "nop 5"]) as cpu:
            self.configure_i2c(cpu, pins=False)
            cpu.capture_start([(0x01c22000, 0x01c22004)])
            cpu.set_register("a4", 0x01c22000); cpu.set_register("a5", 0x22)
            cpu.run(5000)                                                # a poll: the same PC reading the same value
            rows = cpu.capture_take(stop=True)
            self.assertEqual(len(rows), 2)
            self.assertGreater(rows[1]["repeat"], 100)
            cpu.capture_start([(0x01c22000, 0x01c22004)], writes_only=True)
            cpu.run(1000)
            self.assertEqual(cpu.capture_take(stop=True), [])            # reads only: nothing kept
        with self.machine(["stw .D1T1 a5,*a4", "b .S1 00001000", "nop 5"]) as cpu:
            self.configure_i2c(cpu, pins=False)
            cpu.capture_start([(0x01c22000, 0x01c22004)], limit=4)       # a store every loop, never taken
            cpu.set_register("a4", 0x01c22000); cpu.set_register("a5", 0x22)
            cpu.run(1000)
            with self.assertRaisesRegex(RuntimeError, "dropped"):
                cpu.capture_take(stop=True)

    def test_stores_to_the_empty_emifa_chip_select_are_dropped_and_counted(self):
        # M1 bench I6 on the unit: three STW of 0 at 0x4630314e (so 0x4630314c), +4 and +8 completed with no
        # stall, exception or event flag. What a read returns there was not consistent, so reads still stop.
        with self.machine(["stw .D1T1 a5,*a4", "stw .D1T1 a5,*+a4(4)", "stb .D1T1 a5,*+a4(8)"]) as cpu:
            cpu.set_register("a4", 0x4630314e)
            self.assertEqual(cpu.run(100)["status"], "returned")
            self.assertEqual(cpu.emifa_state(), dict(stores_dropped=3, last_address=0x46303156, last_pc=0x1008))
            with self.assertRaisesRegex(ValueError, "unmapped"):
                cpu.write(0x4630314c, bytes(4))
        with self.machine(["ldw .D1T1 *a4,a5", "nop 4"]) as cpu:
            cpu.set_register("a4", 0x4630314c)
            with self.assertRaisesRegex(CoreFault, "unmapped"):
                cpu.run(100)
        for address in (0x3ffffffc, 0x60000000):
            with self.subTest(address=hex(address)), self.machine(["stw .D1T1 a5,*a4"]) as cpu:
                cpu.set_register("a4", address)
                with self.assertRaisesRegex(CoreFault, "unmapped"):
                    cpu.run(100)
        # RAM cannot sit in the range: a store would otherwise be kept or dropped depending on the path taken.
        with self.machine(["nop 1"]) as cpu:
            for address, size in ((0x40000000, 4096), (0x5ffff000, 4096), (0x3ffff000, 8192)):
                with self.assertRaisesRegex(ValueError, "EMIFA range"):
                    cpu.map(address, size, 3)
            cpu.map(0x3ffff000, 4096, 3)
            cpu.map(0x60000000, 4096, 3)
        with CPU(self.work, decode=False) as cpu:
            cpu.map(0x40000000, 4096, 3)
            with self.assertRaisesRegex(ValueError, "EMIFA range"):
                cpu.enable_board()
        # Enabling the board again starts the count afresh, as it does the other access counters.
        with self.machine(["stw .D1T1 a5,*a4"]) as cpu:
            cpu.set_register("a4", 0x40000000)
            cpu.run(100)
            self.assertEqual(cpu.emifa_state()["stores_dropped"], 1)
            cpu.enable_board()
            self.assertEqual(cpu.emifa_state(), dict(stores_dropped=0, last_address=0, last_pc=0))

    def test_cache_commands_complete_and_unknown_registers_remain_errors(self):
        with self.machine() as cpu:
            # The state the bootloader leaves, as read on the unit (M1 bench B1); L2CFG's identity bits stay.
            self.assertEqual([self.get(cpu, 0x01840000 + offset) for offset in (0, 0x20, 0x40)], [0x01010000, 4, 3])
            self.assertEqual([self.get(cpu, 0x01848000 + index * 4) for index in (17, 128, *range(192, 200))], [1, 1, 1, 1, 1, 1, 0, 0, 0, 1])
            self.put(cpu, 0x01840000, 0xffffffff)
            self.assertEqual(self.get(cpu, 0x01840000), 0x01010007)
            self.put(cpu, 0x01844010, 0xc2100000)
            self.put(cpu, 0x01844014, 1024)
            self.assertEqual(self.get(cpu, 0x01844010), 0xc2100000)
            self.assertEqual(self.get(cpu, 0x01844014), 0)
            self.put(cpu, 0x01848300, 0xffffffff)
            self.assertEqual(self.get(cpu, 0x01848300), 9)
            with self.assertRaisesRegex(ValueError, "unimplemented MMIO"):
                self.get(cpu, 0x01841008)
            self.assertEqual(self.get(cpu, 0xb0000000), 0x40311b1f)
            self.put(cpu, 0xb0000000, 0)
            self.assertEqual(self.get(cpu, 0xb0000000), 0x40311b1f)
            self.assertEqual(self.get(cpu, 0xb0000004), 0x40000004)

    def test_psc_commits_module_states_only_after_domain_transition(self):
        with self.machine() as cpu:
            for base in (0x01c10000, 0x01e27000):
                self.assertEqual(self.get(cpu, base + 0x80c) & 63, 0)
                self.put(cpu, base + 0xa0c, 3)
                self.assertEqual(self.get(cpu, base + 0x80c) & 63, 0)
                self.put(cpu, base + 0x120, 1)
                self.assertEqual(self.get(cpu, base + 0x128), 1)
                cpu.run(15)
                self.assertEqual(self.get(cpu, base + 0x128), 1)
                cpu.run(1)
                self.assertEqual(self.get(cpu, base + 0x128), 0)
                self.assertEqual(self.get(cpu, base + 0x80c), 0x1e03)   # LRST reads 0 outside the DSP's module
                self.put(cpu, base + 0xa0c, 2)
                self.put(cpu, base + 0x120, 1)
                cpu.run(16)
                self.assertEqual(self.get(cpu, base + 0x80c), 0xe02)

    def enable_module(self, cpu, base, module):
        self.put(cpu, base + 0xa00 + module * 4, 3)
        if (base, module) == (0x01c10000, 0):           # EDMA3_0: the channel controller and TC0 together
            self.put(cpu, base + 0xa04, 3)
        self.put(cpu, base + 0x120, 1)
        cpu.run(16)

    def configure_mmcsd(self, cpu, rate=0):
        self.enable_module(cpu, 0x01c10000, 5)
        self.put(cpu, 0x01c14148, 0x88222222)
        base = 0x01c40000
        self.put(cpu, base, 3)
        self.put(cpu, base + 4, 0x100 | rate)
        cpu.sd_clock_limit(rate >= 3)     # these tests count cycles at the fastest dividers, 93 and 46.5 MHz
        self.put(cpu, base + 0x14, 7)
        self.put(cpu, base, 0)
        return base

    def sd_command(self, cpu, base, index, argument=0, flags=0x200):
        self.get(cpu, base + 8)
        self.put(cpu, base + 0x34, argument)
        self.put(cpu, base + 0x30, index | flags)
        clocks = 48 + (80 if flags & 0x4000 else 0)
        if flags & 0x600:
            clocks += 144 if (flags & 0x600) == 0x400 else 56
        cpu.run(clocks * 4)
        status = self.get(cpu, base + 8)
        self.assertTrue(status & 4)
        self.assertFalse(status & 0xf8)
        return self.get(cpu, base + 0x44)

    def identify_sd(self, cpu):
        base = self.configure_mmcsd(cpu)
        self.sd_command(cpu, base, 0, flags=0x4000)
        self.sd_command(cpu, base, 55)
        self.sd_command(cpu, base, 55)
        self.sd_command(cpu, base, 0, flags=0x4000)  # CMD0 also resets an outstanding APP_CMD prefix
        self.assertEqual(self.sd_command(cpu, base, 8, 0x1aa), 0x1aa)
        self.assertEqual((self.get(cpu, base + 0x40) >> 16) & 255, 0x13)  # R7 CRC7 + end bit
        self.assertTrue(self.sd_command(cpu, base, 55) & 32)
        self.assertEqual(self.sd_command(cpu, base, 41, 0x40ff8000, 0x600), 0x80ff8000)
        self.assertEqual(self.get(cpu, base + 0x50), 63)  # R3 has reserved index/CRC fields
        self.sd_command(cpu, base, 2, flags=0x400)
        self.assertEqual(self.sd_command(cpu, base, 3) >> 16, 1)
        self.sd_command(cpu, base, 9, 0x10000, 0x400)
        csd = sum(self.get(cpu, base + 0x38 + i * 4) << (i * 32) for i in range(4))
        self.assertEqual(csd >> 126, 0)  # CSD v1.0 describes SDSC, not a tiny/invalid SDHC card
        c_size, multiplier, block_bits = (csd >> 62) & 4095, (csd >> 47) & 7, (csd >> 80) & 15
        self.assertEqual((c_size + 1) * (1 << (multiplier + 2 + block_bits)), cpu.sd_state()["size"])
        self.sd_command(cpu, base, 7, 0x10000, 0x300)
        self.sd_command(cpu, base, 55, 0x10000)
        self.sd_command(cpu, base, 6, 2)
        self.put(cpu, base, 4)
        self.sd_command(cpu, base, 16, 512)
        self.assertEqual(self.sd_command(cpu, base, 13, 0x10000), 0x900)
        return base

    def test_sd_identification_clocked_pio_read_and_fifo_backpressure(self):
        snapshots = []
        expected = bytes((i * 29 + 7) & 255 for i in range(512))
        for eager in (False, True):
            with self.subTest(eager=eager), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                image = bytearray(2 * 1024 * 1024); image[5 * 512:6 * 512] = expected
                cpu.sd_load(image); image[:] = bytes(len(image))
                base = self.identify_sd(cpu)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
                self.put(cpu, base + 0x20, 1)
                self.sd_command(cpu, base, 17, 5 * 512, 0xa200)
                cpu.run(64 * 8 - 1)
                self.assertFalse(self.get(cpu, base + 8) & 0x400)
                cpu.run(1)
                self.assertTrue(self.get(cpu, base + 8) & 0x400)
                self.assertEqual(self.get(cpu, base + 8), 0)  # ISR polling must terminate despite a full FIFO
                self.assertTrue(self.get(cpu, base + 12) & 8)  # the data remains in the FIFO
                self.assertTrue(self.get(cpu, base + 12) & 2)  # full FIFO holds the card clock
                cpu.run(10000)  # no data loss while the CPU leaves a full FIFO unserviced
                output = bytearray()
                for chunk in range(8):
                    if chunk:
                        cpu.run(64 * 8)
                    for _ in range(16):
                        output += cpu.read(base + 0x28, 4)
                self.assertEqual(bytes(output), expected)
                cpu.run(17 * 4)
                self.assertEqual(self.get(cpu, base + 8) & 0x1001, 0x1001)
                self.assertEqual(self.get(cpu, base + 0x24), 0)
                self.assertEqual(cpu.sd_state()["bytes_read"], 512)
                self.assertEqual(cpu.sd_read(5 * 512, 512), expected)
                snapshots.append((cpu.state(), cpu.sd_state(), output))
        self.assertEqual(snapshots[0], snapshots[1])

    def test_sd_receive_interrupts_arrive_at_the_same_cycle_with_and_without_an_event_for_every_byte(self):
        # The MMCSD model asks for an event only at a received byte that changes something visible (the FIFO
        # reaches its threshold, a block ends, DRRDY has to be raised again after a status read); the bytes in
        # between are clocked in when it is next consulted. With eager polling it is consulted every cycle,
        # which is the reference. A block is read by interrupt with both FIFO thresholds, in steps of a few
        # cycles between which only the CPU's interrupt flags are looked at: the cycle of every interrupt, every
        # status word and every byte must be the same.
        import random
        expected = bytes((i * 29 + 7) & 255 for i in range(512))
        for threshold, control in ((32, 0), (64, 4)):
            traces = []
            for eager in (False, True):
                with self.subTest(threshold=threshold, eager=eager), self.machine() as cpu:
                    cpu.board_eager_polling(eager)
                    image = bytearray(2 * 1024 * 1024); image[5 * 512:6 * 512] = expected
                    cpu.sd_load(image)
                    base = self.identify_sd(cpu)
                    self.put(cpu, 0x01800104, 15)                  # MMCSD0 INT0 -> interrupt 4
                    self.put(cpu, 0x01800040, 1 << 15); cpu.set_register("ifr", 0)
                    self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, control)
                    self.put(cpu, base + 0x20, 1)
                    self.put(cpu, base + 0x10, 0x401)              # DRRDY and DATDNE interrupt
                    self.sd_command(cpu, base, 17, 5 * 512, 0xa200)
                    rng, trace, output, done = random.Random(threshold), [], bytearray(), False
                    for _ in range(4000):
                        state = cpu.run(rng.randrange(1, 30))
                        if not state["registers"]["ifr"] & (1 << 4):
                            continue
                        status = self.get(cpu, base + 8)
                        trace.append((state["cycles"], status))
                        self.put(cpu, 0x01800040, 1 << 15); cpu.set_register("ifr", 0)
                        done = done or bool(status & 1)
                        words = (512 - len(output)) // 4
                        if not done:                               # DRRDY: at least `threshold` bytes are waiting
                            # With the lower threshold the flag is sometimes only cleared, and the next byte must
                            # raise it again. (At 64 the FIFO is then full and nothing more would arrive.)
                            words = min(words, rng.choice((0, 1, 4, 8, 8) if threshold == 32 else (1, 4, 8, 16)))
                        if not (done or status & 0x400):
                            words = 0                              # an interrupt whose flag a later byte took back
                        for _ in range(words):
                            output += cpu.read(base + 0x28, 4)
                        if len(output) == 512 and done:
                            break
                    for _ in range(4000):                          # what no further interrupt announced: a full FIFO
                        if len(output) == 512:                     # whose flag was cleared stops the card clock
                            break
                        try:
                            output += cpu.read(base + 0x28, 4)
                        except ValueError:
                            cpu.run(16)
                    self.assertEqual(bytes(output), expected)
                    self.assertGreater(len(trace), 512 // threshold)
                    traces.append((trace, cpu.state(), cpu.sd_state()))
            self.assertEqual(traces[0], traces[1], threshold)

    def test_a_128_mib_card_reports_its_capacity_and_reads_its_last_block(self):
        expected = bytes((i * 31 + 3) & 255 for i in range(512))
        size = 128 * 1024 * 1024
        with self.machine() as cpu:
            image = bytearray(size); image[-512:] = expected
            cpu.sd_load(image); del image
            base = self.identify_sd(cpu)                    # checks the CSD capacity against the image
            self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
            self.put(cpu, base + 0x20, 1)
            self.sd_command(cpu, base, 17, size - 512, 0xa200)
            output = bytearray()
            for chunk in range(8):
                cpu.run(64 * 8)
                for _ in range(16):
                    output += cpu.read(base + 0x28, 4)
            self.assertEqual(bytes(output), expected)
            with self.assertRaisesRegex(ValueError, "1 GiB"):
                cpu.sd_load(bytes(3 * 1024 * 1024))         # not a power of two

    def test_sd_pio_write_commits_after_data_crc_and_programming(self):
        with self.machine() as cpu:
            cpu.sd_load(bytes(2 * 1024 * 1024))
            base = self.identify_sd(cpu)
            expected = bytes((255 - i) & 255 for i in range(512))
            self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
            self.put(cpu, base + 0x20, 1)
            def fill(chunk):
                for word in range(16):
                    self.put(cpu, base + 0x2c, int.from_bytes(expected[chunk * 64 + word * 4:chunk * 64 + word * 4 + 4], "little"))
                self.assertFalse(self.get(cpu, base + 8) & 0x200)
            fill(0)                                          # the first 64 bytes before the command
            self.sd_command(cpu, base, 24, 7 * 512, 0x2a00)
            for chunk in range(8):
                if chunk:
                    self.assertTrue(self.get(cpu, base + 8) & 0x200)
                    fill(chunk)
                cpu.run(64 * 8)
            self.assertEqual(cpu.sd_read(7 * 512, 512), bytes(512))
            self.assertEqual(cpu.sd_state()["state"], 7)
            self.assertEqual(self.get(cpu, base + 8) & 0x1001, 0x1000)
            cpu.run(49 * 4 - 1)
            self.assertEqual(cpu.sd_state()["bytes_written"], 0)
            cpu.run(1)
            self.assertTrue(self.get(cpu, base + 8) & 1)
            self.assertEqual(cpu.sd_state()["bytes_written"], 512)
            self.assertEqual(cpu.sd_read(7 * 512, 512), expected)
            self.assertEqual(self.sd_command(cpu, base, 13, 0x10000), 0x900)

    def test_sd_write_command_is_held_until_its_fifo_has_data(self):
        # Enaga's unit session 2: CMD24 sent first and never fed gets no answer, not even a time-out. Fed, it goes out.
        with self.machine() as cpu:
            cpu.sd_load(bytes(2 * 1024 * 1024))
            base = self.identify_sd(cpu)
            self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
            self.put(cpu, base + 0x20, 1)
            self.get(cpu, base + 8)
            self.put(cpu, base + 0x34, 7 * 512); self.put(cpu, base + 0x30, 24 | 0xaa00)
            cpu.run(1_000_000)
            self.assertEqual(self.get(cpu, base + 8) & ~0x200, 0)
            for _ in range(16):
                self.put(cpu, base + 0x2c, 0x01020304)
            cpu.run(104 * 4 - 1)
            self.assertEqual(self.get(cpu, base + 8) & 4, 0)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 8) & 4, 4)

    def sd_read_by_cpu(self, cpu, base, sector):
        output = bytearray()
        self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
        self.put(cpu, base + 0x20, 1)
        self.sd_command(cpu, base, 17, sector * 512, 0xa200)
        for _ in range(8):
            cpu.run(64 * 8)
            for _ in range(16):
                output += cpu.read(base + 0x28, 4)
        cpu.run(17 * 4)
        self.assertEqual(self.get(cpu, base + 8) & 1, 1)
        return bytes(output)

    def test_sd_events_of_a_read_by_the_cpu_stay_in_er_and_put_the_next_dma_read_a_burst_ahead(self):
        # Enaga's unit session 26: a CPU read (no DMATRIG) leaves event 16 in ER though its channel is off. An EDMA
        # read armed without clearing it takes 64 bytes before there are any and stops a burst early: DRRDY and
        # TRNDNE, never DATDNE. With ECR written first it completes.
        expected = bytes((i * 29 + i // 512 + 7) & 255 for i in range(1024))
        for clear, eager in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(clear=clear, eager=eager), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                image = bytearray(2 * 1024 * 1024); image[5 * 512:7 * 512] = expected
                cpu.sd_load(image)
                base = self.identify_sd(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                self.assertEqual(self.get(cpu, 0x01c01000) & 0x10000, 0)
                self.assertEqual(self.sd_read_by_cpu(cpu, base, 5), expected[:512])
                self.assertEqual(self.get(cpu, 0x01c01000) & 0x10000, 0x10000)     # ER
                self.assertEqual(self.get(cpu, 0x01c00300) & 0x10000, 0)     # EMR: eight events, but the channel is off
                self.put(cpu, 0x01c00308, 0x10000)
                if clear:
                    self.put(cpu, 0x01c01008, 0x10000)
                for i, value in enumerate([0x110004, base + 0x28, 16 << 16 | 4, 0x5000, 0x40000, 0xffff, 0x400000, 16]):
                    self.put(cpu, 0x01c04200 + i * 4, value)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
                self.put(cpu, base + 0x20, 2)
                self.put(cpu, 0x01c01030, 0x10000)
                cpu.run(1)
                self.sd_command(cpu, base, 18, 5 * 512, 0x1a200)
                cpu.run(100_000)
                self.assertEqual(self.get(cpu, 0x01c01068) & 0x10000, 0x10000)     # the set is used up either way
                status = self.get(cpu, base + 8)
                if clear:
                    self.assertEqual(status & 0x1401, 0x1001)
                    self.assertEqual(cpu.read(0x5000, 1024), expected)
                    self.assertEqual(cpu.sd_state()["empty_dma_reads"], 0)
                else:
                    self.assertEqual(status, 0x1400)
                    self.assertEqual(cpu.read(0x5040, 960), expected[:960])
                    self.assertEqual(cpu.sd_state()["empty_dma_reads"], 16)
                    with self.assertRaisesRegex(ValueError, "FIFO empty"):         # by the CPU still an error
                        for _ in range(17):
                            cpu.read(base + 0x28, 4)

    def test_sd_write_by_the_cpu_leaves_its_events_in_er(self):
        with self.machine() as cpu:
            cpu.sd_load(bytes(2 * 1024 * 1024))
            base = self.identify_sd(cpu)
            self.enable_module(cpu, 0x01c10000, 0)
            self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
            self.put(cpu, base + 0x20, 1)
            for _ in range(16):
                self.put(cpu, base + 0x2c, 0)
            self.sd_command(cpu, base, 24, 7 * 512, 0x2a00)
            self.assertEqual(self.get(cpu, 0x01c01000) & 0x20000, 0)   # none at the start (SPRUH79C 25.2.7.2)
            cpu.run(64 * 8)
            self.assertEqual(self.get(cpu, 0x01c01000) & 0x20000, 0x20000)

    def test_sd_pinmux_timeout_address_errors_and_unsupported_commands(self):
        with self.machine() as cpu:
            cpu.sd_load(bytes(2 * 1024 * 1024))
            base = self.configure_mmcsd(cpu)
            self.put(cpu, 0x01c14148, 0)
            self.put(cpu, base + 0x30, 0x208)
            cpu.run((48 + 7) * 4)
            self.assertTrue(self.get(cpu, base + 8) & 16)
            self.assertEqual(cpu.sd_state()["commands"], 0)
            base = self.identify_sd(cpu)
            self.assertTrue(self.sd_command(cpu, base, 17, 1, 0xa200) & (1 << 30))
            self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
            self.put(cpu, base + 0x2c, 0)                    # a write command goes out only once its FIFO has data
            self.assertTrue(self.sd_command(cpu, base, 24, 2 * 1024 * 1024, 0xaa00) & (1 << 31))
            with self.assertRaisesRegex(ValueError, "unsupported SD command 32"):
                self.put(cpu, base + 0x30, 0x220)
            with self.assertRaisesRegex(ValueError, "before execution"):
                cpu.sd_load(bytes(2 * 1024 * 1024))

    def test_cmd55_carries_rca_0_before_cmd3_and_the_published_rca_after(self):
        def times_out(cpu, base, index, argument):
            self.get(cpu, base + 8)
            self.put(cpu, base + 0x34, argument)
            self.put(cpu, base + 0x30, index | 0x200)
            cpu.run(128 * 4)
            return bool(self.get(cpu, base + 8) & 16)                     # TOUTRS: no response
        with self.machine() as cpu:
            cpu.sd_load(bytes(2 * 1024 * 1024))
            base = self.identify_sd(cpu)
            self.assertTrue(times_out(cpu, base, 55, 0))                  # transfer state: RCA 1 only
            self.assertTrue(self.sd_command(cpu, base, 55, 0x10000) & 32)
            self.sd_command(cpu, base, 0, flags=0x4000)                   # re-initialised: idle, RCA 0
            self.assertTrue(times_out(cpu, base, 55, 0x10000))
            self.sd_command(cpu, base, 8, 0x1aa)
            self.assertTrue(times_out(cpu, base, 55, 0x10000))
            self.assertTrue(self.sd_command(cpu, base, 55) & 32)
            self.assertEqual(self.sd_command(cpu, base, 41, 0x40ff8000, 0x600), 0x80ff8000)
            self.assertTrue(times_out(cpu, base, 55, 0x10000))            # ready
            self.sd_command(cpu, base, 2, flags=0x400)
            self.assertTrue(times_out(cpu, base, 55, 0x10000))            # ident
            self.assertEqual(self.sd_command(cpu, base, 3) >> 16, 1)
            self.assertTrue(times_out(cpu, base, 55, 0))                  # stand-by: the published RCA only
            self.assertTrue(self.sd_command(cpu, base, 55, 0x10000) & 32)
            log, following = cpu.sd_log()
            self.assertEqual(following, len(log))
            cmd55 = [(row["argument"], row["answered"]) for row in log if row["command"] == "CMD55"]
            self.assertIn((0, False), cmd55)
            self.assertIn((0x10000, True), cmd55)
            self.assertEqual(log[-1]["sequence"], len(log) - 1)
            self.assertEqual(cpu.sd_log(following), ([], following))

    def test_sd_dma_short_scr_flush_and_sector_write_match_across_slices(self):
        snapshots = []
        for step, eager in ((1, False), (10000, False), (10000, True)):
            with self.subTest(step=step, eager=eager), self.machine() as cpu:
                cpu.sd_load(bytes(2 * 1024 * 1024)); cpu.board_eager_polling(eager)
                base = self.identify_sd(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                expected = bytes((i * 17 + 3) & 255 for i in range(512))
                cpu.write(0x4000, expected)
                for channel, src, dst, count, indices, cindices, frames in (
                        (16, base + 0x28, 0x5000, 2, 0x40000, 0x80000, 1),
                        (17, 0x4000, base + 0x2c, 16, 4, 64, 8)):
                    words = [0x100004 | channel << 12, src, count << 16 | 4, dst, indices, 0xffff, cindices, frames]
                    for i, value in enumerate(words):
                        self.put(cpu, 0x01c04000 + channel * 32 + i * 4, value)
                self.put(cpu, 0x01c01030, 0x30000)
                self.put(cpu, base + 0x1c, 8); self.put(cpu, base + 0x20, 1)
                self.sd_command(cpu, base, 55, 0x10000)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
                self.sd_command(cpu, base, 51, 0, 0x1a200)
                self.assertFalse(self.get(cpu, base + 0x30) & 0x10000)
                end = cpu.state()["cycles"] + 8 * 8 + 17 * 4
                while cpu.state()["cycles"] < end:
                    cpu.run(min(step, end - cpu.state()["cycles"]))
                self.assertEqual(cpu.read(0x5000, 8), b"\x02\x05" + bytes(6))
                self.assertTrue(self.get(cpu, 0x01c01068) & (1 << 16))
                self.assertTrue(self.get(cpu, base + 8) & 1)
                # CMD6 in check mode: high speed is there and would be selected; nothing is switched.
                for i, value in enumerate([0x110004, base + 0x28, 16 << 16 | 4, 0x5000,
                                            0x40000, 0xffff, 0x400000, 1]):
                    self.put(cpu, 0x01c04200 + i * 4, value)
                self.put(cpu, base + 0x1c, 64)
                self.sd_command(cpu, base, 6, 0x00fffff1, 0x1a200)
                end = cpu.state()["cycles"] + 64 * 8 + 17 * 4
                while cpu.state()["cycles"] < end:
                    cpu.run(min(step, end - cpu.state()["cycles"]))
                status = cpu.read(0x5000, 64)
                self.assertEqual(int.from_bytes(status[12:14], "big"), 3)  # default speed and high speed
                self.assertEqual(status[16] & 15, 1)   # function 1 of group 1 can be selected
                self.assertFalse(cpu.sd_state()["high_speed"])
                self.put(cpu, base + 0x1c, 512)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
                self.sd_command(cpu, base, 24, 9 * 512, 0x1aa00)
                end = cpu.state()["cycles"] + 512 * 8 + 49 * 4
                while cpu.state()["cycles"] < end:
                    cpu.run(min(step, end - cpu.state()["cycles"]))
                self.assertEqual(cpu.sd_read(9 * 512, 512), expected)
                self.assertEqual(self.get(cpu, 0x01c01068) & 0x30000, 0x30000)
                self.assertEqual(self.get(cpu, 0x01c01000) & 0x30000, 0)
                self.assertEqual(cpu.sd_state()["bytes_read"], 72)
                self.assertEqual(cpu.sd_state()["bytes_written"], 512)
                snapshots.append((cpu.state(), cpu.sd_state(), cpu.mmio_trace()))
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[0], snapshots[2])

    def test_sd_multiblock_dma_commits_each_block_and_stops_with_cmd12(self):
        snapshots = []
        for step, eager in ((1, False), (100000, False), (100000, True)):
            with self.subTest(step=step, eager=eager), self.machine() as cpu:
                cpu.sd_load(bytes(2 * 1024 * 1024)); cpu.board_eager_polling(eager)
                base = self.identify_sd(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                expected = bytes((i * 31 + i // 512) & 255 for i in range(1024))
                cpu.write(0x4000, expected)
                for channel, src, dst, indices, cindices in (
                        (16, base + 0x28, 0x5000, 0x40000, 0x400000),
                        (17, 0x4000, base + 0x2c, 4, 64)):
                    for i, value in enumerate([0x100004 | channel << 12, src, 16 << 16 | 4, dst,
                                                indices, 0xffff, cindices, 16]):
                        self.put(cpu, 0x01c04000 + channel * 32 + i * 4, value)
                self.put(cpu, 0x01c01030, 0x30000)
                self.put(cpu, base + 0x20, 2)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 6)
                self.sd_command(cpu, base, 25, 4 * 512, 0x1aa00)
                for block in range(2):
                    end = cpu.state()["cycles"] + 512 * 8 + 49 * 4
                    while cpu.state()["cycles"] < end:
                        cpu.run(min(step, end - cpu.state()["cycles"]))
                    self.assertEqual(cpu.sd_state()["bytes_written"], (block + 1) * 512)
                    self.assertEqual(cpu.sd_read(4 * 512, 1024), expected[:(block + 1) * 512] + bytes((1 - block) * 512))
                    self.assertEqual(self.get(cpu, base + 0x24), 1 - block)
                    self.assertEqual(bool(self.get(cpu, base + 8) & 1), bool(block))
                self.assertEqual(cpu.sd_state()["state"], 6)
                self.sd_command(cpu, base, 12, flags=0x300)
                self.assertEqual(cpu.sd_state()["state"], 4)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
                self.sd_command(cpu, base, 18, 4 * 512, 0x1a200)
                end = cpu.state()["cycles"] + 2 * (512 * 8 + 17 * 4)
                while cpu.state()["cycles"] < end:
                    cpu.run(min(step, end - cpu.state()["cycles"]))
                self.assertEqual(cpu.read(0x5000, 1024), expected)
                self.assertEqual(cpu.sd_state()["bytes_read"], 1024)
                self.assertEqual(cpu.sd_state()["state"], 5)
                self.sd_command(cpu, base, 12, flags=0x300)
                self.assertEqual(cpu.sd_state()["state"], 4)
                snapshots.append((cpu.state(), cpu.sd_state(), cpu.mmio_trace()))
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[0], snapshots[2])

    def test_sd_high_speed_switch_and_the_clock_each_mode_allows(self):
        # SD Physical Layer 2.00, 4.3.10: CMD6 in switch mode with function 1 of group 1 selects high speed, a clock
        # of up to 50 MHz in place of 25 MHz, and TRAN_SPEED in the CSD reads 0x5A; CMD0 returns to default speed.
        # The memory clock is 186 MHz / (2 x (CLKRT + 1)): CLKRT 3 is 23.25 MHz, 1 is 46.5 MHz, 0 is 93 MHz.
        image = bytes((i * 7 + i // 512) & 255 for i in range(2 * 1024 * 1024))
        def machine():
            cpu = self.machine().__enter__()
            cpu.sd_load(image)
            base = self.identify_sd(cpu)
            cpu.sd_clock_limit(True)
            self.enable_module(cpu, 0x01c10000, 0)
            cpu.map(0x4000, 8192, 3)
            self.put(cpu, 0x01c01030, 0x10000)
            return cpu, base
        def command(cpu, base, clkrt, index, argument=0, flags=0x200, size=0):
            """One command at the given divider; with `size`, its data read by EDMA into 0x5000."""
            self.put(cpu, base + 4, 0x100 | clkrt)
            if size:
                for i, value in enumerate([0x110004, base + 0x28, 16 << 16 | 4, 0x5000, 0x40000, 0xffff, 0x400000, size // 64]):
                    self.put(cpu, 0x01c04200 + i * 4, value)
                self.put(cpu, base + 0x1c, min(size, 512)); self.put(cpu, base + 0x20, 1)
                self.put(cpu, base + 0x74, 1); self.put(cpu, base + 0x74, 4)
            self.get(cpu, base + 8)
            self.put(cpu, base + 0x34, argument)
            self.put(cpu, base + 0x30, index | flags)
            cpu.run((48 + 144 + 80 + size * 8 + 64) * 4 * (clkrt + 1))
            return cpu.read(0x5000, size)
        cpu, base = machine()
        with cpu:
            # Default speed: 23.25 MHz is fine, and the check mode changes nothing.
            status = command(cpu, base, 3, 6, 0x00fffff1, 0x1a200, 64)
            self.assertEqual((int.from_bytes(status[12:14], "big"), status[16] & 15, cpu.sd_state()["high_speed"]), (3, 1, False))
            self.assertEqual(command(cpu, base, 3, 17, 9 * 512, 0x1a200, 512), image[9 * 512:10 * 512])
            # A function the card does not have (group 2, function 1) is refused, and then nothing is switched.
            status = command(cpu, base, 3, 6, 0x80ffff11, 0x1a200, 64)
            self.assertEqual((status[16] >> 4, status[16] & 15, cpu.sd_state()["high_speed"]), (15, 1, False))
            # The switch.
            status = command(cpu, base, 3, 6, 0x80fffff1, 0x1a200, 64)
            self.assertEqual((status[16] & 15, cpu.sd_state()["high_speed"]), (1, True))
            self.assertEqual(command(cpu, base, 1, 17, 11 * 512, 0x1a200, 512), image[11 * 512:12 * 512])   # 46.5 MHz
            # 0xF for a group keeps its function; the status reports the current one.
            status = command(cpu, base, 3, 6, 0x80ffffff, 0x1a200, 64)
            self.assertEqual((status[16] & 15, cpu.sd_state()["high_speed"]), (1, True))
            command(cpu, base, 3, 7, 0, 0)                           # deselect, to read the CSD
            command(cpu, base, 3, 9, 0x10000, 0x400)
            csd = sum(self.get(cpu, base + 0x38 + i * 4) << (i * 32) for i in range(4))
            self.assertEqual(csd >> 96 & 255, 0x5a)
            command(cpu, base, 3, 7, 0x10000, 0x300)
            with self.assertRaisesRegex(CoreFault, "high-speed mode"):
                command(cpu, base, 0, 17, 9 * 512, 0x1a200, 512)     # 93 MHz
        cpu, base = machine()
        with cpu:
            with self.assertRaisesRegex(CoreFault, "93000 kHz.*default-speed mode"):
                command(cpu, base, 0, 17, 9 * 512, 0x1a200, 512)
        cpu, base = machine()
        with cpu:
            command(cpu, base, 3, 6, 0x80fffff1, 0x1a200, 64)
            command(cpu, base, 3, 0, 0, 0x4000)                      # CMD0: default speed again
            self.assertFalse(cpu.sd_state()["high_speed"])
        cpu, base = machine()
        with cpu:
            with self.assertRaisesRegex(CoreFault, "46500 kHz.*default-speed mode"):
                command(cpu, base, 1, 17, 9 * 512, 0x1a200, 512)

    def configure_i2c(self, cpu, pins=True):
        base = 0x01c22000
        if pins:
            self.put(cpu, 0x01c14130, 0x2200)
        self.put(cpu, base + 0x24, 0)
        self.put(cpu, base + 0x30, 2)
        self.put(cpu, base + 0xc, 35)
        self.put(cpu, base + 0x10, 35)
        self.put(cpu, base + 0x1c, 0x18)
        self.put(cpu, base + 0x2c, 0)
        self.put(cpu, base + 0x24, 0x20)
        return base

    def i2c_write(self, cpu, register, value):
        base = 0x01c22000
        self.put(cpu, base + 0x14, 2)
        cpu.write(base + 0x20, bytes([register]))
        self.put(cpu, base + 0x24, 0x2e20)
        cpu.run(33480)  # nine 100 kHz address/ACK clocks
        cpu.write(base + 0x20, bytes([value]))
        cpu.run(33480 * 2 + 3720)  # two data/ACK bytes, one modeled STOP clock

    def test_i2c_clocked_write_stop_irq_and_reset_values(self):
        with self.machine() as cpu:
            base = 0x01c22000
            self.assertEqual(self.get(cpu, base + 8), 0x410)
            self.assertEqual(self.get(cpu, base + 0x2c), 1)
            self.assertEqual(self.get(cpu, base + 0x34), 0x4415)
            self.assertEqual(self.get(cpu, base + 0x38), 6)
            self.configure_i2c(cpu)
            self.put(cpu, 0x01800104, 36)
            self.put(cpu, base + 4, 16)
            self.assertEqual(self.get(cpu, base + 0x28), 5)
            self.assertEqual(self.get(cpu, base + 0x28), 0)  # ISR must drain XRDY by reading ICIVR
            self.assertEqual(self.get(cpu, base + 8) & 16, 0)
            self.put(cpu, base + 4, 0x20)
            self.put(cpu, base + 0x14, 2)
            self.put(cpu, base + 0x20, 3)
            self.put(cpu, base + 0x24, 0x2e20)
            cpu.run(33479)
            self.assertEqual(self.get(cpu, base + 8) & 0x1010, 0x1000)
            self.assertTrue(self.get(cpu, base + 0x24) & 0x2000)
            cpu.run(1)
            self.assertFalse(self.get(cpu, base + 0x24) & 0x2000)
            self.assertTrue(self.get(cpu, base + 8) & 16)
            cpu.write(base + 0x20, b"\xa2")
            cpu.run(33480 * 2 - 1)
            self.assertEqual(cpu.codec_register(0, 3), 0x10)
            cpu.run(1)
            self.assertEqual(cpu.codec_register(0, 3), 0xa2)
            self.assertTrue(self.get(cpu, base + 8) & 0x1000)
            cpu.run(3720)
            self.assertEqual(self.get(cpu, base + 8) & 0x1020, 0x20)
            self.assertEqual(self.get(cpu, base + 0x24) & 0x2c00, 0)
            self.assertEqual(self.get(cpu, base + 0x14), 2)  # internal countdown leaves ICCNT unchanged
            self.assertEqual(cpu.state()["registers"]["ifr"] & 16, 16)
            self.assertEqual(cpu.read(base + 0x29, 1), b"\0")  # high byte cannot acknowledge ICIVR
            self.assertEqual(self.get(cpu, base + 0x28), 6)
            self.assertEqual(self.get(cpu, base + 0x28), 0)
            state = cpu.codec_state()
            self.assertEqual((state["bytes_sent"], state["starts"], state["stops"], state["nacks"]), (2, 1, 1, 0))
            self.assertEqual(state["trace"], [dict(cycles=100440, page=0, register=3, value=0xa2)])

    def test_i2c_nack_missing_peer_pins_status_w1c_and_vector_priority(self):
        for pins, address in ((True, 0x19), (False, 0x18)):
            with self.subTest(pins=pins, address=address), self.machine() as cpu:
                base = self.configure_i2c(cpu, pins)
                self.put(cpu, base + 0x1c, address)
                self.put(cpu, base + 4, 0x26)
                self.put(cpu, base + 0x14, 2)
                self.put(cpu, base + 0x24, 0x2e20)
                cpu.run(33479)
                self.assertEqual(self.get(cpu, base + 8) & 6, 0)
                cpu.run(3721)
                self.assertEqual(self.get(cpu, base + 0x28), 2)  # NACK before ARDY/SCD
                self.assertEqual(self.get(cpu, base + 8) & 6, 4)  # reading status does not clear
                self.assertEqual(self.get(cpu, base + 0x28), 3)
                cpu.write(base + 9, b"\xff")  # upper-byte W1C cannot consume SCD
                self.assertTrue(self.get(cpu, base + 8) & 0x20)
                cpu.write(base + 8, b"\x20")
                self.assertEqual(self.get(cpu, base + 0x28), 0)
                self.assertEqual(cpu.codec_state()["register_writes"], 0)

    def test_i2c_repeated_start_receiver_backpressure_and_data_read_clear(self):
        with self.machine() as cpu:
            base = self.configure_i2c(cpu)
            self.put(cpu, base + 4, 4)
            self.put(cpu, base + 0x14, 1)
            self.put(cpu, base + 0x20, 3)  # codec register pointer only
            self.put(cpu, base + 0x24, 0x2620)  # no STOP, keep bus for repeated START
            cpu.run(66960)
            self.assertEqual(self.get(cpu, base + 8) & 0x1004, 0x1004)
            self.assertEqual(self.get(cpu, base + 0x28), 3)
            self.put(cpu, base + 0x14, 2)
            self.put(cpu, base + 4, 12)
            self.put(cpu, base + 0x24, 0x2c20)
            cpu.run(66960)
            self.assertEqual(cpu.read(base + 0x19, 1), b"\0")
            self.assertTrue(self.get(cpu, base + 8) & 8)
            self.assertEqual(self.get(cpu, base + 0x28), 4)
            self.assertEqual(self.get(cpu, base + 0x28), 0)
            cpu.run(100000)  # receive buffer holds the first byte; clock stretches until read
            self.assertEqual(cpu.codec_state()["bytes_received"], 1)
            self.assertEqual(cpu.read(base + 0x18, 1), b"\x10")
            log, _ = cpu.codec_log()
            self.assertEqual([(row["page"], row["register"], row["value"], row["read"]) for row in log], [(0, 3, 0x10, True)])
            self.assertEqual(cpu.codec_state()["trace"], [])             # the write trace leaves reads out
            self.assertFalse(self.get(cpu, base + 8) & 8)
            cpu.run(33480 + 3720)
            self.assertEqual(self.get(cpu, base + 0x18), 4)
            self.assertEqual(self.get(cpu, base + 8) & 0x3028, 0x2020)

    def test_i2c_codec_page_masks_defaults_and_software_reset_across_slices(self):
        for slice_cycles in (1, 1000):
            with self.subTest(slice_cycles=slice_cycles), self.machine() as cpu:
                base = self.configure_i2c(cpu)
                self.put(cpu, base + 0x14, 2)
                self.put(cpu, base + 0x20, 0)
                self.put(cpu, base + 0x24, 0x2e20)
                for at in range(0, 33480, slice_cycles):
                    cpu.run(min(slice_cycles, 33480 - at))
                self.put(cpu, base + 0x20, 1)  # select page 1
                for at in range(0, 70680, slice_cycles):
                    cpu.run(min(slice_cycles, 70680 - at))
                self.i2c_write(cpu, 65, 0x7f)
                self.assertEqual(cpu.codec_register(1, 65), 0x7f)
                self.i2c_write(cpu, 0, 0)
                self.i2c_write(cpu, 86, 0x0b)
                self.assertEqual(cpu.codec_register(0, 86), 0x0a)  # read-only status bits ignored
                self.i2c_write(cpu, 3, 0xa2)
                self.i2c_write(cpu, 1, 0x80)
                self.assertEqual(cpu.codec_register(0, 3), 0x10)
                self.assertEqual(cpu.codec_register(1, 65), 0x39)
                self.assertEqual(cpu.codec_register(0, 1), 0)  # reset self-clears
                self.assertEqual(cpu.codec_state()["software_resets"], 1)

    def test_i2c_reset_aborts_transfer_and_unsupported_modes_fault(self):
        with self.machine() as cpu:
            base = self.configure_i2c(cpu)
            self.put(cpu, base + 0x14, 2)
            self.put(cpu, base + 0x24, 0x2e20)
            cpu.run(1000)
            self.put(cpu, base + 0x24, 0)
            cpu.run(100000)
            self.assertEqual(self.get(cpu, base + 8), 0x410)
            self.assertEqual(cpu.codec_state()["register_writes"], 0)
            for offset, value in ((0x24, 0x2f20), (0x24, 0x2ea0), (0x24, 0x2e21), (0x24, 0x2e60),
                                  (0x2c, 2), (0x3c, 1)):
                with self.assertRaisesRegex(ValueError, "not implemented"):
                    self.put(cpu, base + offset, value)
            with self.assertRaisesRegex(ValueError, "unimplemented I2C register"):
                self.get(cpu, base + 0x40)
            with self.assertRaisesRegex(ValueError, "unimplemented codec"):
                cpu.codec_register(1, 10)

    def configure_mcasp(self, cpu, clocks=True, pins=True):
        self.enable_module(cpu, 0x01e27000, 7)
        if clocks:
            self.configure_i2c(cpu)
            for reg, value in ((3, 0xa2), (4, 0x20), (8, 0xd0), (9, 0x30)):
                self.i2c_write(cpu, reg, value)
        if pins:
            self.put(cpu, 0x01c14120, 0x00101010)
            self.put(cpu, 0x01c14124, 0x00000110)
        base = 0x01d00000
        self.put(cpu, base + 0x60, 0)
        self.put(cpu, base + 0xa0, 0)
        for side in (0x60, 0xa0):
            for reg, value in ((4, 0xffffffff), (8, 0x180f0), (12, 0x110), (24, 3), (28, 0xf)):
                self.put(cpu, base + side + reg, value)
        self.put(cpu, base + 0xb0, 0x80)
        for reg in (0x70, 0x74, 0xb4):                                   # ACLKRCTL, AHCLKRCTL, AHCLKXCTL: the stock writes 0
            self.put(cpu, base + reg, 0)
        self.put(cpu, base + 0x1b4, 1)
        self.put(cpu, base + 0x1b8, 2)
        self.put(cpu, base + 0x14, 0x2000)
        return base

    def test_mcasp_reset_aliases_clocked_words_status_and_receive_read_side_effect(self):
        with self.machine() as cpu:
            base = self.configure_mcasp(cpu)
            self.put(cpu, base + 0x44, 0x202)
            self.assertEqual(self.get(cpu, base + 0x60), 0x202)
            self.assertEqual(self.get(cpu, base + 0xa0), 0x202)
            self.put(cpu, base + 0x44, 0x606)
            self.assertTrue(self.get(cpu, base + 0x1b4) & 16)
            self.put(cpu, base + 0x2000, 0x12345678)
            self.assertFalse(self.get(cpu, base + 0xc0) & 32)
            self.put(cpu, base + 0x44, 0x1e1e)
            first = (cpu.state()["cycles"] // 7750 + 1) * 7750 + 3875
            cpu.run(first - cpu.state()["cycles"] - 1)
            self.assertEqual(cpu.audio_output()[1]["transmitted_words"], 0)
            cpu.run(1)
            data, state = cpu.audio_output()
            self.assertEqual(data, struct.pack("<I", 0x12345678))
            self.assertEqual(state["first_capture_cycle"], first)
            self.assertTrue(self.get(cpu, base + 0xc0) & 32)
            self.assertTrue(self.get(cpu, base + 0x1b8) & 32)
            self.assertEqual(self.get(cpu, base + 0x2000), 0)  # silence source
            self.assertFalse(self.get(cpu, base + 0x80) & 32)
            self.put(cpu, base + 0x60, 0)
            self.assertEqual(self.get(cpu, base + 0x44), 0x1e00)  # receiver alias preserves TX
            self.put(cpu, base + 0xa0, 0)
            self.assertEqual(self.get(cpu, base + 0x44), 0)

    def test_mcasp_silence_does_not_shift_without_codec_clocks_or_pinmux(self):
        for clocks, pins in ((False, True), (True, False)):
            with self.subTest(clocks=clocks, pins=pins), self.machine() as cpu:
                base = self.configure_mcasp(cpu, clocks, pins)
                self.put(cpu, base + 0x44, 0x1e1e)
                cpu.run(100000)
                self.assertEqual(cpu.audio_output()[1]["transmitted_words"], 0)
                self.assertEqual(cpu.audio_output()[1]["received_words"], 0)
                if not clocks:
                    self.assertEqual(self.get(cpu, base + 0x44), 0)  # reset release needs external clocks

    def test_mcasp_dma_linked_constant_ports_capture_order_and_completion_across_slices(self):
        snapshots = []
        for slice_cycles, eager in ((1, False), (1000000, False), (1000000, True)):
            with self.subTest(slice_cycles=slice_cycles, eager=eager), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                base = self.configure_mcasp(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                expected = [0x7fffffff, 0x80000000, 0x01020304, 0xabcdef01, 0x12345678, 0x98765432, 0, 1]
                adc = [0x80000000, 0, 0x12345678, 0xffffffff]
                backing = bytearray(struct.pack("<4I", *adc))
                cpu.audio_input(backing, loop=True)
                backing[:] = bytes(len(backing))  # the digital source owns a private copy
                cpu.write(0x4000, struct.pack("<8I", *expected))
                for param, receive, offset, link in ((0, True, 0, 0x4820), (1, False, 0, 0x4800),
                                                     (64, False, 16, 0xffff), (65, True, 16, 0xffff)):
                    opt = 0x100201 if receive else 0x101202
                    src, dst = (base + 0x2000, 0x5000 + offset) if receive else (0x4000 + offset, base + 0x2000)
                    indices = 0x40008 if receive else 0x80004  # FIFO side ignores nonzero B index
                    words = [opt, src, 0x40004, dst, indices, link, 0, 1]
                    for index, value in enumerate(words):
                        self.put(cpu, 0x01c04000 + param * 32 + index * 4, value)
                self.put(cpu, 0x01c01030, 3)
                self.put(cpu, base + 0x44, 0x606)  # initial XDATA request fills XBUF before frame start
                self.put(cpu, 0x01800104, 61)
                cpu.run(1)
                self.assertFalse(self.get(cpu, base + 0xc0) & 32)
                self.put(cpu, base + 0x44, 0x1e1e)
                first = (cpu.state()["cycles"] // 7750 + 1) * 7750 + 3875
                end = first + 7 * 3875
                while cpu.state()["cycles"] < end:
                    cpu.run(min(slice_cycles, end - cpu.state()["cycles"]))
                data, state = cpu.audio_output()
                self.assertEqual(data, struct.pack("<8I", *expected))
                self.assertEqual(cpu.read(0x5000, 32), struct.pack("<8I", *(adc * 2)))
                self.assertEqual(cpu.audio_input_state(), dict(source_words=4, position_words=0, loop=True,
                                                              words_from_source=8, zero_padding_words=0,
                                                              nonzero_words_received=6))
                self.assertEqual((state["transmitted_words"], state["received_words"], state["underruns"], state["overruns"]), (8, 8, 0, 0))
                self.assertEqual(state["last_capture_cycle"] - state["first_capture_cycle"], 7 * 3875)
                self.assertEqual(self.get(cpu, 0x01c01068) & 3, 3)
                self.assertEqual(self.get(cpu, base + 0xc4), 1)
                self.assertEqual(self.get(cpu, base + 0x84), 1)
                # STAT slot-parity bit 3 must not trigger INTCTL DMA-error bit 3.
                self.assertEqual(cpu.state()["registers"]["ifr"] & 16, 0)
                snapshots.append((cpu.state(), data, state, cpu.mmio_trace()))
                self.put(cpu, base + 0x44, 0)
                cpu.run(100000)
                self.assertEqual(cpu.audio_output()[1]["transmitted_words"], 8)
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[0], snapshots[2])

    def test_mcasp_audio_fifo_plays_and_records_eight_words_an_event_as_without_it(self):
        # SPRUH79C 23.0.21.3.4, 23.1.44-48: AFIFOREV 0x1000, WFIFOCTL 0x1010, WFIFOSTS 0x1014, RFIFOCTL 0x1018,
        # RFIFOSTS 0x101C; 64 words each way; an event to the host for every xNUMEVT words.
        WORDS = 32
        played = [(index * 0x01010101 + 0x80000001) & 0xffffffff for index in range(WORDS)]
        adc = [0x80000000, 0, 0x12345678, 0xffffffff]
        results = {}
        for fifo in (False, True):
            with self.subTest(fifo=fifo), self.machine() as cpu:
                base = self.configure_mcasp(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                cpu.audio_input(struct.pack("<4I", *adc), loop=True)
                cpu.write(0x4000, struct.pack(f"<{WORDS}I", *played))
                self.assertEqual([self.get(cpu, base + offset) for offset in (0x1000, 0x1010, 0x1014, 0x1018, 0x101c)],
                                 [0x44311100, 0x1004, 0, 0x1004, 0])
                per_event = 8 if fifo else 1
                # Constant-address data port, 32-bit words. With the FIFO: AB-synchronised, 8 words an event.
                for param, receive in ((0, True), (1, False)):
                    opt = (0x100201 if receive else 0x101202) | (4 if fifo else 0)
                    src, dst = (base + 0x2000, 0x5000) if receive else (0x4000, base + 0x2000)
                    step = per_event * 4 if fifo else 4
                    indices, frame = (0x40000, step << 16) if receive else (4, step)
                    counts = (per_event << 16 | 4, WORDS // per_event) if fifo else (0x10004, WORDS)
                    words = [opt, src, counts[0], dst, indices, 0x1ffff if not fifo else 0xffff, frame, counts[1]]
                    for index, value in enumerate(words):
                        self.put(cpu, 0x01c04000 + param * 32 + index * 4, value)
                if fifo:
                    with self.assertRaisesRegex(ValueError, "one serialiser"):
                        self.put(cpu, base + 0x1010, 0x10802)
                    for offset in (0x1010, 0x1018):
                        self.put(cpu, base + offset, 0x0801)      # 8 words an event, 1 word a transfer
                        self.put(cpu, base + offset, 0x10801)     # then enable
                self.put(cpu, 0x01c01030, 3)
                self.put(cpu, base + 0x44, 0x606)
                cpu.run(1)
                if fifo:        # the empty write FIFO asked at once and went on asking while it had room for 8:
                    self.assertEqual(self.get(cpu, base + 0x1014), WORDS - 1)   # all 32 came; one is in the serialiser
                self.put(cpu, base + 0x44, 0x1e1e)
                first = (cpu.state()["cycles"] // 7750 + 1) * 7750 + 3875
                cpu.run(first + (WORDS - 1) * 3875 - cpu.state()["cycles"])
                data, state = cpu.audio_output()
                self.assertEqual((state["transmitted_words"], state["received_words"], state["underruns"], state["overruns"]),
                                 (WORDS, WORDS, 0, 0))
                self.assertEqual(self.get(cpu, 0x01c00300), 0)    # no EDMA event missed
                results[fifo] = (data, cpu.read(0x5000, WORDS * 4), state["first_capture_cycle"], state["last_capture_cycle"])
                if fifo:
                    self.assertEqual(self.get(cpu, base + 0x101c), 0)
                    self.put(cpu, base + 0x1010, 0x0801)          # disabling flushes
                    self.assertEqual(self.get(cpu, base + 0x1014), 0)
        self.assertEqual(results[True][0], struct.pack(f"<{WORDS}I", *played))
        self.assertEqual(results[True][1], struct.pack("<4I", *adc) * (WORDS // 4))
        self.assertEqual(results[True], results[False])

    def test_mcasp_finite_adc_input_pads_eof_and_stays_still_with_receiver_reset(self):
        with self.machine() as cpu:
            for data in (b"", bytes(4), bytes(12)):
                with self.assertRaisesRegex(ValueError, "complete 32-bit slot pairs"):
                    cpu.audio_input(data)
            base = self.configure_mcasp(cpu)
            words = [0x80000000, 0, 0x12345678, 0xffffffff]
            cpu.audio_input(struct.pack("<4I", *words))
            cpu.run(20000)
            self.assertEqual(cpu.audio_input_state()["words_from_source"], 0)
            self.put(cpu, base + 0x60, 0x1e)
            first = (cpu.state()["cycles"] // 7750 + 1) * 7750 + 3875
            cpu.run(first - cpu.state()["cycles"])
            for index, expected in enumerate(words + [0, 0]):
                if index:
                    cpu.run(3875)
                self.assertEqual(self.get(cpu, base + 0x2000), expected)
            self.assertEqual(cpu.audio_input_state(), dict(source_words=4, position_words=4, loop=False,
                                                          words_from_source=4, zero_padding_words=2,
                                                          nonzero_words_received=3))
            self.assertEqual(cpu.audio_output()[1]["overruns"], 0)
            with self.assertRaisesRegex(ValueError, "before the first received slot"):
                cpu.audio_input(bytes(8))
            state = cpu.audio_input_state()
            self.put(cpu, base + 0x60, 0)
            cpu.run(20000)
            self.assertEqual(cpu.audio_input_state(), state)

    def test_mmcsd_scheduler_preserves_fraction_at_psc_stop_and_restart(self):
        states = []
        for eager in (False, True):
            with self.subTest(eager=eager), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                base = self.configure_mmcsd(cpu)
                self.put(cpu, base + 0x30, 0)
                self.put(cpu, 0x01c10a14, 2)   # Disable: the clock stops, the module is not reset
                self.put(cpu, 0x01c10120, 1)
                cpu.run(16)
                cpu.run(1000)
                self.enable_module(cpu, 0x01c10000, 5)
                cpu.run(175)
                self.assertEqual(self.get(cpu, base + 8), 0x200)
                cpu.run(1)
                self.assertEqual(self.get(cpu, base + 8), 4)
                states.append(cpu.state())
        self.assertEqual(states[0], states[1])

    def test_mcasp_overrun_underrun_irq_w1c_and_unsupported_configuration(self):
        with self.machine() as cpu:
            base = self.configure_mcasp(cpu)
            self.put(cpu, 0x01800104, 61)
            self.put(cpu, base + 0x44, 0x1e1e)
            cpu.run(30000)  # deliberately leave both buffers unserviced
            self.assertTrue(self.get(cpu, base + 0xc0) & 0x101)
            self.assertTrue(self.get(cpu, base + 0x80) & 0x101)
            self.assertTrue(cpu.state()["registers"]["ifr"] & 16)
            self.put(cpu, base + 0xc0, 1)
            self.assertEqual(self.get(cpu, base + 0xc0) & 0x101, 0)
            self.put(cpu, base + 0x2000, 0x7fffffff)
            cpu.run(3875)
            self.assertEqual(cpu.audio_output()[0][-4:], b"\0" * 4)  # underrun requires reset to recover
            cpu.run(4 * 7750)   # and it takes nothing more: the word just written stays, XDATA and XUNDRN stay clear
            self.assertEqual(self.get(cpu, base + 0xc0) & 0x21, 0)
            self.put(cpu, base + 0xa0, 0x1a00)
            self.put(cpu, base + 0xa0, 0x1e00)   # the serialiser's reset recovers it
            self.assertEqual(self.get(cpu, base + 0xc0) & 0x21, 0x20)
            self.put(cpu, base + 0x44, 0)
            with self.assertRaisesRegex(ValueError, "unimplemented McASP"):
                self.get(cpu, base + 0x40)
            with self.assertRaisesRegex(ValueError, "not implemented"):
                self.put(cpu, base + 0x4c, 1)
            self.put(cpu, base + 0xa8, 0)
            with self.assertRaisesRegex(ValueError, "supports only"):
                self.put(cpu, base + 0x44, 0x1e1e)

    def test_edma_fifo_width_and_alignment_fail_explicitly(self):
        for source, acnt, fwid in ((0x4004, 4, 2), (0x4000, 8, 2), (0x4000, 4, 1)):
            with self.subTest(source=source, acnt=acnt, fwid=fwid), self.machine() as cpu:
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                words = [1 | fwid << 8, source, 0x10000 | acnt, 0x5000, 0, 0xffff, 0, 1]
                for index, value in enumerate(words):
                    self.put(cpu, 0x01c04000 + index * 4, value)
                self.put(cpu, 0x01c01010, 1)
                with self.assertRaisesRegex(RuntimeError, "EDMA FIFO supports only"):
                    cpu.run(1)

    def test_mmcsd_reset_no_response_command_timing_and_interrupt_ack(self):
        with self.machine() as cpu:
            base = 0x01c40000
            self.assertEqual(self.get(cpu, base + 4), 255)
            self.assertEqual(self.get(cpu, base + 8), 0x200)
            self.assertEqual(self.get(cpu, base + 0x1c), 512)
            self.assertEqual(self.get(cpu, base + 0x24), 65535)
            base = self.configure_mmcsd(cpu, rate=1)
            self.put(cpu, 0x01800104, 15)  # MMCSD0 INT0 -> interrupt 4
            self.put(cpu, base + 0x10, 4)
            self.put(cpu, base + 0x30, 0x4000)  # CMD0, 80 init + 48 command clocks
            cpu.run(128 * 8 - 1)
            self.assertEqual(self.get(cpu, base + 8), 0x200)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 8), 4)
            self.assertEqual(self.get(cpu, base + 8), 0)  # every status flag clears on read
            self.assertEqual(cpu.state()["registers"]["ifr"] & (1 << 4), 1 << 4)
            self.put(cpu, 0x01800040, 1 << 15)
            cpu.set_register("ifr", 0)
            cpu.run(100)
            self.assertEqual(cpu.state()["registers"]["ifr"], 0)

    def test_mmcsd_absent_card_timeout_is_clocked_and_clear_on_read(self):
        with self.machine() as cpu:
            base = self.configure_mmcsd(cpu)
            self.put(cpu, base + 0x30, 0x208)  # CMD8 expects a 48-bit response
            cpu.run((48 + 7) * 4 - 1)
            self.assertEqual(self.get(cpu, base + 8) & 0x14, 0)
            cpu.run(1)
            # Reading an unrelated byte must not clear low-byte status events.
            self.assertEqual(cpu.read(base + 9, 1), b"\x00")
            self.assertEqual(self.get(cpu, base + 8), 0x10)
            self.assertEqual(self.get(cpu, base + 8), 0)
            self.assertEqual(self.get(cpu, base + 0x44), 0)
            self.put(cpu, base + 0x14, 0)  # TOR=0 disables response timeout
            self.put(cpu, base + 0x30, 0x208)
            cpu.run(10000)
            self.assertEqual(self.get(cpu, base + 8), 0)
            self.put(cpu, base, 3)  # reset aborts an outstanding command
            self.put(cpu, base, 0)
            self.put(cpu, base + 0x30, 0)
            cpu.run(192)
            self.assertEqual(self.get(cpu, base + 8), 0x204)

    def test_mmcsd_stopped_clock_psc_divider_and_explicit_unsupported_modes(self):
        with self.machine() as cpu:
            base = self.configure_mmcsd(cpu)
            self.put(cpu, base + 4, 0)  # clock disabled
            self.put(cpu, base + 0x30, 0)
            cpu.run(1000)
            self.assertEqual(self.get(cpu, base + 8), 0x200)
            self.assertTrue(self.get(cpu, base + 12) & 2)
            self.put(cpu, base + 4, 0x300)  # DIV4 -> 8 DSP cycles per bit
            self.put(cpu, 0x01c10a14, 2)   # Disable: the clock stops, the module is not reset
            self.put(cpu, 0x01c10120, 1)
            cpu.run(16)
            # 16 cycles elapsed before the PSC transition; finish those clocks later.
            cpu.run(1000)
            self.assertEqual(self.get(cpu, base + 8), 0)
            self.enable_module(cpu, 0x01c10000, 5)
            cpu.run(48 * 8)
            self.assertEqual(self.get(cpu, base + 8), 4)
            for offset in (0x4c, 0x54, 0x60):
                with self.assertRaisesRegex(ValueError, "unimplemented MMCSD"):
                    self.get(cpu, base + offset)
            for offset, value in ((0x64, 1), (0, 0x200), (0x30, 0x10000), (0x30, 0x1000)):
                with self.assertRaisesRegex(ValueError, "unsupported|not implemented"):
                    self.put(cpu, base + offset, value)

    def test_gpio_directions_set_clear_and_external_pin_levels(self):
        with self.machine() as cpu:
            with self.assertRaisesRegex(ValueError, "not enabled"):
                self.get(cpu, 0x01e26010)
            self.enable_module(cpu, 0x01e27000, 3)
            # Pair 0 starts with all inputs. An output latch cannot drive an input.
            self.put(cpu, 0x01e26018, 3)
            cpu.gpio_input(0, 0, False)
            cpu.gpio_input(0, 1, True)
            self.assertEqual(self.get(cpu, 0x01e26020) & 3, 2)
            self.put(cpu, 0x01e26010, 0xfffffffc)
            self.assertEqual(self.get(cpu, 0x01e26020) & 3, 3)
            self.put(cpu, 0x01e2601c, 1)
            self.assertEqual(self.get(cpu, 0x01e26020) & 3, 2)
            self.assertEqual(self.get(cpu, 0x01e26018), self.get(cpu, 0x01e26014))
            self.assertEqual(self.get(cpu, 0x01e2601c), self.get(cpu, 0x01e26014))
            self.assertEqual(self.get(cpu, 0x01e26070) & (1 << 11), 1 << 11)

    def test_gpio_rise_fall_latch_bank_interrupt_and_acknowledge(self):
        with self.machine() as cpu:
            self.enable_module(cpu, 0x01e27000, 3)
            self.put(cpu, 0x01800104, 72)  # GPIO bank 7 -> CPU interrupt 4
            self.put(cpu, 0x01e26008, 1 << 7)
            self.put(cpu, 0x01e2609c, 1 << 24)  # bank 7 pin 8 rising enable
            cpu.gpio_input(7, 8, True)
            cpu.run(1)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            self.assertEqual(self.get(cpu, 0x01e260ac), 1 << 24)
            self.put(cpu, 0x01e260ac, 1 << 24)
            self.assertEqual(self.get(cpu, 0x01e260ac), 0)
            cpu.set_register("ifr", 0)
            self.put(cpu, 0x01e260a0, 1 << 24)  # clear rising enable
            self.put(cpu, 0x01e260a4, 1 << 24)  # falling enable
            cpu.gpio_input(7, 8, False)
            cpu.run(1)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)

    def test_edma_shadow_permissions_aliases_param_ram_and_qdma_trigger_fault(self):
        with self.machine() as cpu:
            self.enable_module(cpu, 0x01c10000, 0)
            base = 0x01c00000
            self.put(cpu, base + 0x2230, 0x1234)  # no DRAE1 access yet
            self.assertEqual(self.get(cpu, base + 0x1020), 0)
            self.put(cpu, base + 0x348, 0x1200)
            self.put(cpu, base + 0x2230, 0x1234)
            self.assertEqual(self.get(cpu, base + 0x1020), 0x1200)
            self.assertEqual(self.get(cpu, base + 0x2220), 0x1200)
            self.put(cpu, base + 0x2228, 0x200)
            self.assertEqual(self.get(cpu, base + 0x1020), 0x1000)
            self.put(cpu, base + 0x2260, 0x1000)
            self.assertEqual(self.get(cpu, base + 0x1050), 0x1000)
            self.put(cpu, base + 0x2258, 0x1000)
            self.assertEqual(self.get(cpu, base + 0x1050), 0)
            self.put(cpu, base + 0x4804, 0xc0001000)
            self.assertEqual(self.get(cpu, base + 0x4804), 0xc0001000)
            self.put(cpu, base + 0x200, (64 << 5) | (7 << 2))
            self.put(cpu, base + 0x108c, 1)
            with self.assertRaisesRegex(ValueError, "QDMA transfer trigger"):
                self.put(cpu, base + 0x481c, 1)
            with self.assertRaisesRegex(ValueError, "unimplemented EDMA"):
                self.get(cpu, base + 0x700)

    def configure_spi(self, cpu, loopback=True, pins=True):
        self.enable_module(cpu, 0x01e27000, 10)
        base = 0x01f0e000
        self.put(cpu, base, 0)
        self.put(cpu, base, 1)
        self.put(cpu, base + 4, 3)
        self.put(cpu, 0x01c14134, 0x00100110)
        if pins:
            self.put(cpu, base + 0x14, 0xe01)
        self.put(cpu, base + 0x50, 0x00011308)
        self.put(cpu, base + 4, 0x01000003 | (0x10000 if loopback else 0))
        return base

    def configure_nor(self, cpu):
        self.enable_module(cpu, 0x01c10000, 4)
        base = 0x01c41000
        self.put(cpu, 0x01c1412c, 0x1111)
        self.put(cpu, 0x01c14130, 0x11)
        self.put(cpu, base, 1)
        self.put(cpu, base + 4, 3)
        self.put(cpu, base + 0x14, 0xe03)
        self.put(cpu, base + 0x50, 8)  # fastest divider: 16 DSP cycles/byte
        self.put(cpu, base + 4, 0x01000003)
        return base

    def nor_transfer(self, cpu, data, chip=0, release=True):
        base = 0x01c41000
        result = bytearray()
        for index, byte in enumerate(data):
            hold = not release or index + 1 < len(data)
            self.put(cpu, base + 0x3c, ((255 ^ (1 << chip)) << 16) | (0x10000000 if hold else 0) | byte)
            cpu.run(16)
            result.append(self.get(cpu, base + 0x40) & 255)
        return bytes(result)

    def test_nor_identification_and_configuration_are_the_units(self):
        # Bench M1, step C1: both devices answer 9F with C2 20 18; 15 reads 0F on device 0 and 07 on device 1.
        with self.machine() as cpu:
            self.configure_nor(cpu)
            for chip, configuration in ((0, 0x0f), (1, 0x07)):
                self.assertEqual(self.nor_transfer(cpu, b"\x9f\0\0\0\0", chip)[1:], b"\xc2\x20\x18\xc2")
                self.assertEqual(self.nor_transfer(cpu, b"\x15\0\0", chip)[1:], bytes([configuration] * 2))
            self.nor_transfer(cpu, b"\x06"); self.nor_transfer(cpu, b"\x20\0\0\0")   # busy: only status answers
            self.assertEqual(self.nor_transfer(cpu, b"\x9f\0")[1:], b"\xff")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0")[1:], b"\x03")

    def test_nor_status_wren_edges_chip_select_isolation_and_read_wrap(self):
        with self.machine() as cpu:
            self.configure_nor(cpu)
            source = bytearray(b"\x12\x34")
            cpu.nor_load(0, source, 0xfffffe)
            cpu.nor_load(0, b"\x56\x78")
            cpu.nor_load(1, b"\xab\xcd")
            source[0] = 0  # private copy
            self.assertEqual(self.nor_transfer(cpu, b"\x03\xff\xff\xfe\0\0\0\0")[4:], b"\x12\x34\x56\x78")
            self.assertEqual(self.nor_transfer(cpu, b"\x03\0\0\0\0\0", chip=1)[4:], b"\xab\xcd")
            self.nor_transfer(cpu, b"\x06", release=False)
            self.assertEqual(cpu.nor_stats()[0]["status"], 0)  # WEL waits for CS rising
            # Upper-byte control store releases CS without transmitting another byte.
            cpu.write(0x01c4103f, b"\0")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0\0"), b"\xff\x02\x02")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0", chip=1), b"\xff\0")
            self.nor_transfer(cpu, b"\x04")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0"), b"\xff\0")
            self.nor_transfer(cpu, b"\x06\0")  # WREN requires exactly eight clocks before CS rises
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0"), b"\xff\0")
            self.assertEqual(cpu.nor_stats()[0]["bytes_read"], 4)
            for chip, offset, size in ((2, 0, 1), (0, 0xffffff, 2)):
                with self.assertRaisesRegex(ValueError, "SPI NOR"):
                    cpu.nor_read(chip, offset, size)

    def test_nor_page_program_wel_busy_one_to_zero_and_page_wrap(self):
        with self.machine() as cpu:
            self.configure_nor(cpu)
            self.nor_transfer(cpu, b"\x02\0\x01\xff\x12\x34")  # no WREN: ignored
            cpu.run(372000)
            self.assertEqual(cpu.nor_read(0, 0x1ff, 1), b"\xff")
            self.nor_transfer(cpu, b"\x06")
            self.nor_transfer(cpu, b"\x02\0\x01\xff\x12\x34")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0")[1] & 1, 1)
            self.assertEqual(cpu.nor_read(0, 0x1ff, 1), b"\xff")  # pending mutation
            cpu.run(372000)
            self.assertEqual(cpu.nor_read(0, 0x1ff, 1), b"\x12")
            self.assertEqual(cpu.nor_read(0, 0x100, 1), b"\x34")  # page boundary wraps
            self.assertEqual(cpu.nor_read(0, 0x200, 1), b"\xff")
            self.assertEqual(self.nor_transfer(cpu, b"\x05\0")[1], 0)
            self.nor_transfer(cpu, b"\x06")
            self.nor_transfer(cpu, b"\x02\0\x01\xff\xf1")
            cpu.run(372000)
            self.assertEqual(cpu.nor_read(0, 0x1ff, 1), b"\x10")
            self.assertEqual(cpu.nor_stats()[0]["programs"], 2)
            self.assertEqual(cpu.nor_read(1, 0x1ff, 1), b"\xff")

    def test_nor_sector_erase_alignment_abort_busy_and_unknown_command(self):
        with self.machine() as cpu:
            self.configure_nor(cpu)
            cpu.nor_load(0, b"\0" * 4097, 0x1000)
            self.nor_transfer(cpu, b"\x06")
            self.nor_transfer(cpu, b"\x20\0\x10")  # incomplete address: no mutation
            self.assertEqual(cpu.nor_stats()[0]["status"], 2)
            self.nor_transfer(cpu, b"\x20\0\x1f\xff")
            self.nor_transfer(cpu, b"\x04")  # WRDI ignored while busy
            self.assertEqual(cpu.nor_stats()[0]["status"] & 1, 1)
            cpu.run(18600000)
            self.assertEqual(cpu.nor_read(0, 0x1000, 4096), b"\xff" * 4096)
            self.assertEqual(cpu.nor_read(0, 0x2000, 1), b"\0")
            self.assertEqual(cpu.nor_stats()[0]["erases"], 1)
            self.assertEqual(cpu.nor_stats()[0]["status"], 0)
            self.put(cpu, 0x01c4103c, 0x00fe0001)
            with self.assertRaisesRegex(RuntimeError, "unimplemented SPI NOR command 0x01"):
                cpu.run(16)

    def test_nor_spi0_full_duplex_dma_uses_channels_14_15_and_receives_exact_bytes(self):
        for slice_cycles in (1, 500):
            with self.subTest(slice_cycles=slice_cycles), self.machine() as cpu:
                base = self.configure_nor(cpu)
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                expected = b"\x91\x23\xa5\x7e\x18\x40\xc3\x5a"
                cpu.nor_load(1, expected, 0x123456)
                self.nor_transfer(cpu, b"\x03\x12\x34\x56", chip=1, release=False)
                for channel, src, dst, indices in ((14, base + 0x40, 0x5000, 0x10000),
                                                   (15, 0x4000, base + 0x3c, 1)):
                    words = [0x100000 | channel << 12, src, len(expected) << 16 | 1,
                             dst, indices, 0xffff, 0, 1]
                    for index, value in enumerate(words):
                        self.put(cpu, 0x01c04000 + channel * 32 + index * 4, value)
                self.put(cpu, 0x01c01030, (1 << 14) | (1 << 15))
                self.put(cpu, base + 8, 0x10000)
                for start in range(0, 500, slice_cycles):
                    cpu.run(min(slice_cycles, 500 - start))
                self.assertEqual(cpu.read(0x5000, len(expected)), expected)
                self.assertEqual(cpu.nor_stats()[1]["bytes_read"], len(expected))
                self.assertEqual(self.get(cpu, 0x01c01068) & 0xc000, 0xc000)
                self.assertEqual(self.get(cpu, 0x01c01000) & 0x30000, 0)  # MMCSD0 events were never emitted

    def test_spi_loopback_clocked_completion_buffering_and_read_clear(self):
        with self.machine() as cpu:
            base = self.configure_spi(cpu)
            self.put(cpu, base + 0x3c, 0x00fe00a5)
            self.put(cpu, base + 0x3c, 0x00fe005a)
            self.assertEqual(self.get(cpu, base + 0x40) & 0xa0000000, 0xa0000000)
            with self.assertRaisesRegex(ValueError, "overflow"):
                self.put(cpu, base + 0x3c, 0x11)
            cpu.run(319)
            self.assertTrue(self.get(cpu, base + 0x40) & 0x80000000)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 0x40), 0xa5)
            self.assertTrue(self.get(cpu, base + 0x40) & 0x80000000)
            cpu.run(320)
            self.assertEqual(self.get(cpu, base + 0x40), 0x5a)
            self.assertEqual(self.get(cpu, base + 0x10), 0x200)

    def test_spi_upper_control_byte_writes_do_not_transmit_and_missing_pins_stall(self):
        with self.machine() as cpu:
            base = self.configure_spi(cpu)
            cpu.write(base + 0x3f, bytes([0x10]))
            cpu.write(base + 0x3e, bytes([0xfe]))
            cpu.run(1000)
            self.assertTrue(self.get(cpu, base + 0x40) & 0x80000000)
            cpu.write(base + 0x3c, bytes([0x42]))
            cpu.run(320)
            self.assertEqual(self.get(cpu, base + 0x40), 0x42)
        with self.machine() as cpu:
            base = self.configure_spi(cpu, loopback=False, pins=False)
            self.put(cpu, base + 0x3c, 0x10fe00af)
            cpu.run(1000)
            self.assertTrue(self.get(cpu, base + 0x40) & 0x80000000)
            self.put(cpu, base + 0x14, 0xe01)
            cpu.run(1000)
            self.assertFalse(self.get(cpu, base + 0x40) & 0x80000000)

    def test_oled_commands_and_frame_are_supplied_only_by_spi_bytes(self):
        with self.machine() as cpu:
            base = self.configure_spi(cpu, loopback=False)
            self.enable_module(cpu, 0x01e27000, 3)
            self.put(cpu, 0x01c14134, 0x00180110)
            self.put(cpu, 0x01e26038, 0xfffff7ff)
            def send(value):
                self.put(cpu, base + 0x3c, 0x10fe0000 | value)
                cpu.run(320)
                self.assertEqual(self.get(cpu, base + 0x40), 255)
            for value in (0xb3, 0xf0, 0x81, 0xff, 0xa0, 7, 0xaf):
                send(value)
            self.put(cpu, 0x01e26040, 1 << 11)
            expected = bytes((i * 13) & 255 for i in range(8192))
            for value in expected:
                send(value)
            data, state = cpu.oled_frame()
            self.assertEqual(data, expected)
            self.assertEqual(state, {"bytes_received": 8192, "complete_frames": 1, "on": True,
                                     "first_frame_cycle": cpu.state()["cycles"],
                                     "contrast": 255, "remap": 7, "cursor": 0})

    def test_spi_hardware_dma_moves_ram_bytes_and_signals_completion(self):
        with self.machine() as cpu:
            base = self.configure_spi(cpu)
            self.enable_module(cpu, 0x01c10000, 0)
            cpu.map(0x4000, 8192, 3)
            cpu.write(0x4000, b"DMA!")
            self.put(cpu, 0x01800104, 8)
            self.put(cpu, 0x01800108, 0x0b0a097f)  # remove reset INT8's duplicate event-8 route
            self.put(cpu, 0x01c00348, 1 << 19)
            self.put(cpu, 0x01c01060, 1 << 19)
            words = [0x00113000, 0x4000, 0x00040001, base + 0x3c, 1, 0xffff, 0, 1]
            for index, value in enumerate(words):
                self.put(cpu, 0x01c04260 + index * 4, value)
            self.put(cpu, 0x01c01030, 1 << 19)
            self.put(cpu, base + 8, 0x10000)
            cpu.run(1)  # first device event is serviced at the next machine tick
            output = []
            for _ in range(4):
                cpu.run(320)
                output.append(self.get(cpu, base + 0x40) & 255)
            self.assertEqual(bytes(output), b"DMA!")
            self.assertEqual(self.get(cpu, 0x01c01068), 1 << 19)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            self.put(cpu, 0x01c01070, 1 << 19)
            self.assertEqual(self.get(cpu, 0x01c01068), 0)

    def test_edma_static_sets_and_chained_channels(self):
        # As the Liven apps refresh their display: one event, and completion codes start further channels.
        with self.machine() as cpu:
            self.enable_module(cpu, 0x01c10000, 0)
            cpu.map(0x4000, 8192, 3)
            cpu.write(0x4000, struct.pack("<4I", 10, 20, 30, 40))
            def param(number, *words):
                for index, value in enumerate(words):
                    self.put(cpu, 0x01c04000 + number * 32 + index * 4, value)
            static = (8, 0x400c, 0x00010004, 0x5010, 1, 0xffff, 0, 1)
            param(12, *static)                                                        # no EER bit, no completion
            param(2, 0x0040c000, 0x4000, 0x00020004, 0x5000, 0x00040004, 0xffff, 0, 1)   # TCCHEN, TCC 12
            self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
            self.assertEqual(struct.unpack("<5I", cpu.read(0x5000, 20)), (10, 0, 0, 0, 0))   # not complete: no chain
            self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
            self.assertEqual(struct.unpack("<5I", cpu.read(0x5000, 20)), (10, 20, 0, 0, 40))
            self.assertEqual(self.get(cpu, 0x01c01068), 0)                            # chaining alone sets no IPR bit
            self.assertEqual(self.get(cpu, 0x01c01018), 0)
            self.assertEqual(tuple(self.get(cpu, 0x01c04000 + 12 * 32 + i * 4) for i in range(8)), static)
            cpu.write(0x5010, bytes(4))
            param(2, 0x0080c000, 0x4000, 0x00020004, 0x5000, 0x00040004, 0xffff, 0, 1)   # ITCCHEN: intermediate only
            self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
            self.assertEqual(self.get(cpu, 0x5010), 40)                               # the static set works again
            cpu.write(0x5010, bytes(4))
            self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
            self.assertEqual(self.get(cpu, 0x5010), 0)
            param(2, 0x800, 0x4000, 0x00010004, 0x5000, 0, 0xffff, 0, 1)
            with self.assertRaisesRegex(CoreFault, "TCCMODE"):
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)

    def test_edma_a_ab_sync_indices_null_link_and_reload(self):
        for ab in (False, True):
            with self.subTest(ab=ab), self.machine() as cpu:
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                cpu.write(0x4000, struct.pack("<4I", 10, 20, 30, 40))
                # Reverse the source arrays into a forward destination. Software ESR
                # triggers work even when the channel's hardware event enable is clear.
                words = [4 if ab else 0, 0x400c, 0x00040004, 0x5000, 0x0004fffc, 0xffff, 0, 1]
                for index, value in enumerate(words):
                    self.put(cpu, 0x01c04040 + index * 4, value)
                for index in range(1 if ab else 4):
                    self.put(cpu, 0x01c01010, 1 << 2)
                    cpu.run(40)
                    self.assertEqual(cpu.read(0x5000, (4 if ab else index + 1) * 4),
                                     struct.pack("<4I", 40, 30, 20, 10)[:(16 if ab else (index + 1) * 4)])
                self.assertEqual(self.get(cpu, 0x01c04048), 0)
                self.assertEqual(self.get(cpu, 0x01c04054), 0xffff)
                # A completed descriptor reloads its linked descriptor before the next event.
                linked = [0, 0x4000, 0x00010004, 0x5010, 0, 0xffff, 0, 1]
                for index, value in enumerate(linked):
                    self.put(cpu, 0x01c04800 + index * 4, value)
                initial = [0, 0x4004, 0x00010004, 0x5014, 0, 0x4800, 0, 1]
                for index, value in enumerate(initial):
                    self.put(cpu, 0x01c04040 + index * 4, value)
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
                self.assertEqual(self.get(cpu, 0x01c04044), 0x4000)
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(40)
                self.assertEqual(cpu.read(0x5010, 8), struct.pack("<2I", 10, 20))

    def test_edma_transfer_controllers_registers_read_as_an_idle_controller(self):
        # SPRUH79C 16.4.3: REVID, TCCFG (4 FIFO entries, 64-bit bus, 128-byte FIFO), TCSTAT and the error registers.
        # REVID and TCSTAT's bit 8 as a unit reads them (Enaga's session 28).
        PSC0 = 0x01c10000
        with self.machine() as cpu:
            for module in (1, 2): self.put(cpu, PSC0 + 0xa00 + module * 4, 3)
            self.put(cpu, PSC0 + 0x120, 1); cpu.run(16)
            for base in (0x01c08000, 0x01c08400):
                self.assertEqual([self.get(cpu, base + off) for off in (0, 4, 0x100, 0x120, 0x12c)], [0x40008b00, 0x212, 0x100, 0, 0])
                self.put(cpu, base + 0x124, 0xffffffff); self.put(cpu, base + 0x140, 0xffffffff)
                self.put(cpu, base + 0x128, 0xd); self.put(cpu, base + 0x130, 1)
                self.assertEqual((self.get(cpu, base + 0x124), self.get(cpu, base + 0x140)), (0xd, 7))
                with self.assertRaisesRegex(ValueError, "unimplemented MMIO register"): self.get(cpu, base + 0x240)
            self.assertEqual(cpu.psc_violations()[0], [])
            # The channel controller's QUETCMAP as the unit reads it, and TCSTAT's DFSTRTPTR stepping with TC1's requests.
            self.put(cpu, PSC0 + 0xa00, 3); self.put(cpu, PSC0 + 0x120, 1); cpu.run(16)
            self.assertEqual(self.get(cpu, 0x01c00280), 0x10)
            cpu.map(0x4000, 8192, 3)
            self.put(cpu, 0x01c00240, 1 << 8)
            for count in range(1, 6):
                for index, value in enumerate([2 << 12, 0x4000, 0x00010004, 0x5000, 0, 0xffff, 0, 1]):
                    self.put(cpu, 0x01c04040 + index * 4, value)
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(16)
                self.assertEqual((self.get(cpu, 0x01c08100), self.get(cpu, 0x01c08500)), (0x100, 0x100 | (count & 3) << 11))

    def test_edma_memory_transfer_holds_its_controller_and_completes_at_its_end(self):
        # Enaga's unit session 28: 1,626 cycles a KiB between memories. The transfer's completion comes at its end,
        # a request queued behind it on the same controller waits, and the other controller is not held up.
        with self.machine() as cpu:
            for module in (0, 1, 2): self.enable_module(cpu, 0x01c10000, module)
            cpu.map(0x4000, 16384, 3)
            cpu.write(0x4000, bytes(range(256)) * 4)
            def param(number, source, destination, count):
                for index, value in enumerate([1 << 20 | number << 12, source, 1 << 16 | count, destination, 0, 0xffff, 0, 1]):
                    self.put(cpu, 0x01c04000 + number * 32 + index * 4, value)
            param(2, 0x4000, 0x5000, 1024); param(3, 0x4000, 0x6000, 4); param(4, 0x4000, 0x6100, 4)
            self.put(cpu, 0x01c00240, 1 << 8 | 1 << 12)           # channels 2 and 3 on queue 1, channel 4 on queue 0
            self.put(cpu, 0x01c01010, 7 << 2); cpu.run(100)
            self.assertEqual(self.get(cpu, 0x01c01068), 1 << 4)   # only TC0's short one has completed
            self.assertEqual((self.get(cpu, 0x01c08100) & 3, self.get(cpu, 0x01c08500) & 3), (0, 3))
            self.assertEqual(cpu.read(0x6000, 4), bytes(4))       # channel 3 has not started
            # QSTAT0, QSTAT1: the head's place, entries now, the most there were (SPRUH79C 16.4.2.4.2)
            self.assertEqual((self.get(cpu, 0x01c00600), self.get(cpu, 0x01c00604)), (0x010001, 0x020101))
            cpu.run(1400)
            self.assertEqual(self.get(cpu, 0x01c01068), 1 << 4)
            cpu.run(200)
            self.assertEqual(self.get(cpu, 0x01c01068), 7 << 2)
            self.assertEqual(self.get(cpu, 0x01c08500) & 3, 0)
            self.assertEqual((cpu.read(0x5000, 1024), cpu.read(0x6000, 4)), (bytes(range(256)) * 4, bytes(range(4))))
            self.assertEqual(self.get(cpu, 0x01c00604), 0x020002)

    def test_edma_transfer_goes_to_its_queues_controller_and_waits_while_that_is_off(self):
        # SPRUH79C 16.2.11: a channel's queue is its DMAQNUM field, Q0's requests go to TC0 and Q1's to TC1.
        # TC0 is PSC0 module 1 and TC1 module 2. That a request for a controller that is off waits is this model's
        # reading; it is recorded as a PSC violation with the DMA's PC.
        PSC0 = 0x01c10000
        def machine(queue):
            cpu = self.machine().__enter__()
            self.put(cpu, PSC0 + 0xa00, 3); self.put(cpu, PSC0 + 0x120, 1); cpu.run(16)     # the channel controller only
            cpu.map(0x4000, 8192, 3)
            cpu.write(0x4000, struct.pack("<2I", 0x11111111, 0x22222222))
            for index, value in enumerate([0x100004 | 2 << 12, 0x4000, 0x00020004, 0x5000, 0x00040004, 0xffff, 0, 1]):
                self.put(cpu, 0x01c04040 + index * 4, value)
            self.put(cpu, 0x01c00240, queue << 8)                 # DMAQNUM0: channel 2's queue
            return cpu
        for queue in (0, 1):
            with self.subTest(queue=queue), machine(queue) as cpu:
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(100)   # ESR: a manual trigger
                self.assertEqual(cpu.read(0x5000, 8), bytes(8))   # the controller is off: nothing moved
                rows, _ = cpu.psc_violations()
                self.assertEqual([(row["pc"], row["address"], row["psc"], row["module"], row["state"]) for row in rows],
                                 [(0xfffffff0, 0x01c08000 + 0x400 * queue, 0, 1 + queue, "SwRstDisable")])
                # The other controller does not help.
                self.put(cpu, PSC0 + 0xa00 + (2 - queue) * 4, 3); self.put(cpu, PSC0 + 0x120, 1); cpu.run(100)
                self.assertEqual(cpu.read(0x5000, 8), bytes(8))
                self.put(cpu, PSC0 + 0xa00 + (1 + queue) * 4, 3); self.put(cpu, PSC0 + 0x120, 1); cpu.run(100)
                self.assertEqual(cpu.read(0x5000, 8), struct.pack("<2I", 0x11111111, 0x22222222))
                self.assertEqual(self.get(cpu, 0x01c01068) & 4, 4)    # and completed
                self.assertEqual(len(cpu.psc_violations()[0]), 1)     # one record for the wait, not one a service
        with machine(2) as cpu:
            with self.assertRaisesRegex((ValueError, CoreFault), "queue with no transfer controller"):
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(100)
        with machine(1) as cpu:
            cpu.psc_strict()
            with self.assertRaisesRegex((ValueError, CoreFault), "PSC0 module 2"):
                self.put(cpu, 0x01c01010, 1 << 2); cpu.run(100)

    def test_edma_c_indices_and_a_sync_b_count_reload_across_frames(self):
        for ab in (False, True):
            with self.subTest(ab=ab), self.machine() as cpu:
                self.enable_module(cpu, 0x01c10000, 0)
                cpu.map(0x4000, 8192, 3)
                cpu.write(0x4000, struct.pack("<5I", 10, 20, 30, 40, 50))
                # C indices use the first array for AB sync, the last array for A sync.
                cidx = 0x0008000c if ab else 0x00040008
                words = [4 if ab else 0, 0x4000, 0x00020004, 0x5000, 0x00040004, 0x0002ffff, cidx, 2]
                for index, value in enumerate(words):
                    self.put(cpu, 0x01c04040 + index * 4, value)
                for frame in range(2):
                    for _ in range(1 if ab else 2):
                        self.put(cpu, 0x01c01010, 1 << 2)
                        cpu.run(40)
                    if frame == 0:
                        self.assertEqual(self.get(cpu, 0x01c04044), 0x400c)
                        self.assertEqual(self.get(cpu, 0x01c0404c), 0x5008)
                        self.assertEqual(self.get(cpu, 0x01c04048), 0x00020004)
                        self.assertEqual(self.get(cpu, 0x01c0405c), 1)
                self.assertEqual(cpu.read(0x5000, 16), struct.pack("<4I", 10, 20, 40, 50))

    def configure_uart(self, cpu, loopback=True):
        self.enable_module(cpu, 0x01e27000, 12)
        base = 0x01d0c000
        self.put(cpu, base + 0x20, 25)
        self.put(cpu, base + 0x24, 0)
        self.put(cpu, base + 0xc, 3)
        self.put(cpu, base + 8, 7)
        self.put(cpu, base + 0x30, 0x6001)
        self.put(cpu, base + 0x10, 0x10 if loopback else 0)
        return base

    def test_uart_baud_timing_loopback_fifo_status_and_receive_read_side_effect(self):
        with self.machine() as cpu:
            base = self.configure_uart(cpu)
            self.put(cpu, base, 0x5a)
            self.assertEqual(self.get(cpu, base + 0x14), 0x20)
            cpu.run(7999)  # 10 bits * 16x * divisor 25 * two DSP cycles per input clock
            self.assertEqual(self.get(cpu, base + 0x14), 0x20)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 0x14), 0x61)
            self.assertEqual(self.get(cpu, base), 0x5a)
            self.assertEqual(self.get(cpu, base + 0x14), 0x60)
            with self.assertRaisesRegex(ValueError, "UART input must be bytes"):
                cpu.uart_receive(1, 0xa1)  # bytes(int) would silently inject 161 zeros.
            self.assertEqual(self.get(cpu, base + 0x14), 0x60)
            cpu.uart_receive(1, b"ab")
            cpu.write(base, b"x")  # THR byte write must not read/pop RBR.
            self.assertEqual(self.get(cpu, base), ord("a"))
            self.assertEqual(self.get(cpu, base), ord("b"))

    def test_uart_receive_irq_fifo_clear_overrun_and_reset(self):
        with self.machine() as cpu:
            base = self.configure_uart(cpu, loopback=False)
            self.put(cpu, 0x01800104, 46)
            self.put(cpu, base + 4, 5)
            cpu.uart_receive(1, bytes(range(17)))
            cpu.run(1)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            self.assertEqual(self.get(cpu, base + 8) & 15, 6)
            self.assertEqual(self.get(cpu, base + 0x14) & 3, 3)
            self.assertEqual(self.get(cpu, base + 8) & 15, 4)
            self.assertEqual([self.get(cpu, base) for _ in range(16)], list(range(16)))
            self.assertEqual(self.get(cpu, base + 8) & 15, 1)
            cpu.uart_receive(1, b"z")
            self.put(cpu, base + 8, 3)
            self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)
            self.put(cpu, base + 0x30, 0)
            cpu.uart_receive(1, b"z")
            self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)

    def test_uart_receiver_time_out(self):
        # SPRUH79C 30.2.5.3.1 and Tables 30-4, 30-11. Divisor 25, 16x, 8 data bits: a bit is 800 cycles and four
        # character times are 44 bits whatever the parity and stop bits, 35,200 cycles.
        TIMEOUT, EVENT = 35200, 1 << 14               # UART1 is event 46: EVTFLAG1 bit 14
        def flag(cpu, clear=False):
            value = self.get(cpu, 0x01800004) & EVENT
            if clear: self.put(cpu, 0x01800044, EVENT)
            return bool(value)
        with self.machine() as cpu:
            base = self.configure_uart(cpu, loopback=False)
            self.put(cpu, base + 8, 0x81)             # trigger level 8
            self.put(cpu, base + 4, 1)                # ERBI
            cpu.uart_receive(1, b"abc")
            cpu.run(TIMEOUT - 1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu)), (0xc1, False))
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu, clear=True)), (0xcc, True))
            cpu.run(3 * TIMEOUT)                      # one interrupt, not one every four character times
            self.assertEqual((self.get(cpu, base + 8), flag(cpu)), (0xcc, False))
            # Reading a character clears it and starts the timer again, as does a character arriving.
            self.assertEqual((self.get(cpu, base), self.get(cpu, base + 8)), (ord("a"), 0xc1))
            cpu.run(TIMEOUT - 1)
            self.assertEqual(self.get(cpu, base + 8), 0xc1)
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu, clear=True)), (0xcc, True))
            cpu.uart_receive(1, b"d")
            self.assertEqual(self.get(cpu, base + 8), 0xc1)
            cpu.run(TIMEOUT - 1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu)), (0xc1, False))
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu, clear=True)), (0xcc, True))
            # An empty FIFO never times out.
            self.assertEqual([self.get(cpu, base) for _ in range(3)], [ord("b"), ord("c"), ord("d")])
            cpu.run(2 * TIMEOUT)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu)), (0xc1, False))
            # Clearing the receiver FIFO or holding the receiver in reset clears it.
            for clear in (lambda: self.put(cpu, base + 8, 0x83), lambda: self.put(cpu, base + 0x30, 0x4001)):
                cpu.uart_receive(1, b"e")
                cpu.run(TIMEOUT)
                self.assertEqual(self.get(cpu, base + 8), 0xcc)
                clear()
                self.assertEqual(self.get(cpu, base + 8), 0xc1)
                self.put(cpu, base + 0x30, 0x6001)
                flag(cpu, clear=True)
            # Seven-bit characters: 40 bit times.
            self.put(cpu, base + 0xc, 2)
            cpu.uart_receive(1, b"f")
            cpu.run(40 * 800 - 1)
            self.assertEqual(self.get(cpu, base + 8), 0xc1)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 8), 0xcc)
            self.put(cpu, base + 0xc, 3); self.put(cpu, base + 8, 0x83); flag(cpu, clear=True)
            # At the trigger level IIR goes on reading data-ready, and the interrupt is asserted again.
            cpu.uart_receive(1, bytes(8))
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu, clear=True)), (0xc4, True))
            cpu.run(TIMEOUT - 2)
            self.assertFalse(flag(cpu))
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu, clear=True)), (0xc4, True))
            # Without ERBI nothing is recorded in IIR; outside the FIFO mode there is no time-out.
            self.put(cpu, base + 8, 0x83); self.put(cpu, base + 4, 0)
            cpu.uart_receive(1, b"g")
            cpu.run(2 * TIMEOUT)
            self.assertEqual((self.get(cpu, base + 8), flag(cpu)), (0xc1, False))
            self.put(cpu, base + 8, 0); self.put(cpu, base + 4, 1); flag(cpu, clear=True)
            cpu.uart_receive(1, b"h")
            cpu.run(2 * TIMEOUT)
            self.assertEqual(self.get(cpu, base + 8), 4)

    def test_uart_time_out_delivers_the_tail_of_the_panel_stream(self):
        # Trigger level 8 and a stream that stops after 3 bytes: the bytes come at a character time each (8,000
        # cycles here), and the time-out is four character times of 11 bits after the last.
        with self.machine() as cpu:
            base = self.configure_uart(cpu, loopback=False)
            self.put(cpu, base + 8, 0x81); self.put(cpu, base + 4, 1)
            start = cpu.state()["cycles"]
            cpu.panel_stream()
            cpu.run(88698 + 16000)                    # the first message has arrived
            cpu.panel_stream(False)
            self.assertEqual(self.get(cpu, base + 8), 0xc1)
            cpu.run(start + 88698 + 16000 + 35200 - cpu.state()["cycles"] - 1)
            self.assertEqual(self.get(cpu, base + 8), 0xc1)
            cpu.run(1)
            self.assertEqual(self.get(cpu, base + 8), 0xcc)
            self.assertEqual([self.get(cpu, base) for _ in range(3)], [0xb0, 0, 0])

    def test_run_until_stops_at_an_interrupt_entry_or_an_edma_completion(self):
        with self.machine() as cpu:
            cpu.map(0x2000, 4096, 7)
            self.install_handler(cpu, 4)
            cpu.set_register("istp", 0x2000); cpu.set_register("ier", 0x12); cpu.set_register("csr", 0x101)
            self.put(cpu, 0x01800104, 4)              # TIMER64P0's low half -> CPU interrupt 4
            self.put(cpu, 0x01c20018, 1000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
            with self.assertRaisesRegex(ValueError, "one of"):
                cpu.run_until(10)
            with self.assertRaisesRegex(ValueError, "invalid stop"):
                cpu.run_until(10, interrupt=3)
            with self.assertRaisesRegex(ValueError, "invalid stop"):
                cpu.run_until(10, edma=32)
            first = cpu.run_until(100000, interrupt=4)
            self.assertEqual((first["status"], first["interrupt_count"]), ("stopped", 1))
            third = cpu.run_until(100000, interrupt=4, count=2)
            self.assertEqual((third["status"], third["interrupt_count"]), ("stopped", 3))
            self.assertIn(third["cycles"] - first["cycles"], (31030, 31031))  # two periods of 1001 counts at 24 MHz, 15.5 cycles each
            # The event not coming is the budget running out, and leaves no stop behind.
            short = cpu.run_until(100, interrupt=5)
            self.assertEqual((short["status"], short["cycles"]), ("budget", third["cycles"] + 100))
            self.assertEqual(cpu.run(4000)["status"], "budget")
            # The same run with and without the stops reaches the same state.
            end = cpu.state()
        with self.machine() as cpu:
            cpu.map(0x2000, 4096, 7)
            self.install_handler(cpu, 4)
            cpu.set_register("istp", 0x2000); cpu.set_register("ier", 0x12); cpu.set_register("csr", 0x101)
            self.put(cpu, 0x01800104, 4)
            self.put(cpu, 0x01c20018, 1000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
            cpu.run(end["cycles"] - cpu.state()["cycles"])
            self.assertEqual(cpu.state(), end)
        with self.machine() as cpu:
            self.enable_module(cpu, 0x01c10000, 0)
            cpu.map(0x4000, 8192, 3)
            cpu.write(0x4000, struct.pack("<4I", 10, 20, 30, 40))
            # Channel 2, A-synchronised, 4 words: the fourth trigger completes it. The timer's event is not used
            # here; each trigger is a write to ESR.
            for index, value in enumerate([0, 0x4000, 0x00040004, 0x5000, 0x00040004, 0xffff, 0, 1]):
                self.put(cpu, 0x01c04040 + index * 4, value)
            for trigger in range(4):
                self.put(cpu, 0x01c01010, 1 << 2)
                state = cpu.run_until(50, edma=2)
                self.assertEqual(state["status"], "stopped" if trigger == 3 else "budget")
            self.assertEqual(cpu.read(0x5000, 16), struct.pack("<4I", 10, 20, 30, 40))
            self.assertEqual(cpu.run_until(50, edma=2)["status"], "budget")

    def test_cache_model_write_buffer_waits_when_its_entries_are_taken(self):
        # With L1D off every store misses it; the line is in L2 after one load. A store a cycle fills the buffer's
        # 7 entries, which drain one every 6 cycles; the waits follow from that alone.
        BASE = 0xc0000000
        program = ["ldw .D2T1 *+b14(0),a5", "nop 4"] + [f"stw .D2T1 a5,*+b14({4 * i})" for i in range(20)]
        with self.machine(program) as cpu:
            cpu.map(BASE, 1 << 16, 3)
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 0); self.put(cpu, 0x01848300, 1)
            cpu.set_register("b14", BASE)
            cpu.cache_model()
            cpu.run(10000)
            total = cpu.cache_model_stats()["total"]
            cpu.reset(0x1000); cpu.set_register("b14", BASE)    # the cycle count starts again: the buffer is empty again
            cpu.run(10000)
            again = cpu.cache_model_stats()["total"]["write_buffer_stalls"]
        self.assertEqual((total["stores"], total["l1d_store_misses"], total["l2_store_misses"]), (20, 20, 0))
        t, waited, drained = 0, 0, []
        for _ in range(20):
            drained = [d for d in drained if d > t]
            if len(drained) == 7:
                waited += drained[0] - t; t = drained.pop(0)
            drained.append(max([t] + drained[-1:]) + 6); t += 1
        self.assertEqual(total["write_buffer_stalls"], waited)
        self.assertGreater(waited, 0)
        self.assertEqual(again, 2 * waited)

    def test_cache_model_write_buffer_can_make_a_load_miss_wait_for_it(self):
        BASE = 0xc0000000
        program = ["ldw .D2T1 *+b14(0),a5", "nop 4"] + [f"stw .D2T1 a5,*+b14({4 * i})" for i in range(3)] + \
                  ["ldw .D2T1 *+b14(4),a6", "nop 4"]
        def stalls(read_waits):
            with self.machine(program) as cpu:
                cpu.map(BASE, 1 << 16, 3)
                self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 0); self.put(cpu, 0x01848300, 1)
                cpu.set_register("b14", BASE)
                cpu.cache_write_buffer(read_waits=read_waits)
                cpu.cache_model()
                cpu.run(10000)
                return cpu.cache_model_stats()["total"]["write_buffer_stalls"]
        self.assertEqual(stalls(False), 0)          # three stores: the buffer never fills
        self.assertGreater(stalls(True), 0)         # the second load misses L1D while three entries drain

    def test_cache_model_counts_two_accesses_of_a_packet_that_share_an_l1d_bank(self):
        # SPRUFK5A 3.3.6.1. a4 and b4 point into lines L1D holds, 64 bytes apart (the same bank); MISS is in neither
        # cache, 32 KiB away. Each case is one packet: its two accesses, and the conflicts it counts.
        BASE, MISS = 0xc0000000, 0xc0008000
        cases = [(["ldw .D1T1 *+a4(0),a6", "ldw .D2T2 *+b4(0),b6"], 1),      # two reads of one bank
                 (["ldw .D1T1 *+a4(0),a6", "ldw .D2T2 *+b4(4),b6"], 0),      # of different banks
                 (["ldw .D1T1 *+a4(0),a6", "ldw .D2T2 *+b5(0),b6"], 0),      # of the same word
                 (["lddw .D1T1 *+a4(0),a7:a6", "ldw .D2T2 *+b4(4),b6"], 1),  # a doubleword uses two banks
                 (["lddw .D1T1 *+a4(0),a7:a6", "ldw .D2T2 *+b4(8),b6"], 0),
                 (["ldw .D1T1 *+a4(0),a6", "stw .D2T2 b6,*+b4(0)"], 1),      # a read and a write
                 (["ldw .D1T1 *+a4(0),a6", "stw .D2T2 b6,*+b5(0)"], 1),      # even of the same word
                 (["stw .D1T1 a6,*+a4(0)", "stw .D2T2 b6,*+b4(0)"], 1),      # two writes
                 (["ldw .D1T1 *+a4(0),a6", "stw .D2T2 b6,*+b7(0)"], 0)]      # the store misses L1D: the write buffer
        for texts, conflicts in cases:
            with self.subTest(texts=texts), CPU(self.work, decode=False) as cpu:
                cpu.enable_board()
                cpu.map(BASE, 1 << 16, 3); cpu.map(0x1000, 4096, 7)
                packets = [["ldw .D1T1 *+a4(0),a6"], ["ldw .D2T2 *+b4(0),b6"], ["nop 5"], texts, ["nop 5"]]
                at = 0x1000
                for texts_of in packets:
                    end = at + 4 * len(texts_of)
                    cpu.install(at, end, False, 0x1000, 32,
                                (Instruction * len(texts_of))(*(instruction(at + 4 * i, text) for i, text in enumerate(texts_of))))
                    at = end
                self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
                cpu.reset(0x1000, return_address=None)
                for name, value in (("a4", BASE), ("b4", BASE + 64), ("b5", BASE), ("b7", MISS)): cpu.set_register(name, value)
                cpu.cache_model()
                cpu.run(10)
                self.assertEqual(cpu.cache_model_stats()["total"]["bank_conflicts"], conflicts)

    def test_cache_model_counts_l1p_misses_and_those_out_of_sequence(self):
        # L1P is direct-mapped, 32 KiB of 32-byte lines: 0xc0000000 and 0xc0008000 share a line. Two lines in a row,
        # then a branch to 0xc0008000, which returns: three misses, of which the first and the branch target are out
        # of sequence; L2 (128-byte lines) misses twice. Run again, the first line and the target miss L1P again, each
        # having replaced the other, and the second line is still held; L2 holds all three.
        BASE, FAR = 0xc0000000, 0xc0008000
        rows = [(BASE + 4 * i, "nop 1") for i in range(14)] + [(BASE + 56, f"b .S1 {FAR:08x}"), (BASE + 60, "nop 5")]
        rows += [(FAR + 4 * i, "nop 1") for i in range(6)] + [(FAR + 24, "b .S2 b3"), (FAR + 28, "nop 5")]
        with CPU(self.work, decode=False) as cpu:
            cpu.enable_board()
            cpu.map(BASE, 1 << 16, 7)
            for address, text in rows:
                cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840020, 4); self.put(cpu, 0x01848300, 1)
            cpu.cache_model()
            cpu.reset(BASE, return_address=0xdead0000); cpu.run(1000)
            first = cpu.cache_model_stats()
            cpu.reset(BASE, return_address=0xdead0000); cpu.run(1000)
            second = cpu.cache_model_stats()
        counts = lambda stats: tuple(stats["total"][k] for k in ("l1p_misses", "l1p_branch_misses", "l1p_l2_misses", "l1p_l2_branch_misses"))
        self.assertEqual(first["l1p_bytes"], 32768)
        self.assertEqual(counts(first), (3, 2, 2, 2))
        self.assertEqual({row["pc"] for row in first["rows"] if row["l1p_misses"]}, {BASE, BASE + 32, FAR})
        self.assertEqual(counts(second), (5, 4, 2, 2))

    def test_cache_model_counts_the_stalls_of_l1p_misses_in_sequence_by_how_dense_the_code_is(self):
        # SPRUFK5A 2.7.2, Table 2-13 (L2 cache): a miss in sequence stalls 6 cycles less those the fetch packet before
        # it took to dispatch. Four fetch packets in a row, each of 1, 2 or 8 execute packets: the three misses in
        # sequence stall 5, 4 and 0 cycles each.
        BASE = 0xc0000000
        texts = ["add .L1 a1,a2,a3", "add .L2 b1,b2,b3", "add .S1 a4,a5,a6", "add .S2 b4,b5,b6",
                 "add .D1 a7,a8,a9", "add .D2 b7,b8,b9", "mpy .M1 a10,a11,a12", "mpy .M2 b10,b11,b12"]
        for packets, stalls in ((1, 15), (2, 12), (8, 0)):
            with self.subTest(packets=packets), CPU(self.work, decode=False) as cpu:
                cpu.enable_board()
                cpu.map(BASE, 1 << 16, 7)
                size = 8 // packets
                for at in range(BASE, BASE + 128, 4 * size):
                    first = (at - BASE) // 4 % 8
                    cpu.install(at, at + 4 * size, False, at & ~31, 32,
                                (Instruction * size)(*(instruction(at + 4 * i, texts[first + i]) for i in range(size))))
                self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840020, 4); self.put(cpu, 0x01848300, 1)
                cpu.reset(BASE, return_address=None)
                cpu.cache_model()
                cpu.run(4 * packets)
                total = cpu.cache_model_stats()["total"]
                self.assertEqual((total["l1p_misses"], total["l1p_branch_misses"], total["l1p_sequence_stalls"]), (4, 1, stalls))
                import cache_report
                self.assertEqual(cache_report.estimate(total) - cache_report.estimate(total, dict(cache_report.UNIT_COSTS, l1p_sequence_stall=0)), stalls)

    def test_cache_model_counts_l1d_and_l2_misses_and_changes_nothing(self):
        # SPRUFK5A: L1D two ways of 64-byte lines, read-allocate only; L2 four ways of 128-byte lines, allocating on
        # loads and stores; least recently used replaced. 32 KiB of L1D: lines 16 KiB apart share a set.
        BASE = 0xc0000000
        load = lambda offset: [f"ldw .D2T1 *+b14({offset}),a5", "nop 4"]
        store = lambda offset: [f"stw .D2T1 a5,*+b14({offset})"]
        steps = [
            (load(0), dict(loads=1, l1d_load_misses=1, l2_load_misses=1)),
            (load(4), dict(loads=1)),                                           # the same L1D line
            (load(64), dict(loads=1, l1d_load_misses=1)),                       # the next L1D line, the same L2 line
            (store(256), dict(stores=1, l1d_store_misses=1, l2_store_misses=1)),
            (load(256), dict(loads=1, l1d_load_misses=1)),                      # the store allocated in L2 only
            (store(260), dict(stores=1)),
            (load(16384) + load(32768), dict(loads=2, l1d_load_misses=2, l2_load_misses=2)),
            (load(0), dict(loads=1, l1d_load_misses=1)),                        # replaced in L1D, still in L2
        ]
        def run(model):
            program = [text for texts, _ in steps for text in texts]
            with self.machine(program) as cpu:
                cpu.map(BASE, 1 << 16, 3)
                self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
                cpu.set_register("b14", BASE)
                if not model:
                    cpu.run(10000)
                    return cpu.state(), None
                cpu.cache_model()
                stats = cpu.cache_model_stats()
                self.assertEqual((stats["l1d_bytes"], stats["l2_bytes"], stats["rows"]), (32768, 262144, []))
                cpu.run(10000)
                return cpu.state(), cpu.cache_model_stats()
        plain, _ = run(False)
        state, stats = run(True)
        self.assertEqual(state, plain)
        self.assertEqual(state["status"], "returned")
        self.assertEqual({row["interrupt"] for row in stats["rows"]}, {0})      # no interrupt was taken
        rows = {row["pc"]: row for row in stats["rows"]}
        pc = 0x1000
        for texts, expected in steps:
            found = dict.fromkeys(CPU.CACHE_COUNTS, 0)
            for text in texts:
                for name in CPU.CACHE_COUNTS: found[name] += rows.get(pc, {}).get(name, 0)
                pc += 4
            with self.subTest(texts=texts):
                self.assertEqual({name: value for name, value in found.items() if value}, expected)

    def test_cache_model_says_which_interrupt_an_access_ran_in_and_the_report_sums_it(self):
        BASE = 0xc0000000
        program = ["ldw .D2T1 *+b14(0),a5", "nop 4", "b .S1 00001000", "nop 5"]
        handler = ["ldw .D2T1 *+b14(4096),a6", "nop 4", "b .S2 irp", "nop 5"]
        with self.machine() as cpu:
            for index, text in enumerate(program):
                address = 0x1000 + index * 4
                cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
            cpu.map(0x2000, 4096, 7); cpu.map(BASE, 1 << 16, 3)
            self.install_handler(cpu, 4, handler)
            cpu.set_register("istp", 0x2000); cpu.set_register("ier", 0x12); cpu.set_register("csr", 0x101)
            cpu.set_register("b14", BASE)
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
            self.put(cpu, 0x01800104, 4)
            self.put(cpu, 0x01c20018, 1000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
            cpu.cache_model()
            state = cpu.run_until(200000, interrupt=4, count=4)
            cpu.run(40)                                           # the fourth handler has run
            stats = cpu.cache_model_stats()
            rows = {(row["pc"], row["interrupt"]): row for row in stats["rows"]}
            self.assertEqual(set(rows), {(0x1000, 0), (0x2080, 4)})
            self.assertEqual((rows[0x2080, 4]["loads"], rows[0x2080, 4]["l1d_load_misses"], rows[0x2080, 4]["l2_load_misses"]), (4, 1, 1))
            self.assertEqual((rows[0x1000, 0]["l1d_load_misses"], rows[0x1000, 0]["l2_load_misses"]), (1, 1))
            import cache_report
            table = [(0x1000, 16, "main"), (0x2080, 16, "handler")]
            self.assertEqual(set(cache_report.by_function(stats["rows"], table)), {"main", "handler"})
            self.assertEqual(set(cache_report.by_function(stats["rows"], table, interrupt=4)), {"handler"})
            inside = cache_report.totals(stats["rows"], interrupt=4)
            self.assertEqual((inside["loads"], inside["l2_load_misses"]), (4, 1))
            costs = dict(l1d_load_miss=10, l1d_store_miss=0, l2_load_miss=200, l2_store_miss=150, l2_writeback=50)
            self.assertEqual(cache_report.estimate(inside, costs), 200)   # one load that missed both: charged once
            self.assertEqual(cache_report.estimate(inside), 138)          # at the costs measured on a unit
            report = cache_report.text(stats, table, interrupt=4, costs=costs)
            self.assertIn("in CPU interrupt 4", report); self.assertIn("handler", report); self.assertNotIn("main", report)
            cpu.cache_model()                                     # again while on: empty counts, as documented
            self.assertEqual(cpu.cache_model_stats()["rows"], [])

    def test_on_chip_memory_taken_by_a_cache_is_not_ram(self):
        # SPRUFK5A: a cache takes its memory from the top down. L1D is 32 KiB at 0x00F00000 and 0x11F00000, L2
        # 256 KiB at 0x00800000 and 0x11800000. A CPU access to the part a cache has taken stops the run; the host
        # can still read it.
        def machine(texts, l1d, l2=0):
            cpu = self.machine(texts).__enter__()
            cpu.map(0x11f00000, 0x8000, 3); cpu.alias(0x00f00000, 0x11f00000, 0x8000)
            cpu.map(0x11800000, 0x40000, 3); cpu.alias(0x00800000, 0x11800000, 0x40000)
            self.put(cpu, 0x01840040, l1d); self.put(cpu, 0x01840000, l2)
            return cpu
        store, load = ["stw .D1T1 a5,*a4"], ["ldw .D1T1 *a4,a6", "nop 4"]
        for mode, ram in ((0, 0x8000), (1, 0x7000), (3, 0x4000), (4, 0), (7, 0)):
            for base in (0x11f00000, 0x00f00000):
                for offset in (0, 0x3ffc, 0x4000, 0x6ffc, 0x7000, 0x7ffc):
                    for texts in (store, load):
                        with self.subTest(mode=mode, address=hex(base + offset), texts=texts), machine(texts, mode) as cpu:
                            cpu.set_register("a4", base + offset); cpu.set_register("a5", 0x12345678)
                            if offset < ram:
                                self.assertEqual(cpu.run(20)["status"], "returned")
                            else:
                                with self.assertRaisesRegex(CoreFault, "L1D memory is configured as cache"):
                                    cpu.run(20)
                            cpu.read(0x11f00000 + offset, 4)      # the host's read is not the CPU's
        for mode, ram in ((0, 0x40000), (1, 0x38000), (4, 0)):
            for offset in (0, 0x37ffc, 0x38000, 0x3fffc):
                with self.subTest(l2=mode, offset=hex(offset)), machine(store, 0, mode) as cpu:
                    cpu.set_register("a4", 0x11800000 + offset)
                    if offset < ram:
                        self.assertEqual(cpu.run(20)["status"], "returned")
                    else:
                        with self.assertRaisesRegex(CoreFault, "L2 memory is configured as cache"):
                            cpu.run(20)
        # A size written while running takes effect at once, also for a page already reached directly.
        with machine(["stw .D1T1 a5,*a4", "stw .D1T1 a5,*a4", "nop 9", "stw .D1T1 a5,*a4"], 0) as cpu:
            cpu.set_register("a4", 0x11f00000)
            cpu.run(2)
            self.put(cpu, 0x01840040, 4)
            with self.assertRaisesRegex(CoreFault, "L1D memory is configured as cache"):
                cpu.run(30)

    def test_cache_model_lists_written_lines_that_are_dropped_or_not_yet_in_memory(self):
        BASE = 0xc0000000
        with self.machine(["ldw .D2T1 *+b14(0),a5", "nop 4", "stw .D2T1 a5,*+b14(0)", "stw .D2T1 a5,*+b14(4096)"]) as cpu:
            cpu.map(BASE, 1 << 16, 3)
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
            cpu.set_register("b14", BASE)
            cpu.cache_model()
            cpu.run(100)
            # The first store hit its line in L1D; the second missed L1D and allocated in L2.
            self.assertEqual(sorted(cpu.cache_model_dirty()), [(BASE, "L1D"), (BASE + 4096, "L2")])
            self.assertEqual(cpu.cache_model_dirty(BASE + 64, BASE + 4096), [])
            self.assertEqual(cpu.cache_model_lost(), dict(lines=0, bytes=0, addresses=[]))
            self.put(cpu, 0x01844040, BASE); self.put(cpu, 0x01844044, 16)      # L1DWBAR, L1DWWC: written back, kept
            self.assertEqual(sorted(cpu.cache_model_dirty()), [(BASE, "L2"), (BASE + 4096, "L2")])   # into L2, not memory
            self.put(cpu, 0x01844010, BASE); self.put(cpu, 0x01844014, 16)      # L2WIBAR, L2WIWC: now it is in memory
            self.assertEqual(cpu.cache_model_dirty(), [(BASE + 4096, "L2")])
            self.assertEqual(cpu.cache_model_lost()["lines"], 0)
            self.put(cpu, 0x01845008, 1)                                        # L2INV: the other line's data is gone
            self.assertEqual(cpu.cache_model_lost(), dict(lines=1, bytes=128, addresses=[BASE + 4096]))
            self.assertEqual(cpu.cache_model_dirty(), [])

    def test_cache_model_counts_l2_block_operations_and_the_estimate_charges_them(self):
        BASE = 0xc0000000
        with self.machine(["stw .D2T1 a5,*+b14(0)", "stw .D2T1 a5,*+b14(64)", "stw .D2T1 a5,*+b14(4096)"]) as cpu:
            cpu.map(BASE, 1 << 16, 3)
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
            cpu.set_register("b14", BASE)
            cpu.cache_model()
            cpu.run(100)
            self.put(cpu, 0x01844018, BASE + 8192); self.put(cpu, 0x0184401c, 256)   # L2IBAR, L2IWC: 1 KiB, none of it cached
            self.put(cpu, 0x01844010, BASE); self.put(cpu, 0x01844014, 2048)         # L2WIBAR, L2WIWC: 8 KiB
            total = cpu.cache_model_stats()["total"]
            # Two L1D lines of one 128-byte block and one line elsewhere were written: two blocks to write back.
            self.assertEqual((total["block_op_words"], total["block_op_writebacks"]), (2304, 2))
            import cache_report
            without = dict(cache_report.UNIT_COSTS, block_op_word=0, block_op_writeback=0)
            self.assertAlmostEqual(cache_report.estimate(total) - cache_report.estimate(total, without), 2304 * 0.84 + 2 * 154)
            self.assertEqual(cpu.cache_model_dirty(), [])

    def test_cache_model_follows_the_guests_cache_registers(self):
        BASE = 0xc0000000
        program = ["ldw .D2T1 *+b14(0),a5", "nop 4", "b .S1 00001000", "nop 5"]
        with self.machine() as cpu:
            for index, text in enumerate(program):
                address = 0x1000 + index * 4
                cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
            cpu.map(BASE, 1 << 16, 3)
            self.put(cpu, 0x01840000, 4); self.put(cpu, 0x01840040, 4); self.put(cpu, 0x01848300, 1)
            cpu.set_register("b14", BASE)
            cpu.cache_model()
            def lap():
                before = cpu.cache_model_stats()["total"]
                cpu.run(11)
                after = cpu.cache_model_stats()["total"]
                return {name: after[name] - before[name] for name in CPU.CACHE_COUNTS if after[name] != before[name]}
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1, l2_load_misses=1))
            self.assertEqual(lap(), dict(loads=1))
            self.put(cpu, 0x01844048, BASE); self.put(cpu, 0x0184404c, 1)       # L1DIBAR, L1DIWC: one word
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1))
            self.put(cpu, 0x01844010, BASE); self.put(cpu, 0x01844014, 1)       # L2WIBAR, L2WIWC: L1D as well
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1, l2_load_misses=1))
            self.put(cpu, 0x01844040, BASE); self.put(cpu, 0x01844044, 1)       # L1DWBAR, L1DWWC: stays valid
            self.assertEqual(lap(), dict(loads=1))
            self.put(cpu, 0x01845008, 1)                                        # L2INV
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1, l2_load_misses=1))
            self.put(cpu, 0x01840040, 1)                                        # L1DCFG: 4 KiB, and emptied
            self.assertEqual(cpu.cache_model_stats()["l1d_bytes"], 4096)
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1))
            self.put(cpu, 0x01840000, 0)                                        # L2 all RAM: every L1D miss goes outside
            self.put(cpu, 0x01845048, 1)                                        # L1DINV
            self.assertEqual(lap(), dict(loads=1, l1d_load_misses=1, l2_load_misses=1))
            self.put(cpu, 0x01848300, 0)                                        # MAR192: not cacheable
            self.assertEqual(lap(), dict(loads=1, uncached=1))
            cpu.cache_model(False)
            total = cpu.cache_model_stats()["total"]
            cpu.run(110)
            self.assertEqual(cpu.cache_model_stats()["total"], total)

    def test_idle_with_megpd_powers_the_megamodule_down_and_the_cycle_counter_stops(self):
        # SPRUFK5A 9.2.5, 9.3: PDCCMD at 0x01810000, MEGPD bit 16, bits 15-0 read 1; with MEGPD set an IDLE powers
        # the megamodule down until an enabled interrupt. SPRUFE8B 2.9.14.3: the time stamp counter does not count
        # while the CPU is fully powered down. That it goes on from where it was is this model's reading.
        program = ["mvc .S2 b0,tscl", "idle", "b .S1 00001004", "nop 5"]
        handler = ["mvc .S2 tscl,b5", "add .L1 1,a8,a8", "b .S2 irp", "nop 5"]
        results = {}
        for megpd in (False, True):
            with self.machine() as cpu:
                for index, text in enumerate(program):
                    address = 0x1000 + index * 4
                    cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
                cpu.map(0x2000, 4096, 7)
                self.install_handler(cpu, 4, handler)
                cpu.set_register("istp", 0x2000); cpu.set_register("ier", 0x12); cpu.set_register("csr", 0x101)
                self.put(cpu, 0x01800104, 4)              # TIMER64P0's low half -> CPU interrupt 4
                self.put(cpu, 0x01c20018, 1000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
                self.assertEqual(self.get(cpu, 0x01810000), 0x0000ffff)
                self.put(cpu, 0x01810000, 0xffffffff if megpd else 0)
                self.assertEqual(self.get(cpu, 0x01810000), 0x0001ffff if megpd else 0x0000ffff)
                start = cpu.state()["cycles"]
                state = cpu.run_until(200000, interrupt=4, count=10)
                self.assertEqual(state["status"], "stopped")
                cpu.run(20)                               # the tenth handler has read TSCL
                state = cpu.state()
                results[megpd] = (state["cycles"] - start, state["registers"]["b5"], state["registers"]["a8"], cpu.megamodule_sleep())
        awake, asleep = results[False], results[True]
        # Waking takes 667 cycles (unit session 17: the tick's handler ran 43 timer counts later out of a sleep), so
        # each interrupt is taken that much later; the timer itself is not delayed, so they do not add up.
        self.assertEqual((asleep[0] - awake[0], awake[2]), (667, asleep[2]))
        self.assertEqual(awake[3], dict(asleep=False, sleeps=0, cycles=0))
        self.assertEqual(asleep[3]["sleeps"], 10)
        self.assertEqual(asleep[1], awake[1] + 667 - asleep[3]["cycles"])  # TSCL fell behind by the time slept
        self.assertGreater(asleep[3]["cycles"], 0.95 * awake[1])

    def test_call_timer_times_a_function_without_the_interrupts_taken_inside_it(self):
        # A loop calls a function at 0x1100 that counts A1 down from 3000; TIMER64P0's interrupt (about every 15,500
        # cycles) runs a handler that counts A2 down from 300, so most calls are interrupted once. The cycles at a
        # deeper interrupt nesting than the call's own are left out, so every call measures the same.
        from call_timer import CallTimer
        program = {0x1000: "mvk .S2 4112,b3", 0x1004: "b .S1 00001100", 0x1008: "nop 5", 0x100c: "nop",
                   0x1010: "b .S1 00001000", 0x1014: "nop 5",
                   0x1100: "mvk .S1 3000,a1", 0x1104: "sub .L1 a1,1,a1", 0x1108: "[a1] b .S1 00001104", 0x110c: "nop 5",
                   0x1110: "b .S2 b3", 0x1114: "nop 5",
                   0x2080: "b .S1 00002400", 0x2084: "nop 5",
                   0x2400: "mvk .S1 300,a2", 0x2404: "sub .L1 a2,1,a2", 0x2408: "[a2] b .S1 00002404", 0x240c: "nop 5",
                   0x2410: "b .S2 irp", 0x2414: "nop 5"}
        results = {}
        for interrupts in (False, True):
            with self.machine() as cpu:
                cpu.map(0x2000, 4096, 7)
                for address, text in program.items():
                    cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
                cpu.set_register("istp", 0x2000); cpu.set_register("ier", 0x13 if interrupts else 0); cpu.set_register("csr", 0x101)
                self.put(cpu, 0x01800104, 4)              # TIMER64P0's low half -> CPU interrupt 4
                self.put(cpu, 0x01c20018, 1000); self.put(cpu, 0x01c20024, 5); self.put(cpu, 0x01c20020, 0x80)
                timer = CallTimer(cpu, {0x1100: "count"}, root=0x1100)
                timer.run(blocks=20, budget=10_000_000)
                results[interrupts] = (timer.summary(), cpu.interrupt_depth(), cpu.cycles())
        quiet, busy = results[False][0], results[True][0]
        self.assertEqual(quiet["blocks"], 20); self.assertEqual(busy["blocks"], 20)
        each = quiet["functions"]["count"]["inclusive"]
        self.assertEqual(each["min"], each["max"])
        self.assertEqual(busy["functions"]["count"]["inclusive"], each)
        self.assertEqual(quiet["preempted"]["max"], 0)
        self.assertGreater(busy["preempted"]["mean"], 1000)   # the handler's count-down, entry and return
        self.assertEqual(busy["depths"], [0])
        depth, cycles = results[True][1], results[True][2]
        self.assertEqual(sum(depth["cycles"]), cycles)
        self.assertGreater(depth["cycles"][1], 0)

    def uart_dma_receive(self, cpu, base, half):
        """EDMA3_0 channel 12 (UART1 receive, SPRS590G Table 6-12) reading RBR a byte an event into two halves of a
        ring at 0x5000. The channel's own set fills the first half and links to a pair of sets that link to each
        other, one for each half, so the ring goes round for ever."""
        self.enable_module(cpu, 0x01c10000, 0)
        cpu.map(0x4000, 8192, 3)
        for at, destination, link in ((0x4180, 0x5000, 0x4800), (0x4800, 0x5000 + half, 0x4820), (0x4820, 0x5000, 0x4800)):
            # OPT 0: A-synchronised, incrementing; SRCBIDX 0 keeps the source at RBR, DSTBIDX 1; BCNTRLD = half.
            words = [0, base, half << 16 | 1, destination, 0x00010000, half << 16 | link, 0, 1]
            for word, value in enumerate(words):
                self.put(cpu, 0x01c00000 + at + word * 4, value)
        self.put(cpu, 0x01c01030, 1 << 12)                # EESR: channel 12

    def test_uart_receive_by_edma_takes_the_panel_stream_with_no_interrupt(self):
        # SPRUH79C 30.2.9: in the FIFO mode with DMAMODE1 set, a receive event each time the receiver FIFO reaches
        # its trigger level or times out. Trigger level 1, one byte an event.
        HALF, MESSAGE = 100, 88698                        # a ring of 200 bytes: not a whole number of 48-byte rounds
        with self.machine() as cpu:
            base = self.configure_uart(cpu, loopback=False)
            self.put(cpu, 0x01800104, 46)                 # UART1 -> CPU interrupt 4, to see that none is raised
            self.put(cpu, base + 4, 0)                    # no UART interrupt
            self.put(cpu, base + 8, 0x0f)                 # FIFO on and cleared, DMAMODE1, trigger level 1
            self.uart_dma_receive(cpu, base, HALF)
            for channel in range(16): cpu.panel_level(channel, 0x1000 + 0x111 * channel)
            cpu.panel_stream()
            cpu.run(100 * MESSAGE + 16000 + 1)            # 100 messages, 300 bytes: the ring wraps
            order = (0, 4, 3, 7, 11, 13, 10, 14, 15, 2, 1, 5, 9, 6, 8, 12)
            sent = bytearray()
            for message in range(100):
                channel = order[message % 16]; level = 0x1000 + 0x111 * channel
                sent += bytes([0xb0 | channel, level & 0x7f, level >> 7])
            ring = bytearray(2 * HALF)
            for index, byte in enumerate(sent): ring[index % (2 * HALF)] = byte
            self.assertEqual(cpu.read(0x5000, 2 * HALF), bytes(ring))
            self.assertEqual(self.get(cpu, base + 0x14) & 3, 0)       # nothing left in the FIFO, no overrun
            self.assertEqual(self.get(cpu, 0x01800004) & (1 << 14), 0)   # EVTFLAG1: no UART1 interrupt event
            self.assertEqual(self.get(cpu, 0x01c00300), 0)            # EMR: no event was missed
            # With DMAMODE1 clear the UART raises no EDMA event (the manual says always to set it).
            self.put(cpu, base + 8, 0x07)
            before = cpu.read(0x5000, 2 * HALF)
            cpu.run(3 * MESSAGE)
            self.assertEqual(cpu.read(0x5000, 2 * HALF), before)
            self.assertEqual(self.get(cpu, base + 0x14) & 1, 1)

    def test_uart_dma_events_at_the_trigger_level_the_time_out_and_an_empty_transmitter(self):
        with self.machine() as cpu:
            base = self.configure_uart(cpu, loopback=False)
            self.put(cpu, base + 4, 0)
            self.put(cpu, base + 8, 0x8f)                 # DMAMODE1, trigger level 8
            self.enable_module(cpu, 0x01c10000, 0)
            event = lambda channel: bool(self.get(cpu, 0x01c01000) >> channel & 1)   # ER
            clear = lambda channel: self.put(cpu, 0x01c01008, 1 << channel)          # ECR
            cpu.uart_receive(1, bytes(7)); cpu.run(1)
            self.assertFalse(event(12))
            cpu.uart_receive(1, b"x"); cpu.run(1)
            self.assertTrue(event(12))                    # the eighth character: the trigger level is reached
            clear(12)
            cpu.uart_receive(1, b"y"); cpu.run(1)
            self.assertFalse(event(12))                   # above it: no new event
            self.put(cpu, base + 8, 0x8b)                 # clear the receiver FIFO
            cpu.uart_receive(1, b"abc"); cpu.run(35199)
            self.assertFalse(event(12))
            cpu.run(2)
            self.assertTrue(event(12))                    # the time-out, four character times after the last
            clear(12)
            # Transmit: an event when the last byte leaves the transmitter FIFO for the shift register, and when
            # UTRST takes the transmitter out of reset.
            self.put(cpu, base + 0x10, 0x10)              # loopback, so the pins are not needed
            self.assertFalse(event(13))
            self.put(cpu, base, 0x55); cpu.run(1)
            self.assertTrue(event(13))
            clear(13)
            self.put(cpu, base + 0x30, 0x2001); self.put(cpu, base + 0x30, 0x6001); cpu.run(1)
            self.assertTrue(event(13))

    def test_panel_stream_sends_every_channel_in_the_units_order_at_the_measured_rate(self):
        # M1 bench D1, D2: 4192-4196 messages a second whether or not a pad is touched, 262 a second on one
        # channel. M2 P1: the channels come in the order 0 4 3 7 B D A E F 2 1 5 9 6 8 C. Even spacing and the
        # levels are this model's own.
        MESSAGE = 88698  # 372 MHz / 4194
        results = []
        for slice_cycles in (997, 100000):
            with self.machine() as cpu:
                base = self.configure_uart(cpu, loopback=False)   # divisor 25: 8000 cycles a character
                def run(cycles):
                    while cycles:
                        part = min(cycles, slice_cycles); cpu.run(part); cycles -= part
                def message():
                    return [self.get(cpu, base) for _ in range(3)]
                start = cpu.state()["cycles"]
                cpu.panel_stream()
                with self.assertRaisesRegex(ValueError, "panel stream"):
                    cpu.uart_receive(1, b"a")
                cpu.uart_receive(0, b"a")
                run(MESSAGE - 1)
                self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)
                run(1)
                self.assertEqual(self.get(cpu, base + 0x14) & 1, 1)
                self.assertEqual(self.get(cpu, base), 0xb0)
                self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)   # the level follows a character time later
                run(7999)
                self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)
                run(8001)
                self.assertEqual([self.get(cpu, base), self.get(cpu, base)], [0, 0])
                cpu.panel_level(4, 0x1234)
                cpu.panel_level(3, 16383)
                run(MESSAGE)
                self.assertEqual(message(), [0xb4, 0x34, 0x24])
                # A level set while its message is under way is sent whole in the next round.
                run(MESSAGE - 16000 + 1)
                self.assertEqual(self.get(cpu, base), 0xb3)
                cpu.panel_level(3, 0)
                run(MESSAGE - 1)
                self.assertEqual(message() + [self.get(cpu, base + 0x14) & 1], [0x7f, 0x7f, 0xb7, 0])
                run(16000 + 4 * MESSAGE)
                self.put(cpu, base + 8, 7)                        # drop what has arrived
                run(MESSAGE)
                self.assertEqual(message(), [0xbf, 12000 & 0x7f, 12000 >> 7])   # the battery channel's starting level
                order = []
                for _ in range(7):
                    run(MESSAGE); order.append(message()[0])
                self.assertEqual(order, [0xb2, 0xb1, 0xb5, 0xb9, 0xb6, 0xb8, 0xbc])
                run(MESSAGE)
                self.assertEqual(message(), [0xb0, 0, 0])
                run(2 * MESSAGE)
                self.assertEqual(message() + message(), [0xb4, 0x34, 0x24, 0xb3, 0, 0])
                state = cpu.panel_stream_state()
                self.assertEqual((state["enabled"], state["messages"], state["levels"][4], state["levels"][15]), (True, 19, 0x1234, 12000))
                self.assertEqual(cpu.state()["cycles"] - start, 19 * MESSAGE + 16000)
                cpu.panel_stream(False)
                run(3 * MESSAGE)
                self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)
                cpu.uart_receive(1, b"a")
                self.assertEqual(self.get(cpu, base), ord("a"))
                with self.assertRaisesRegex(ValueError, "0..15"):
                    cpu.panel_level(16, 0)
                with self.assertRaisesRegex(ValueError, "16383"):
                    cpu.panel_level(0, 16384)
                results.append((cpu.state()["cycles"], cpu.panel_stream_state()))
        self.assertEqual(results[0], results[1])

    def configure_midi(self, cpu, interrupts=0):
        # The stock MIDI set-up (docs/04-hardware-access.md, "MIDI DIN on UART0"): 31,250 baud 8N1.
        self.enable_module(cpu, 0x01c10000, 9)
        base = 0x01c42000
        self.put(cpu, 0x01c1412c, 0x00220000)  # PINMUX3: UART0 RXD, TXD
        self.put(cpu, base + 0x34, 0)
        self.put(cpu, base + 0x20, 0x74)
        self.put(cpu, base + 0x24, 1)
        self.put(cpu, base + 0xc, 3)
        self.put(cpu, base + 8, 7)
        self.put(cpu, base + 8, 1)
        self.put(cpu, base + 4, interrupts)
        self.put(cpu, base + 0x30, 0x6001)
        return base

    def test_midi_in_delivers_one_byte_a_character_time_where_uart_receive_overruns(self):
        CHARACTER = 119040  # 10 bits at 31,250 baud, in 372 MHz cycles
        results = []
        for slice_cycles in (997, 1000000):
            with self.machine() as cpu:
                def run(cycles):
                    while cycles:
                        part = min(cycles, slice_cycles); cpu.run(part); cycles -= part
                self.assertEqual(cpu.midi_state()["character_cycles"], CHARACTER)  # nothing programmed yet
                cpu.midi_in(b"\x90\x3c\x7f")   # the receiver is still in reset: lost, a character time apart
                run(3 * CHARACTER)
                state = cpu.midi_state()
                self.assertEqual((state["queued"], state["delivered"], state["ignored"], state["next_cycle"]), (0, 0, 3, None))
                base = self.configure_midi(cpu, interrupts=5)
                self.put(cpu, 0x01800104, 38)  # UART0 -> CPU interrupt 4
                self.assertEqual(cpu.midi_state()["character_cycles"], CHARACTER)
                dump = bytes([0xf0, *(value & 0x7f for value in range(38)), 0xf7])
                start = cpu.state()["cycles"]
                cpu.midi_in(dump[:10])
                cpu.midi_in(dump[10:])            # joins the queue: no gap, no restart
                cpu.midi_in(b"")
                self.assertEqual(cpu.midi_state()["next_cycle"], start + CHARACTER)
                run(CHARACTER - 1)
                self.assertEqual((self.get(cpu, base + 0x14) & 1, cpu.state()["registers"]["ifr"]), (0, 0))
                run(1)
                self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
                state = cpu.midi_state()
                self.assertEqual((state["queued"], state["delivered"], state["fifo"]), (39, 1, 1))
                run(15 * CHARACTER)               # sixteen unread bytes fill the FIFO and no more
                state = cpu.midi_state()
                self.assertEqual((state["fifo"], state["overruns"], state["line_errors"]), (16, 0, 0))
                received = [self.get(cpu, base) for _ in range(16)]
                for _ in range(24):
                    run(CHARACTER)
                    self.assertEqual(self.get(cpu, base + 0x14) & 3, 1)
                    received.append(self.get(cpu, base))
                self.assertEqual(bytes(received), dump)
                state = cpu.midi_state()
                self.assertEqual((state["queued"], state["delivered"], state["ignored"], state["overruns"], state["fifo"]),
                                 (0, 40, 3, 0, 0))
                self.assertEqual(cpu.state()["cycles"], start + 40 * CHARACTER)
                # A queue left unread overruns like the real line: one byte lost per character time.
                cpu.midi_in(bytes(range(18)))
                run(18 * CHARACTER)
                state = cpu.midi_state()
                self.assertEqual((state["fifo"], state["overruns"], state["line_errors"]), (16, 2, 2))
                self.assertEqual(self.get(cpu, base + 0x14) & 3, 3)
                self.assertEqual(cpu.midi_state()["line_errors"], 0)   # LSR read cleared OE; the count stays
                self.assertEqual(cpu.midi_state()["overruns"], 2)
                self.put(cpu, base + 8, 3)
                # The instant path is unchanged: seventeen bytes at once overrun a sixteen-byte FIFO.
                cpu.uart_receive(0, bytes(range(17)))
                state = cpu.midi_state()
                self.assertEqual((state["fifo"], state["overruns"], state["delivered"]), (16, 3, 58))
                # The character time follows the programmed divisor and format.
                self.put(cpu, base + 8, 3)
                self.put(cpu, base + 0x20, 0xba)
                self.put(cpu, base + 0x24, 0)     # divisor 186: 62,500 baud
                self.put(cpu, base + 0xc, 7)      # two stop bits: 11-bit characters
                self.assertEqual(cpu.midi_state()["character_cycles"], 11 * 16 * 186 * 2)
                cpu.midi_in(b"ab")
                run(11 * 16 * 186 * 2 * 2 - 1)
                self.assertEqual(cpu.midi_state()["fifo"], 1)
                run(1)
                self.assertEqual([self.get(cpu, base), self.get(cpu, base)], [ord("a"), ord("b")])
                with self.assertRaisesRegex(ValueError, "MIDI input must be bytes"):
                    cpu.midi_in(0x90)
                results.append((cpu.state()["cycles"], cpu.midi_state()))
        self.assertEqual(results[0], results[1])

    def test_uart_sent_cycles_and_midi_loopback(self):
        CHARACTER = 119040
        with self.machine() as cpu:
            base = self.configure_midi(cpu)
            start = cpu.state()["cycles"]
            for byte in (0xf8, 0xf2, 0x10):
                self.put(cpu, base, byte)
            cpu.run(2 * CHARACTER)
            self.assertEqual(cpu.uart_sent(0), (b"\xf8\xf2", 2))
            self.assertEqual(cpu.uart_sent(0, cycles=True), (b"\xf8\xf2", 2, [start + CHARACTER, start + 2 * CHARACTER]))
            cpu.run(CHARACTER + 5000)
            self.assertEqual(cpu.uart_sent(0, 2, cycles=True), (b"\x10", 3, [start + 3 * CHARACTER]))
            self.assertEqual(cpu.uart_sent(0, 3, cycles=True), (b"", 3, []))
            self.assertEqual(cpu.midi_state()["fifo"], 0)   # no cable: nothing comes back
            # A byte written later is stamped from its own start, not from the previous byte's end.
            later = cpu.state()["cycles"]
            self.put(cpu, base, 0xfa)
            cpu.run(CHARACTER)
            self.assertEqual(cpu.uart_sent(0, 3, cycles=True), (b"\xfa", 4, [later + CHARACTER]))
            cpu.midi_loopback()
            self.assertTrue(cpu.midi_state()["loopback"])
            with self.assertRaisesRegex(ValueError, "cabled to MIDI OUT"):
                cpu.midi_in(b"\x90")
            begin = cpu.state()["cycles"]
            for byte in (0x90, 0x40, 0x7f):
                self.put(cpu, base, byte)
            cpu.run(CHARACTER - 1)
            self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)
            cpu.run(1)
            self.assertEqual((self.get(cpu, base + 0x14) & 1, self.get(cpu, base)), (1, 0x90))
            cpu.run(CHARACTER - 1)
            self.assertEqual(self.get(cpu, base + 0x14) & 1, 0)   # the next arrives a character time later
            cpu.run(CHARACTER + 1)
            self.assertEqual([self.get(cpu, base), self.get(cpu, base)], [0x40, 0x7f])
            state = cpu.midi_state()
            self.assertEqual((state["looped"], state["delivered"], state["overruns"]), (3, 0, 0))
            self.assertEqual(cpu.uart_sent(0, 4, cycles=True)[2], [begin + n * CHARACTER for n in (1, 2, 3)])
            cpu.midi_loopback(False)
            self.put(cpu, base, 0xfe)
            cpu.run(CHARACTER)
            self.assertEqual((cpu.uart_sent(0, 7)[0], cpu.midi_state()["fifo"]), (b"\xfe", 0))
            cpu.midi_in(b"\x80")
            with self.assertRaisesRegex(ValueError, "queued bytes"):
                cpu.midi_loopback()
            # Without its pins UART0 sends nothing, so nothing loops back either.
            cpu.run(CHARACTER)
            cpu.midi_loopback()
            self.put(cpu, 0x01c1412c, 0)
            self.put(cpu, base, 0x55)
            cpu.run(2 * CHARACTER)
            self.assertEqual((cpu.uart_sent(0)[1], cpu.midi_state()["looped"]), (8, 3))
        with self.machine() as cpu:   # the ring keeps the latest 4096 bytes and their cycles together
            base = self.configure_midi(cpu)
            for index in range(4100):
                self.put(cpu, base, index & 0xff)
                cpu.run(CHARACTER)
            data, total, cycles = cpu.uart_sent(0, cycles=True)
            self.assertEqual((total, len(data), len(cycles), data[0], data[-1]), (4100, 4096, 4096, 4, 4099 & 0xff))
            self.assertEqual({b - a for a, b in zip(cycles, cycles[1:])}, {CHARACTER})

    def test_scheduled_gpio_edges_raise_the_bank_interrupt_at_their_cycle(self):
        results = []
        for slice_cycles in (997, 50000000):
            with self.machine() as cpu:
                def run(cycles):
                    while cycles:
                        part = min(cycles, slice_cycles); cpu.run(part); cycles -= part
                self.enable_module(cpu, 0x01e27000, 3)
                self.put(cpu, 0x01800104, 72)        # GPIO bank 7 -> CPU interrupt 4
                self.put(cpu, 0x01e26008, 1 << 7)
                self.put(cpu, 0x01e2609c, 1 << 24)   # GP7[8] rising-edge interrupt
                now = cpu.state()["cycles"]
                with self.assertRaisesRegex(ValueError, "in the past"):
                    cpu.gpio_schedule(7, 8, True, now - 1)
                cpu.gpio_schedule(7, 8, False, now + 3000)   # given out of order
                cpu.gpio_schedule(7, 8, True, now + 1000)
                self.assertEqual(cpu.gpio_scheduled(), 2)
                run(999)
                self.assertEqual((cpu.state()["registers"]["ifr"], self.get(cpu, 0x01e260ac)), (0, 0))
                run(1)
                self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
                self.assertEqual((self.get(cpu, 0x01e260ac), self.get(cpu, 0x01e26098) >> 24 & 1), (1 << 24, 1))
                self.put(cpu, 0x01e260ac, 1 << 24)
                cpu.set_register("ifr", 0)
                run(2000)
                self.assertEqual((self.get(cpu, 0x01e26098) >> 24 & 1, cpu.state()["registers"]["ifr"]), (0, 0))  # falling: no interrupt
                self.assertEqual(cpu.gpio_scheduled(), 0)
                # Two levels in one cycle apply in the order given: a pulse of no width still latches its edge.
                now = cpu.state()["cycles"]
                cpu.gpio_schedule(7, 8, True, now + 10)
                cpu.gpio_schedule(7, 8, False, now + 10)
                run(10)
                self.assertEqual((self.get(cpu, 0x01e260ac), self.get(cpu, 0x01e26098) >> 24 & 1), (1 << 24, 0))
                self.put(cpu, 0x01e260ac, 1 << 24)
                cpu.set_register("ifr", 0)
                # A pulse train: 2 pulses per quarter note at 120 BPM is one every 250 ms, 15 ms wide.
                start = cpu.state()["cycles"] + 372000
                self.assertEqual(cpu.sync_in(120, 3, start), start + 3 * 93000000)
                self.assertEqual(cpu.gpio_scheduled(), 6)
                edges = []
                for at in (start, start + 5580000, start + 93000000, start + 98580000):
                    run(at - cpu.state()["cycles"] - 1)
                    before = self.get(cpu, 0x01e26098) >> 24 & 1
                    run(1)
                    edges.append((before, self.get(cpu, 0x01e26098) >> 24 & 1, self.get(cpu, 0x01e260ac) >> 24))
                    self.put(cpu, 0x01e260ac, 1 << 24)
                self.assertEqual(edges, [(0, 1, 1), (1, 0, 0), (0, 1, 1), (1, 0, 0)])
                # The clock stops: the third pulse never comes, and one cut short returns to idle.
                run(start + 2 * 93000000 + 1000 - cpu.state()["cycles"])
                self.assertEqual(self.get(cpu, 0x01e26098) >> 24 & 1, 1)
                cpu.sync_in_stop()
                self.assertEqual((cpu.gpio_scheduled(), self.get(cpu, 0x01e26098) >> 24 & 1), (0, 0))
                self.put(cpu, 0x01e260ac, 1 << 24)
                cpu.set_register("ifr", 0)
                run(93000000)
                self.assertEqual((cpu.state()["registers"]["ifr"], self.get(cpu, 0x01e260ac)), (0, 0))
                # A tempo that does not divide the clock keeps exact long-run timing; other pins are untouched
                # by clearing this one.
                now = cpu.state()["cycles"]
                cpu.gpio_schedule(0, 1, True, now + 5)
                self.assertEqual(cpu.sync_in(133.3, 7, now) - now, round(7 * 372000000 * 60 / (133.3 * 2)))
                cpu.gpio_schedule_clear(7, 8)
                self.assertEqual(cpu.gpio_scheduled(), 1)
                for arguments in ((0, 4, now), (120, 1, now, 0), (6000, 1, now)):
                    with self.assertRaisesRegex(ValueError, "expected"):
                        cpu.sync_in(*arguments)
                with self.assertRaisesRegex(ValueError, "shorter than"):
                    cpu.sync_in(1000, 1, now, 96, 15)
                results.append(cpu.state()["cycles"])
        self.assertEqual(results[0], results[1])

    def test_gpio_trace_records_watched_output_changes_with_their_cycle(self):
        with self.machine() as cpu:
            self.enable_module(cpu, 0x01e27000, 3)
            DIR, SET, CLR, OUT = 0x01e26088, 0x01e26090, 0x01e26094, 0x01e2608c
            pin9, pin10 = 1 << 25, 1 << 26
            self.assertEqual(cpu.gpio_trace(), ([], 0))
            self.put(cpu, SET, pin9)                         # an input's latch drives nothing
            self.put(cpu, DIR, 0xffffffff & ~pin9)           # an output, but PINMUX17 has not put GP7[9] on its pin
            self.assertEqual(cpu.gpio_trace(), ([], 0))
            cpu.run(100)
            first = cpu.state()["cycles"]
            self.put(cpu, 0x01c14164, 0x88)                  # PINMUX17 nibbles 0, 1 = 8: the pin now drives its latch
            self.assertEqual(cpu.gpio_trace(), ([dict(bank=7, pin=9, high=True, cycles=first)], 1))
            self.put(cpu, SET, pin9)                         # no change of level, no row
            cpu.run(5580000)
            self.put(cpu, CLR, pin9 | pin10)
            cpu.run(1000)
            self.put(cpu, OUT, pin9)                         # a whole-word write counts like SET
            self.put(cpu, DIR, 0xffffffff & ~(pin9 | pin10)) # GP7[10] is not watched
            self.put(cpu, SET, pin10)
            rows, total = cpu.gpio_trace()
            self.assertEqual((total, [(row["high"], row["cycles"] - first) for row in rows]),
                             (3, [(True, 0), (False, 5580000), (True, 5581000)]))
            self.assertEqual(cpu.gpio_trace(2), (rows[2:], 3))
            # Watching a pin that already drives starts with its level; unwatching stops its rows.
            cpu.run(10)
            cpu.gpio_watch(7, 10)
            cpu.gpio_watch(7, 10)
            cpu.gpio_watch(7, 9, False)
            self.put(cpu, CLR, pin9 | pin10)
            rows, total = cpu.gpio_trace(3)
            self.assertEqual([(row["pin"], row["high"], row["cycles"] - first) for row in rows],
                             [(10, True, 5581010), (10, False, 5581010)])
            # Made an input again and back: the level it drives on return is a row even if it is the old one.
            self.put(cpu, DIR, 0xffffffff)
            self.put(cpu, DIR, 0xffffffff & ~pin10)
            self.assertEqual([row["high"] for row in cpu.gpio_trace(5)[0]], [False])
            # The latest 4096 rows are kept.
            for index in range(4100):
                self.put(cpu, SET if index % 2 == 0 else CLR, pin10)
            rows, total = cpu.gpio_trace()
            self.assertEqual((total, len(rows), rows[-1]["high"], rows[0]["high"]), (4106, 4096, False, True))
            with self.assertRaisesRegex(ValueError, "expected GPIO"):
                cpu.gpio_watch(9, 0)

    def test_syscfg_protected_writes_require_both_unlock_keys(self):
        with self.machine() as cpu:
            self.put(cpu, 0x01c14038, 0)
            self.put(cpu, 0x01c1403c, 0)
            self.put(cpu, 0x01c14170, 123)
            self.assertEqual(self.get(cpu, 0x01c14170), 0xffffffff)      # SUSPSRC's reset value, unchanged while locked
            self.put(cpu, 0x01c14038, 0x83e70b13)
            self.put(cpu, 0x01c14170, 123)
            self.assertEqual(self.get(cpu, 0x01c14170), 0xffffffff)
            self.put(cpu, 0x01c1403c, 0x95a4f1e0)
            self.put(cpu, 0x01c14170, 123)
            self.assertEqual(self.get(cpu, 0x01c14170), 123)

    def test_timer_count_period_event_and_disabled_counter(self):
        with self.machine() as cpu:
            self.put(cpu, 0x01c20018, 3)
            self.put(cpu, 0x01c20024, 5)
            self.put(cpu, 0x01c20020, 0x80)
            cpu.run(46)
            self.assertEqual(self.get(cpu, 0x01c20010), 2)
            self.assertEqual(cpu.state()["registers"]["ifr"], 0)
            cpu.run(1)
            self.assertEqual(self.get(cpu, 0x01c20010), 3)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            cpu.set_register("ifr", 0)
            cpu.run(61)
            self.assertEqual(cpu.state()["registers"]["ifr"], 0)
            cpu.run(1)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            self.put(cpu, 0x01c20020, 0)
            counter = self.get(cpu, 0x01c20010)
            cpu.run(500)
            self.assertEqual(self.get(cpu, 0x01c20010), counter)

    def test_timer_64_bit_mode_counts_through_both_halves_and_matches_the_64_bit_period(self):
        with self.machine() as cpu:
            # As the stock firmware runs TIMER64P1 while USB audio streams: TGCR 0x13, both periods all ones.
            for offset, value in ((0x18, 0xffffffff), (0x1c, 0xffffffff), (0x24, 0x13), (0x10, 0xfffffffe), (0x20, 0x80)):
                self.put(cpu, 0x01c21000 + offset, value)
            cpu.run(31 * 3)                                               # 6 ticks of 24 MHz
            self.assertEqual((self.get(cpu, 0x01c21010), self.get(cpu, 0x01c21014)), (4, 1))
            cpu.run(31 * 12000000)
            self.assertEqual((self.get(cpu, 0x01c21010), self.get(cpu, 0x01c21014)), (24000004, 1))
            self.assertEqual(cpu.state()["registers"]["ifr"], 0)
            self.put(cpu, 0x01c21020, 0)                                  # disabled: the count stays
            cpu.run(500)
            self.assertEqual(self.get(cpu, 0x01c21010), 24000004)
            self.put(cpu, 0x01c21024, 0)                                  # both halves in reset
            self.assertEqual((self.get(cpu, 0x01c21010), self.get(cpu, 0x01c21014)), (0, 0))
        with self.machine() as cpu:
            # A period across both halves on timer 0: the event at the match, then from zero again.
            for offset, value in ((0x18, 3), (0x1c, 1), (0x24, 0x03), (0x10, 0xfffffffe), (0x20, 0x80)):
                self.put(cpu, 0x01c20000 + offset, value)
            cpu.run(77)                                                   # 4 of the 5 ticks to 0x1_00000003
            self.assertEqual(((self.get(cpu, 0x01c20010), self.get(cpu, 0x01c20014)), cpu.state()["registers"]["ifr"]), ((2, 1), 0))
            cpu.run(1)
            self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 4)
            cpu.run(31)
            self.assertEqual((self.get(cpu, 0x01c20010), self.get(cpu, 0x01c20014)), (1, 0))
            with self.assertRaisesRegex(ValueError, "not implemented"):
                self.put(cpu, 0x01c20024, 0x0b)                           # watchdog mode is Timer64P1's alone

    WDT = 0x01c21000

    def arm_watchdog(self, cpu, period, enable=0x80):
        """As Enaga (and Linux's davinci_wdt) arms it; returns the cycle it became active at."""
        for offset, value in ((0x20, 0), (0x24, 0), (0x24, 0x0b), (0x10, 0), (0x14, 0), (0x18, period & 0xffffffff),
                              (0x1c, period >> 32), (0x20, enable), (0x28, 0xa5c64000), (0x28, 0xda7e4000)):
            self.put(cpu, self.WDT + offset, value)
        return cpu.state()["cycles"]

    def kick(self, cpu):
        self.put(cpu, self.WDT + 0x28, 0xa5c64000)
        self.put(cpu, self.WDT + 0x28, 0xda7e4000)

    def test_watchdog_states_count_and_reset_at_the_period(self):
        observed = []
        for eager, sliced in ((False, False), (True, False), (False, True)):
            with self.subTest(eager=eager, sliced=sliced), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                self.assertEqual(cpu.watchdog_state()["state"], "off")
                # The clock measurement Enaga makes first, in the 64-bit general-purpose mode.
                for offset, value in ((0x20, 0), (0x24, 0), (0x24, 3), (0x18, 0xffffffff), (0x1c, 0xffffffff), (0x20, 0x80)):
                    self.put(cpu, self.WDT + offset, value)
                cpu.run(31 * 50)
                self.assertEqual(self.get(cpu, self.WDT + 0x10), 100)
                self.put(cpu, self.WDT + 0x20, 0)
                for offset, value in ((0x24, 0), (0x24, 0x0b), (0x10, 0), (0x14, 0), (0x18, 6), (0x1c, 0), (0x20, 0x80)):
                    self.put(cpu, self.WDT + offset, value)
                self.assertEqual(cpu.watchdog_state()["state"], "initial")
                cpu.run(310)
                self.assertEqual(self.get(cpu, self.WDT + 0x10), 0)       # it does not count before it is active
                self.put(cpu, self.WDT + 0x28, 0xa5c64000)
                self.assertEqual(cpu.watchdog_state()["state"], "pre-active")
                cpu.run(310)
                self.assertEqual(self.get(cpu, self.WDT + 0x10), 0)
                self.put(cpu, self.WDT + 0x28, 0xda7e4000)
                start = cpu.state()["cycles"]
                state = cpu.watchdog_state()
                self.assertEqual((state["state"], state["period"], state["reset"], state["last_service"]),
                                 ("active", 6, None, start))
                self.assertEqual(self.get(cpu, self.WDT + 0x24) & 0x0f, 0x0b)
                self.assertEqual(self.get(cpu, self.WDT + 0x28), 0xda7e4000)
                # Six ticks of 24 MHz are 93 cycles of 372 MHz.
                while cpu.state()["cycles"] < start + 92:
                    last = cpu.run(1 if sliced else start + 92 - cpu.state()["cycles"])
                self.assertEqual((last["status"], cpu.watchdog_state()["counter"]), ("budget", 5))
                last = cpu.run(1000)
                self.assertEqual((last["status"], last["cycles"]), ("watchdog_reset", start + 93))
                state = cpu.watchdog_state()
                self.assertEqual((state["state"], state["reset"]), ("timeout", {"cycle": start + 93, "cause": "timeout"}))
                self.assertEqual(self.get(cpu, self.WDT + 0x28) & 0xc000, 0x8000)   # WDFLAG set, WDEN cleared
                # The chip has reset and the unit is off: nothing runs, whatever is asked.
                again = cpu.run(1000)
                self.assertEqual((again["status"], again["cycles"]), ("watchdog_reset", start + 93))
                cpu.reset(0x1000, return_address=None)
                self.assertEqual(cpu.run(1000)["status"], "watchdog_reset")
                cpu.enable_board()                                                   # a new power-on
                self.assertEqual(cpu.watchdog_state()["state"], "off")
                self.assertEqual(cpu.run(1000)["status"], "budget")
                observed.append(start + 93)
        self.assertEqual(len(set(observed)), 1)

    def test_watchdog_service_clears_the_counter_and_only_the_sequence_does(self):
        with self.machine() as cpu:
            self.arm_watchdog(cpu, 24000)                                  # 1 ms: 372,000 cycles
            for _ in range(5):                                             # kicked every 0.8 ms, five periods on
                self.assertEqual(cpu.run(297600)["status"], "budget")
                self.assertEqual(cpu.watchdog_state()["counter"], 19200)
                self.kick(cpu)
                self.assertEqual(cpu.watchdog_state()["counter"], 0)
            state = cpu.watchdog_state()
            self.assertEqual((state["state"], state["services"], state["last_service"]), ("active", 5, cpu.state()["cycles"]))
            cpu.run(31 * 50)
            self.put(cpu, self.WDT + 0x28, 0xda7e4000)                     # DA7E alone: allowed, no service
            self.assertEqual((cpu.watchdog_state()["state"], cpu.watchdog_state()["counter"]), ("active", 100))
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)                     # A5C6: waiting for DA7E, still counting
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)
            cpu.run(31 * 50)
            self.assertEqual((cpu.watchdog_state()["state"], cpu.watchdog_state()["counter"]), ("service", 200))
            last = cpu.run(372000)                                         # and it times out there all the same
            self.assertEqual(last["status"], "watchdog_reset")
            self.assertEqual(cpu.watchdog_state()["reset"]["cycle"], cpu.watchdog_state()["last_service"] + 372000)
            self.assertEqual(cpu.watchdog_state()["services"], 5)

    def test_watchdog_write_protection(self):
        with self.machine() as cpu:
            for offset, value in ((0x24, 0x0b), (0x18, 24000), (0x1c, 0), (0x20, 0x80), (0x28, 0xa5c64000)):
                self.put(cpu, self.WDT + offset, value)
            # Pre-active: the counter, the period and WDEN take no writes; TGCR and TCR still do.
            for offset in (0x10, 0x14, 0x18, 0x1c):
                self.put(cpu, self.WDT + offset, 77)
            self.put(cpu, self.WDT + 0x28, 0xa5c60000)                     # the key with WDEN clear: WDEN stays
            self.assertEqual([self.get(cpu, self.WDT + o) for o in (0x10, 0x14, 0x18, 0x1c, 0x28)],
                             [0, 0, 24000, 0, 0xa5c64000])
            self.assertEqual(cpu.watchdog_state()["ignored_writes"], 5)
            self.put(cpu, self.WDT + 0x28, 0xda7e4000)
            # Active: only a reset stops it.
            for offset, value in ((0x20, 0), (0x24, 0), (0x24, 3), (0x18, 0xffffffff), (0x10, 0), (0x28, 0xa5c60000),
                                  (0x28, 0xda7e0000)):
                self.put(cpu, self.WDT + offset, value)
            self.assertEqual([self.get(cpu, self.WDT + o) for o in (0x18, 0x20, 0x24, 0x28)],
                             [24000, 0x80, 0x0b, 0xda7e4000])
            state = cpu.watchdog_state()
            self.assertEqual((state["state"], state["services"], state["ignored_writes"]), ("active", 1, 12))
            self.assertEqual(cpu.run(371999)["status"], "budget")
            self.assertEqual(cpu.run(1)["status"], "watchdog_reset")
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)                     # timed out: WDEN takes no write
            self.assertEqual(self.get(cpu, self.WDT + 0x28) & 0xc000, 0x8000)

    def test_watchdog_wrong_keys(self):
        with self.machine() as cpu:
            self.put(cpu, self.WDT + 0x24, 0x0b)
            self.put(cpu, self.WDT + 0x18, 24000)
            self.put(cpu, self.WDT + 0x20, 0x80)
            self.put(cpu, self.WDT + 0x28, 0xa5c60000)                     # the key without WDEN: still initial
            self.put(cpu, self.WDT + 0x28, 0x12344000)                     # WDEN with another key: still initial
            self.put(cpu, self.WDT + 0x28, 0xda7e4000)
            self.assertEqual(cpu.watchdog_state()["state"], "initial")
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)
            self.put(cpu, self.WDT + 0x28, 0x12344000)                     # pre-active, another key: back to initial
            self.assertEqual(cpu.watchdog_state()["state"], "initial")
            self.put(cpu, self.WDT + 0x28, 0xda7e4000)
            self.assertEqual(cpu.watchdog_state()["state"], "initial")
            self.assertEqual(cpu.run(1000000)["status"], "budget")         # never armed: no reset
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)
            self.put(cpu, self.WDT + 0x28, 0xda7e4000)
            cpu.run(3100)
            # Active, and a key that is neither: the timeout at once (29.1.6.3).
            self.put(cpu, self.WDT + 0x28, 0x12344000)
            at = cpu.state()["cycles"]
            self.assertEqual(cpu.watchdog_state()["reset"], {"cycle": at, "cause": "key"})
            self.assertEqual(cpu.run(100)["status"], "watchdog_reset")
        # Guest code: a loop that kicks keeps it from resetting; the same loop with a wrong second key resets.
        with self.machine(["stw .D1T1 a5,*a4", "stw .D1T1 a6,*a4", "b .S1 00001000", "nop 5"]) as cpu:
            self.arm_watchdog(cpu, 240)                                     # 3720 cycles
            for name, value in (("a4", self.WDT + 0x28), ("a5", 0xa5c64000), ("a6", 0xda7e4000)):
                cpu.set_register(name, value)
            self.assertEqual(cpu.run(40000)["status"], "budget")
            self.assertGreater(cpu.watchdog_state()["services"], 1000)
            cpu.set_register("a6", 0x12344000)
            last = cpu.run(40000)
            state = cpu.watchdog_state()
            self.assertEqual((last["status"], state["reset"]["cause"]), ("watchdog_reset", "key"))
            self.assertLess(last["cycles"] - state["last_service"], 100)
        with self.machine() as cpu:                                         # the same from the service state
            self.arm_watchdog(cpu, 24000)
            self.put(cpu, self.WDT + 0x28, 0xa5c64000)
            self.put(cpu, self.WDT + 0x28, 0x00004000)
            self.assertEqual(cpu.watchdog_state()["reset"]["cause"], "key")
        with self.machine() as cpu:                                         # ENAMODE12 clear: it does not count
            self.arm_watchdog(cpu, 6, enable=0)
            self.assertEqual(cpu.run(100000)["status"], "budget")
            self.assertEqual((cpu.watchdog_state()["state"], cpu.watchdog_state()["counter"]), ("active", 0))

    def test_each_timer_raises_its_own_event(self):
        # DSP event numbers of the C6748: T64P0_TINT12 4, T64P1_TINT12 40, T64P2_TINTALL 25, T64P3_TINTALL 86.
        for base, number in ((0x01c20000, 4), (0x01c21000, 40), (0x01f0c000, 25), (0x01f0d000, 86)):
            with self.subTest(timer=hex(base)), self.machine() as cpu:
                self.put(cpu, 0x01800104, 0x07060000 | number << 8 | 0x7f)   # interrupt 5 takes this event, 4 an unused one
                self.put(cpu, base + 0x18, 3)
                self.put(cpu, base + 0x24, 5)
                self.put(cpu, base + 0x20, 0x80)
                cpu.run(200)
                self.assertEqual(cpu.state()["registers"]["ifr"], 1 << 5)

    def test_wait_timer_edge_and_interrupt_entry_match_every_cycle_reference(self):
        observations = []
        for eager, sliced in ((False, False), (True, False), (False, True)):
            with self.subTest(eager=eager, sliced=sliced), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                cpu.map(0x2000, 4096, 7)
                self.install_handler(cpu, 4)
                cpu.set_register("istp", 0x2000)
                cpu.set_register("ier", 0x12)
                cpu.set_register("csr", 0x101)
                self.put(cpu, 0x01c20018, 3)
                self.put(cpu, 0x01c20024, 5)
                self.put(cpu, 0x01c20020, 0x40)  # one shot; Timer0 event at cycle 47
                cpu.profile_guest(1)
                rows = []
                for boundary in (46, 47, 48, 49, 57, 58, 70, 80):
                    while cpu.state()["cycles"] < boundary:
                        state = cpu.run(1 if sliced else boundary - cpu.state()["cycles"])
                    rows.append(state)
                self.assertEqual(rows[0]["registers"]["ifr"], 0)
                self.assertEqual(rows[1]["registers"]["ifr"], 16)
                self.assertEqual(rows[2]["interrupt_count"], 0)  # branch delay ends at 48
                self.assertEqual(rows[3]["interrupt_count"], 1)
                self.assertEqual(rows[3]["registers"]["irp"], 0x1000)
                self.assertEqual(rows[4]["pc"], 0x2080)  # nine-cycle interrupt entry
                self.assertEqual(rows[-1]["registers"]["a8"], 1)
                p = cpu.guest_profile()
                self.assertEqual((p["cycles"], p["interrupts"], p["interrupt_entry_cycles"]), (80, 1, 9))
                self.assertEqual(sum(p[k] for k in ("issue_cycles", "wait_cycles", "software_loop_cycles", "interrupt_entry_cycles")), 80)
                observations.append(rows)
        self.assertEqual(observations[0], observations[1])
        self.assertEqual(observations[0], observations[2])

    def test_timestamp_enable_ignores_written_value_and_does_not_restart(self):
        with self.machine(["mvc .S2 tscl,b5", "mvc .S2 b0,tscl", "mvc .S2 tscl,b1",
                           "mvc .S2 tscl,b2", "mvc .S2 b0,tscl", "mvc .S2 tscl,b4"]) as cpu:
            cpu.set_register("b0", 0xffffffff)
            state = cpu.run(100)
            self.assertEqual(state["registers"]["b5"], 0)
            self.assertEqual(state["registers"]["b1"], 0)
            self.assertEqual(state["registers"]["b2"], 1)
            self.assertEqual(state["registers"]["b4"], 3)

    def test_dint_and_rint_save_and_restore_global_interrupt_enable(self):
        with self.machine(["dint", "mvc .S2 csr,b4", "mvc .S2 tsr,b5", "rint", "mvc .S2 csr,b6"]) as cpu:
            cpu.set_register("csr", 3)
            state = cpu.run(100)
            self.assertEqual(state["registers"]["b4"], 2)
            self.assertEqual(state["registers"]["b5"], 2)
            self.assertEqual(state["registers"]["b6"], 3)

    def test_local_and_global_ram_alias_share_backing_storage(self):
        with CPU(self.work, decode=False) as cpu:
            cpu.map(0x11f00000, 32768, 3)
            cpu.alias(0x00f00000, 0x11f00000, 32768)
            cpu.write(0x00f00004, b"local")
            self.assertEqual(cpu.read(0x11f00004, 5), b"local")
            cpu.write(0x11f00008, b"global")
            self.assertEqual(cpu.read(0x00f00008, 6), b"global")

    def test_isr_icr_one_delay_slot_and_write_only_reads(self):
        with self.machine(["mvc .S2 b4,isr", "mvc .S2 ifr,b5", "mvc .S2 ifr,b6",
                           "mvc .S2 b4,icr", "mvc .S2 ifr,b7", "mvc .S2 ifr,b8", "mvc .S2 isr,b9"]) as cpu:
            cpu.set_register("b4", 1 << 6)
            state = cpu.run(100)
            self.assertEqual([state["registers"][r] for r in ("b5", "b6", "b7", "b8", "b9")], [0, 64, 64, 0, 0])

    def install_handler(self, cpu, number, texts=None):
        if texts is None:
            texts = ["add .L1 1,a8,a8", "mvc .S2 itsr,b9", "b .S2 irp", "nop 5"]
        start = 0x2000 + number * 32
        for index, text in enumerate(texts):
            address = start + index * 4
            cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))

    T2, EVT = 0x01f0c000, 25                                              # TIMER64P2 and its event, T64P2_TINTALL

    def exception_machine(self, handler, program=None, period=5000, tsr=0xc, ier=3):
        """A program at 0x1000, the exception handler at the NMI vector (ISTP + 0x20), and TIMER64P2's event
        routed only to EXCEP through the exception combiner. A10, A11 and B10 hold what a handler needs to clear
        the event (EVTCLR0's address and bit) and EFR.EXF."""
        cpu = self.machine(program)
        cpu.map(0x2000, 4096, 7)
        self.install_handler(cpu, 1, handler)
        for name, value in (("istp", 0x2000), ("tsr", tsr), ("ier", ier), ("csr", 0x100),
                            ("a10", 0x01800040), ("a11", 1 << self.EVT), ("b10", 1 << 30)):
            cpu.set_register(name, value)
        self.put(cpu, 0x01800040, 1 << self.EVT)
        self.put(cpu, 0x018000c0, 0xffffffff & ~(1 << self.EVT))
        for offset, value in ((0x20, 0), (0x18, period), (0x10, 0), (0x24, 5), (0x20, 0x80)):
            self.put(cpu, self.T2 + offset, value)                        # 186 MHz: a tick is two cycles
        return cpu

    RESUME = ["stw .D1T1 a11,*a10", "mvc .S2 b10,ecr", "add .L1 1,a8,a8", "b .S2 nrp", "nop 5"]
    STRAIGHT = ["nop 9"] * 40                                             # no branch for 360 cycles: interruptible

    def test_external_exception_is_taken_with_gie_clear_and_resumes(self):
        observed = []
        for eager, sliced in ((False, False), (True, False), (False, True)):
            with self.subTest(eager=eager, sliced=sliced), self.exception_machine(self.RESUME, self.STRAIGHT, period=60) as cpu:
                cpu.board_eager_polling(eager)
                step = lambda n: [cpu.run(1) for _ in range(n)][-1] if sliced else cpu.run(n)
                state = step(119)
                self.assertEqual((state["exception_count"], state["registers"]["efr"]), (0, 0))
                state = step(2)                                           # the match at cycle 120; taken the cycle after
                self.assertEqual((state["exception_count"], state["exception_blocked_count"]), (1, 0))
                r = state["registers"]
                self.assertEqual(r["efr"], 1 << 30)                       # EXF (bit 30), until ECR clears it
                self.assertEqual(r["ntsr"], 0x1000c)                      # TSR as it was (GEE, XEN), HWE; IB and SPLX clear
                self.assertEqual(r["tsr"], 0x404)                         # EXC set; GEE kept; XEN, GIE cleared
                self.assertEqual((r["ier"] & 2, r["csr"] & 1), (0, 0))    # NMIE cleared
                self.assertTrue(0x1000 <= r["nrp"] < 0x10a0 and r["nrp"] % 4 == 0)
                self.assertEqual(self.get(cpu, 0x018000e0), 1 << self.EVT)   # MEXPFLAG0
                nrp, entered = r["nrp"], state["cycles"]
                while cpu.state()["pc"] != 0x2020:
                    cpu.run(1)
                self.assertEqual(cpu.state()["cycles"] - entered, 8)      # nine cycles of overhead from the cycle it was taken
                state = step(40)
                r = state["registers"]
                self.assertEqual((r["a8"], r["efr"], r["tsr"], r["ier"] & 2), (1, 0, 0xc, 2))   # resumed: TSR from NTSR, NMIE back
                self.assertEqual(self.get(cpu, 0x018000e0), 0)
                self.assertTrue(nrp <= state["pc"] < 0x10a0)
                self.assertEqual(state["interrupt_count"], 0)
                state = step(100)                                         # the next period: taken again
                self.assertEqual((state["exception_count"], state["registers"]["a8"]), (2, 2))
                observed.append((nrp, entered))
        self.assertEqual(len(set(observed)), 1)

    def test_external_exception_enables_and_the_edge(self):
        # XEN clear: the flag waits in EFR, and the exception is taken as soon as XEN is set.
        with self.exception_machine(self.RESUME, self.STRAIGHT, period=60, tsr=4) as cpu:
            state = cpu.run(200)
            self.assertEqual((state["exception_count"], state["registers"]["efr"]), (0, 1 << 30))
            cpu.set_register("tsr", 0xc)
            self.assertEqual(cpu.run(2)["exception_count"], 1)
        # NMIE clear, as inside a handler: the same.
        with self.exception_machine(self.RESUME, self.STRAIGHT, period=60, ier=1) as cpu:
            state = cpu.run(200)
            self.assertEqual((state["exception_count"], state["registers"]["efr"]), (0, 1 << 30))
            cpu.set_register("ier", 3)
            self.assertEqual(cpu.run(2)["exception_count"], 1)
        # GEE clear: never.
        with self.exception_machine(self.RESUME, self.STRAIGHT, period=60, tsr=8) as cpu:
            self.assertEqual(cpu.run(300)["exception_count"], 0)
        # Masked in EXPMASK0, the event only sets its flag; unmasking it with the flag set raises EXCEP at once.
        with self.exception_machine(self.RESUME, self.STRAIGHT, period=60) as cpu:
            self.put(cpu, 0x018000c0, 0xffffffff)
            state = cpu.run(200)
            self.assertEqual((state["exception_count"], state["registers"]["efr"]), (0, 0))
            self.assertEqual((self.get(cpu, 0x01800000) >> self.EVT & 1, self.get(cpu, 0x018000e0)), (1, 0))
            self.put(cpu, 0x018000c0, 0xffffffff & ~(1 << self.EVT))
            self.assertEqual(cpu.run(2)["exception_count"], 1)
        # A handler that clears EXF but leaves the event flag set: EXCEP stays high, the CPU sees no new edge and
        # no later event is taken (SPRUFK5A 7.2.4, the note under step 4).
        with self.exception_machine(["mvc .S2 b10,ecr", "b .S2 nrp", "nop 5"], self.STRAIGHT, period=60) as cpu:
            state = cpu.run(350)
            self.assertEqual((state["exception_count"], state["registers"]["efr"]), (1, 0))
            self.put(cpu, 0x01800040, 1 << self.EVT)                      # the line falls; the next event is an edge again
            self.assertEqual(cpu.run(125)["exception_count"], 2)
        # A handler that clears the event but not EXF: taken again as soon as B NRP has set NMIE and XEN.
        with self.exception_machine(["stw .D1T1 a11,*a10", "add .L1 1,a8,a8", "b .S2 nrp", "nop 5"], self.STRAIGHT, period=60) as cpu:
            state = cpu.run(200)
            self.assertGreater(state["exception_count"], 2)
            self.assertEqual(state["registers"]["a8"], state["exception_count"] - (1 if state["pc"] < 0x202c else 0))
        # A second unmasked event keeps the line high after the first is cleared: still one exception.
        with self.exception_machine(self.RESUME, self.STRAIGHT, period=60) as cpu:
            self.put(cpu, 0x018000c0, 0xffffffff & ~(1 << self.EVT) & ~(1 << 26))
            cpu.run(100)
            self.put(cpu, 0x01800020, 1 << 26)                            # EVTSET0: event 26, never cleared
            self.assertEqual(cpu.run(4)["exception_count"], 1)
            self.assertEqual(cpu.run(400)["exception_count"], 1)
        # The exception while one is being processed (TSR.EXC set) would go to the reset vector: not modelled.
        with self.exception_machine(["stw .D1T1 a11,*a10", "mvc .S2 b10,ecr", "mvc .S2 b11,ier", "mvc .S2 b12,tsr",
                                     "nop 9", "nop 9", "nop 9", "nop 9"], self.STRAIGHT, period=20) as cpu:
            cpu.set_register("b11", 3)
            cpu.set_register("b12", 0x40c)
            with self.assertRaisesRegex(CoreFault, "exception processing"):
                cpu.run(400)

    def test_external_exception_at_a_point_that_is_not_interruptible(self):
        # The default program is a branch to itself, nearly always in its delay slots. An interrupt waits for the
        # branch to land; the exception is taken where it finds the CPU, with NTSR.IB set, and the branch in flight is lost: NRP is the packet after the
        # delay slots, where this program has no code. The handler stays in the handler, as one must with IB set.
        stay = ["add .L1 1,a8,a8", "b .S1 00002024", "nop 5"]
        observed = []
        for eager, sliced in ((False, False), (True, False), (False, True)):
            with self.subTest(eager=eager, sliced=sliced), self.exception_machine(stay, period=5000) as cpu:
                cpu.board_eager_polling(eager)
                if sliced:
                    cpu.run(9900)
                    for _ in range(130):
                        state = cpu.run(1)
                else:
                    state = cpu.run(10030)
                self.assertEqual((state["exception_count"], state["exception_blocked_count"]), (1, 1))
                self.assertEqual(state["registers"]["ntsr"], 0x1800c)      # IB, HWE
                self.assertEqual((state["registers"]["nrp"], state["registers"]["a8"]), (0x1008, 1))
                self.assertTrue(0x2024 <= state["pc"] < 0x2030)
                observed.append(state["cycles"])
        self.assertEqual(len(set(observed)), 1)

    def test_maskable_interrupt_priority_latency_context_and_return_across_slices(self):
        states = []
        for sliced in (False, True):
            with self.subTest(sliced=sliced), self.machine(["mvk .S1 42,a4"]) as cpu:
                cpu.map(0x2000, 4096, 7)
                self.install_handler(cpu, 4)
                self.install_handler(cpu, 5)
                cpu.set_register("istp", 0x2000)
                cpu.set_register("ier", 0x32)
                cpu.set_register("csr", 0x101)
                cpu.set_register("tsr", 0x49)
                cpu.set_register("ifr", 0x30)
                state = cpu.run(1)
                self.assertEqual(state["registers"]["irp"], 0x1000)
                self.assertEqual(state["registers"]["itsr"], 0x49)
                self.assertEqual(state["registers"]["tsr"], 0x200)
                self.assertEqual(state["registers"]["csr"] & 3, 2)
                self.assertEqual(state["interrupt_count"], 1)
                state = cpu.run(8)
                self.assertEqual(state["pc"], 0x2080)
                self.assertEqual(state["registers"]["ifr"], 0x20)
                state = cpu.run(1 if sliced else 100)
                while state["status"] == "budget":
                    state = cpu.run(1)
                self.assertEqual(state["status"], "returned")
                self.assertEqual(state["interrupt_count"], 2)
                self.assertEqual(state["registers"]["a8"], 2)
                self.assertEqual(state["registers"]["a4"], 42)
                self.assertEqual(state["registers"]["tsr"], 0x49)
                self.assertEqual(state["registers"]["csr"] & 3, 3)
                self.assertEqual(state["registers"]["ifr"], 0)
                states.append(state)
        self.assertEqual(states[0], states[1])

    def test_untaken_branch_blocks_interrupts_for_five_delay_slots(self):
        with self.machine(["[a0] b .S1 00001000", *(["nop"] * 5), "nop"]) as cpu:
            cpu.map(0x2000, 4096, 7)
            self.install_handler(cpu, 4)
            cpu.set_register("istp", 0x2000)
            cpu.set_register("ier", 0x12)
            cpu.set_register("csr", 0x101)
            cpu.run(1)
            cpu.set_register("ifr", 0x10)
            self.assertEqual(cpu.run(5)["interrupt_count"], 0)
            self.assertEqual(cpu.run(1)["interrupt_count"], 1)
            self.assertEqual(cpu.state()["registers"]["irp"], 0x1018)


if __name__ == "__main__":
    unittest.main()

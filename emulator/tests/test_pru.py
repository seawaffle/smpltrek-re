"""The PRU subsystem model (core/pru.h): two PRUv1 cores, their RAMs and control registers, the system bus, and the
DSP's local reset driven from a PRU. The programs are assembled with GNU binutils for --target=pru; their sources
are in the comments. No firmware is needed."""
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cpu import CPU, CoreFault
from ir import Instruction, instruction

PRU, PSC0 = 0x01c30000, 0x01c10000
DATA = (PRU, PRU + 0x2000)
CONTROL = (PRU + 0x7000, PRU + 0x7800)
CODE = (PRU + 0x8000, PRU + 0xc000)

# Every arithmetic and logic operation, register parts, each branch, JAL and a register JMP, bursts:
#   ldi r1,0x1234; ldi r2,0xfff0; add r3,r1,r2; add r4.b0,r1.b0,0xf0; adc r5,r1,0; sub r6,r1,r2; suc r7,r2,1;
#   rsb r8,r1,0xff; lsl r9,r1,4; lsr r10,r2,4; and r11,r1,r2; or r12,r1,r2; xor r13,r1,r2; not r14,r1;
#   min r15,r1,r2; max r16,r1,r2; clr r17,r2,4; set r18,r1,0; mov r19.w1,r1.w0; ldi r20,0;
#   qbgt l1,r1,0xff; set r20,r20,0; l1: qblt l2,r1,0xff; set r20,r20,1; l2: qbge l3,r1.b0,0x34; set r20,r20,2;
#   l3: qble l4,r1,0; set r20,r20,3; l4: qbbs l5,r1,2; set r20,r20,4; l5: qbbc l6,r1,2; set r20,r20,5;
#   l6: qba l7; set r20,r20,6; l7: jal r21.w0,sub1; ldi r0,0; sbbo &r3,r0,0x40,72; sbbo &r21,r0,0x88,8;
#   lbbo &r23.b1,r0,0x41,2; sbbo &r23,r0,0x90,4; halt; sub1: ldi r22,0x55aa; jmp r21.w0
OPS = (0x241234e1, 0x24fff0e2, 0x00e2e1e3, 0x01f00104, 0x0300e1e5, 0x04e2e1e6, 0x0701e2e7, 0x0dffe1e8, 0x0904e1e9,
       0x0b04e2ea, 0x10e2e1eb, 0x12e2e1ec, 0x14e2e1ed, 0x1700e1ee, 0x18e2e1ef, 0x1ae2e1f0, 0x1d04e2f1, 0x1f00e1f2,
       0x130081b3, 0x240000f4, 0x61ffe102, 0x1f00f4f4, 0x49ffe102, 0x1f01f4f4, 0x71340102, 0x1f02f4f4, 0x5900e102,
       0x1f03f4f4, 0xd102e102, 0x1f04f4f4, 0xc902e102, 0x1f05f4f4, 0x78000002, 0x1f06f4f4, 0x23002995, 0x240000e0,
       0xe9406083, 0xe1886095, 0xf14100b7, 0xe1902097, 0x2a000000, 0x2455aaf6, 0x20950000)
# A polling loop, 1000 loads of the word whose address is at data RAM +0; the last value to +8:
#   ldi r0,0; lbbo &r2,r0,0,4; ldi r5,1000; loop: lbbo &r4,r2,0,4; sub r5,r5,1; qbne loop,r5,0; sbbo &r4,r0,8,4; halt
POLL = (0x240000e0, 0xf1002082, 0x2403e8e5, 0xf1002284, 0x0501e5e5, 0x6f00e5fe, 0xe1082084, 0x2a000000)
# The core's own map: the other core's data RAM (+0x10), a gap read (+0x14) and written, its own CONTROL (+0x18) and
# CYCLE (+0x1c), PRU1 started through 0x7800 (its CONTROL then at +0x20) and reset again (+0x24):
#   ldi r0,0; ldi r1,0x2000; lbbo &r2,r1,4,4; sbbo &r2,r0,0x10,4; ldi r3,0x300; lbbo &r4,r3,0,4; sbbo &r4,r0,0x14,4;
#   sbbo &r1,r3,0,4; ldi r5,0x7000; lbbo &r6,r5,0,4; sbbo &r6,r0,0x18,4; lbbo &r7,r5,12,4; sbbo &r7,r0,0x1c,4;
#   ldi r8,0x7800; ldi r9,3; sbbo &r9,r8,0,4; ldi r10,100; wait: sub r10,r10,1; qbne wait,r10,0; lbbo &r11,r8,0,4;
#   sbbo &r11,r0,0x20,4; ldi r9,0; sbbo &r9,r8,0,4; lbbo &r11,r8,0,4; sbbo &r11,r0,0x24,4; halt
MAP = (0x240000e0, 0x242000e1, 0xf1042182, 0xe1102082, 0x240300e3, 0xf1002384, 0xe1142084, 0xe1002381, 0x247000e5,
       0xf1002586, 0xe1182086, 0xf10c2587, 0xe11c2087, 0x247800e8, 0x240003e9, 0xe1002889, 0x240064ea, 0x0501eaea,
       0x6f00eaff, 0xf100288b, 0xe120208b, 0x240000e9, 0xe1002889, 0xf100288b, 0xe124208b, 0x2a000000)
# Counts in its data RAM +0x40 for ever: ldi r0,0; loop: lbbo &r1,r0,0x40,4; add r1,r1,1; sbbo &r1,r0,0x40,4; jmp loop
COUNT = (0x240000e0, 0xf1402081, 0x0101e1e1, 0xe1402081, 0x21000100)
# Holds the DSP in local reset, sets HOST1CFG to the word at data RAM +0 and lets it go:
#   ldi r0,0; ldi32 r1,0x01c10a3c; ldi32 r2,0x01c14038; ldi r3,0x003; sbbo &r3,r1,0,4; ldi r4,2000;
#   d1: sub r4,r4,1; qbne d1,r4,0; ldi32 r5,0x83e70b13; sbbo &r5,r2,0,4; ldi32 r5,0x95a4f1e0; sbbo &r5,r2,4,4;
#   lbbo &r6,r0,0,4; sbbo &r6,r2,12,4; ldi r3,0x103; sbbo &r3,r1,0,4; halt
LRST = (0x240000e0, 0x2401c1c1, 0x240a3c81, 0x2401c1c2, 0x24403882, 0x240003e3, 0xe1002183, 0x2407d0e4, 0x0501e4e4,
        0x6f00e4ff, 0x2483e7c5, 0x240b1385, 0xe1002285, 0x2495a4c5, 0x24f1e085, 0xe1042285, 0xf1002086, 0xe10c2286,
        0x240103e3, 0xe1002183, 0x2a000000)

# LMBD, the constants table (LBCO, SBCO; entry 30 through CONTABPROPTR1) and a burst whose length is in R0:
#   ldi r0,0; ldi r1,0x00f0; lmbd r2,r1,1; lmbd r3,r1.b1,1; lbco &r4,4,4,4; sbco &r4,3,0x30,4; ldi32 r5,0x00010002;
#   ldi r6,0x7000; sbbo &r5,r6,0x2c,4; lbco &r7,30,4,4; sbco &r7,3,0x34,4; ldi r0.b0,6; ldi r8,0;
#   lbbo &r8,r6,0,r0.b0; ldi r0,0; sbbo &r2,r0,0x38,8; sbbo &r8,r0,0x44,8; halt
TABLE = (0x240000e0, 0x2400f0e1, 0x2701e1e2, 0x270121e3, 0x91042484, 0x81302384, 0x240001c5, 0x24000285, 0x247000e6,
         0xe12c2685, 0x91043e87, 0x81342387, 0x24000600, 0x240000e8, 0xff00c608, 0x240000e0, 0xe1386082, 0xe1446088,
         0x2a000000)


class PruModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="pru-test-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    @staticmethod
    def get(cpu, address):
        return struct.unpack("<I", cpu.read(address, 4))[0]

    @staticmethod
    def put(cpu, address, value):
        cpu.write(address, struct.pack("<I", value & 0xffffffff))

    def module(self, cpu, psc, number, state):
        self.put(cpu, psc + 0xa00 + 4 * number, state | (0x100 if (psc, number) == (PSC0, 15) else 0))
        self.put(cpu, psc + 0x120, 1)
        cpu.run(32)
        self.assertEqual(self.get(cpu, psc + 0x800 + 4 * number) & 63, state)

    def machine(self, power=True):
        """The board with the GPIO clock on, shared RAM and a page of DDR, the DSP spinning at 0x1000 (and a second
        loop at 0x3000 for a restart), and the PRUs' module on."""
        cpu = CPU(self.work, decode=False)
        cpu.enable_board(profile=1)
        cpu.map(0x1000, 0x3000, 7); cpu.map(0x80000000, 0x20000, 7); cpu.map(0xc0000000, 4096, 7)
        for base in (0x1000, 0x3000):
            for address, text in ((base, f"b .S1 {base:08x}"), (base + 4, "nop 5")):
                cpu.install(address, address + 4, False, base, 32, (Instruction * 1)(instruction(address, text)))
        cpu.reset(0x1000, return_address=None)
        if power:
            self.module(cpu, PSC0, 13, 3)
        return cpu

    def load(self, cpu, core, words):
        self.put(cpu, CONTROL[core], 0)                               # held in reset, the program counter at 0
        for index, word in enumerate(words):
            self.put(cpu, CODE[core] + 4 * index, word)

    def test_every_operation(self):
        with self.machine() as cpu:
            self.load(cpu, 0, OPS)
            self.put(cpu, CONTROL[0], 3)
            cpu.run(2000)
            state = cpu.pru_state(0)
            self.assertEqual((state["enabled"], state["halts"], state["pc"], state["strays"]), (False, 1, 40, 0))
            words = [self.get(cpu, DATA[0] + 0x40 + 4 * n) for n in range(18)]
            self.assertEqual([f"{w:08x}" for w in words],
                             ["00011224", "00000024", "00001235", "ffff1244", "0000ffee", "ffffeecb", "00012340",
                              "00000fff", "00001230", "0000fff4", "0000edc4", "ffffedcb", "00001234", "0000fff0",
                              "0000ffe0", "00001235", "00123400", "00000021"])   # r3 to r20
            self.assertEqual([self.get(cpu, DATA[0] + 0x88 + 4 * n) for n in range(3)], [35, 0x55aa, 0x00011200])
            self.assertEqual(self.get(cpu, CONTROL[0]), 0x0001)       # halted: ENABLE and RUNSTATE clear
            self.assertEqual(self.get(cpu, CONTROL[0] + 4), 40)       # STATUS: still on the HALT

    def test_load_latency_by_region_sets_a_polling_loops_period(self):
        # setup 5 cycles, 1000 x (load + sub + qbne), a local store 3, halt 1
        for address, latency in ((0x80000100, 12), (0xc0000000, 27), (0x01e26048, 19), (0x01f0d018, 17), (0x100, 2)):
            with self.subTest(address=hex(address)), self.machine() as cpu:
                self.load(cpu, 0, POLL)
                self.put(cpu, DATA[0], address)
                self.put(cpu, 0x80000100, 0x11223344)
                self.put(cpu, CONTROL[0], 0xb)
                start = cpu.state()["cycles"]
                cpu.run(2 * (9 + 1000 * (3 + latency)) + 200)
                state = cpu.pru_state(0)
                self.assertFalse(state["enabled"])
                self.assertEqual(state["cycle"], 9 + 1000 * (3 + latency))
                self.assertEqual(self.get(cpu, CONTROL[0] + 0xc), state["cycle"])
                self.assertLessEqual(state["next_cycle"] - start, 2 * state["cycle"] + 64)   # two CPU cycles each
                self.assertEqual(state["bus_reads"], 0 if address < 0x10000 else 1000)
                if address == 0x80000100:
                    self.assertEqual(self.get(cpu, DATA[0] + 8), 0x11223344)

    def test_a_cores_own_map_and_the_other_core(self):
        states = []
        for eager in (False, True):
            with self.subTest(eager=eager), self.machine() as cpu:
                cpu.board_eager_polling(eager)
                self.load(cpu, 0, MAP); self.load(cpu, 1, COUNT)
                self.put(cpu, DATA[1] + 4, 0xcafef00d)
                self.put(cpu, CONTROL[0], 0xb)
                cpu.run(2000)
                first, second = cpu.pru_state(0), cpu.pru_state(1)
                self.assertEqual((first["enabled"], first["strays"], first["bus_reads"]), (False, 2, 0))
                seen = [self.get(cpu, DATA[0] + 0x10 + 4 * n) for n in range(6)]
                self.assertEqual((seen[0], seen[1], seen[2]), (0xcafef00d, 0, 0x800b))   # PRU1's RAM, a gap, CONTROL
                self.assertGreater(seen[3], 0)                                           # its own CYCLE, running
                self.assertEqual((seen[4], seen[5]), (0x8003, 0x0001))                   # PRU1 running, then reset
                self.assertEqual((second["enabled"], second["pc"]), (False, 0))
                self.assertGreater(self.get(cpu, DATA[1] + 0x40), 10)                    # PRU1 did run meanwhile
                states.append((first, second, [self.get(cpu, DATA[k] + 4 * n) for k in (0, 1) for n in range(128)]))
        self.assertEqual(states[0], states[1])                        # the same whatever the board's polling

    def test_control_registers_gaps_and_the_power_module(self):
        with self.machine(power=False) as cpu:
            self.load(cpu, 0, COUNT)
            self.put(cpu, CONTROL[0], 3)
            cpu.run(1000)
            self.assertEqual(cpu.pru_state(0)["executed"], 0)         # the module is off: no clock
            self.module(cpu, PSC0, 13, 3)
            cpu.run(1000)
            self.assertGreater(cpu.pru_state(0)["executed"], 100)
            self.put(cpu, CONTROL[0], 0x00050000)                     # reset: the program counter takes PCRESETVAL
            self.assertEqual((self.get(cpu, CONTROL[0]), self.get(cpu, CONTROL[0] + 4)), (0x00050001, 5))
            self.put(cpu, CONTROL[0], 0xb)
            cpu.run(2000)
            # between and past the blocks nothing exists
            before = cpu.pru_state(0)["dsp_strays"]
            self.put(cpu, DATA[0] + 0x200, 0x12345678)
            self.assertEqual((self.get(cpu, DATA[0] + 0x200), self.get(cpu, PRU + 0x4000)), (0, 0))
            self.assertEqual(cpu.pru_state(0)["dsp_strays"], before + 3)
            self.put(cpu, CODE[1] + 0xffc, 0xa5a5a5a5)                # the last word of a 4 KiB instruction RAM
            self.assertEqual(self.get(cpu, CODE[1] + 0xffc), 0xa5a5a5a5)
            counted = self.get(cpu, DATA[0] + 0x40)
            self.module(cpu, PSC0, 13, 0)                             # module reset: the cores stop, the RAMs stay
            self.module(cpu, PSC0, 13, 3)
            self.assertEqual((self.get(cpu, CONTROL[0]), self.get(cpu, CONTROL[0] + 0xc)), (1, 0))
            self.assertGreaterEqual(self.get(cpu, DATA[0] + 0x40), counted)
            self.assertEqual(self.get(cpu, CODE[0]), COUNT[0])

    def test_a_pru_holds_the_dsp_in_local_reset_and_restarts_it_elsewhere(self):
        with self.machine() as cpu:
            self.assertEqual((self.get(cpu, PSC0 + 0xa3c), self.get(cpu, PSC0 + 0x83c)), (0x103, 0x1d03))   # as the unit
            self.put(cpu, 0x01c14038, 0)                              # SYSCFG locked: the PRU unlocks it
            self.load(cpu, 0, LRST)
            self.put(cpu, DATA[0], 0x3000)
            cpu.set_register("a4", 77)
            self.put(cpu, CONTROL[0], 3)
            held = cpu.run(4000)                                      # the hold lasts 2000 loops: 8000 CPU cycles
            self.assertTrue(cpu.pru_state(0)["dsp_held"])
            self.assertEqual((held["pc"], held["registers"]["a4"]), (0x00700000, 0))   # at HOST1CFG's address, in reset
            self.assertEqual((self.get(cpu, PSC0 + 0xa3c), self.get(cpu, PSC0 + 0x83c)), (0x003, 0x1c03))
            state = cpu.run(8000)
            self.assertEqual(state["cycles"], held["cycles"] + 8000)  # time went on throughout
            self.assertFalse(cpu.pru_state(0)["dsp_held"])
            self.assertEqual(state["pc"] & ~31, 0x3000)               # restarted where HOST1CFG pointed
            self.assertEqual((self.get(cpu, 0x01c14044), self.get(cpu, PSC0 + 0xa3c)), (0x3001, 0x103))
            self.assertEqual(cpu.pru_state(0)["bus_writes"], 5)

    def test_the_dsp_can_hold_itself_and_the_host_can_release_it(self):
        with self.machine() as cpu:
            self.put(cpu, 0x01c14044, 0x3000)
            self.put(cpu, PSC0 + 0xa3c, 0x003)
            self.assertEqual(cpu.run(1000)["pc"], 0x3000)             # held: not running, at the entry
            self.put(cpu, PSC0 + 0xa3c, 0x103)
            self.assertEqual(cpu.run(1000)["pc"] & ~31, 0x3000)
            self.assertFalse(cpu.pru_state(0)["dsp_held"])

    def test_a_pru_access_to_a_module_that_is_off(self):
        ipr = 0x01c01068                                              # EDMA3 CC0, which the model refuses when off
        with self.machine() as cpu:
            self.load(cpu, 0, POLL)
            self.put(cpu, DATA[0], ipr)
            self.put(cpu, CONTROL[0], 3)
            with self.assertRaisesRegex(CoreFault, "PRU0: load from 0x01c01068: EDMA"):
                cpu.run(1000)
        with self.machine() as cpu:
            cpu.pru_tolerant()
            self.load(cpu, 0, POLL)
            self.put(cpu, DATA[0], ipr)
            self.put(cpu, CONTROL[0], 3)
            cpu.run(50000)
            state = cpu.pru_state(0)
            self.assertEqual((state["enabled"], state["off_module_accesses"]), (False, 1000))
            self.assertEqual(self.get(cpu, DATA[0] + 8), 0)           # read as 0
            rows = cpu.psc_violations()[0]
            self.assertTrue(any(row["pc"] == 0xfffffff1 and row["address"] == ipr for row in rows))

    def test_lmbd_the_constants_table_and_a_burst_length_in_r0(self):
        with self.machine() as cpu:
            self.load(cpu, 0, TABLE)
            self.put(cpu, DATA[1] + 4, 0xcafef00d)                    # entry 4: the other core's data RAM
            self.put(cpu, 0x80000204, 0x5eed1234)                     # entry 30 with C30 = 2: 0x80000200
            self.put(cpu, CONTROL[0], 3)
            cpu.run(2000)
            self.assertEqual(cpu.pru_state(0)["halts"], 1)
            self.assertEqual([self.get(cpu, DATA[0] + at) for at in (0x30, 0x34, 0x38, 0x3c)], [0xcafef00d, 0x5eed1234, 7, 32])
            self.assertEqual([self.get(cpu, DATA[0] + at) for at in (0x44, 0x48)], [0x8003, 14])   # 6 bytes: CONTROL, STATUS
            self.assertEqual(self.get(cpu, CONTROL[0] + 0x2c), 0x00010002)
            self.assertEqual([self.get(cpu, CONTROL[0] + 0x480 + 4 * n) for n in (1, 11, 30, 31)],
                             [0x01c20000, 0x01d0c000, 0x80000200, 0xc0000100])   # the table, as debug shows it
            self.assertEqual(self.get(cpu, CONTROL[0] + 0x400 + 4 * 2), 7)       # and R2

    def test_single_step_and_the_cycle_counter(self):
        with self.machine() as cpu:
            self.load(cpu, 0, COUNT)
            for expected in (1, 2, 3):
                self.put(cpu, CONTROL[0], 0x103)                      # SINGLESTEP: one instruction, then ENABLE clears
                cpu.run(500)
                self.assertEqual((self.get(cpu, CONTROL[0] + 4), self.get(cpu, CONTROL[0]) & 0x8002), (expected, 0))
            # 1020 one-byte loads from DDR (28 cycles each) and a jump back: 23.1 s to count to the top
            self.load(cpu, 0, (0x240000e0, 0xf1002082) + (0xf1000204,) * 1020 + (0x21000200,))
            self.put(cpu, DATA[0], 0xc0000000)
            self.put(cpu, CONTROL[0], 0xb)
            cpu.run(10000)
            self.put(cpu, CONTROL[0] + 0xc, 0)                        # running and counting: not cleared
            counted = self.get(cpu, CONTROL[0] + 0xc)
            self.assertGreater(counted, 4000)
            self.put(cpu, CONTROL[0], 3)                              # the counter stopped: a write clears it
            self.put(cpu, CONTROL[0] + 0xc, 0x1234)
            self.assertEqual(self.get(cpu, CONTROL[0] + 0xc), 0)
            self.put(cpu, CONTROL[0], 0xb)
            for _ in range(10):
                cpu.run(880_000_000)
            self.assertEqual(self.get(cpu, CONTROL[0] + 0xc), 0xffffffff)   # it does not wrap,
            self.assertEqual(self.get(cpu, CONTROL[0]) & 0x800a, 0x8002)    # and COUNTENABLE is cleared; still running

    def test_an_instruction_outside_the_model_stops_the_run(self):
        with self.machine() as cpu:
            self.load(cpu, 1, (0x3e800000,))                          # slp 1
            self.put(cpu, CONTROL[1], 3)
            with self.assertRaisesRegex(CoreFault, "PRU1: SCAN, SLP and the later cores' instructions are not modelled"):
                cpu.run(1000)


if __name__ == "__main__":
    unittest.main()

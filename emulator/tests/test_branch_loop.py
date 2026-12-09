"""Branch-loop blocks: loops whose branch back lands at an iteration's start.

OVERLAPPED: four one-cycle packets with a branch to the start in the third, so a new iteration starts every four
cycles and one branch is in flight whenever one does, the shape GCC writes for a tight loop without SPLOOP.
Interrupts wait for the loop's end (a branch in flight holds them back).
SINGLE: seven one-cycle packets with the branch in the second, landing just as the body ends; nothing is in
flight between iterations, so an interrupt is taken there.
In both, loads land in the next iteration, a float multiply crosses into the next, and each iteration stores.
Interrupts are requested at random moments and runs are cut at random budgets: the interpreter and the blocks
must leave the same state at every boundary.
"""
import random
import shutil
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from blocks import compile_blocks
from cpu import CPU
from ir import Instruction, instruction

START = 0x1000
PRIME = START + 4 * 6
LOOP = PRIME + 4 * 2
OVERLAPPED = [
    "mvk .S2 0x1400,b0", "mvc .S2 b0,istp", "mvk .S2 0x13,b1", "mvc .S2 b1,ier",
    "mvk .S1 37,a1", "mvk .S2 0x1800,b4",
    # PRIME: the first branch, issued two cycles before the loop's start
    f"[a1] b .S1 {LOOP:08x}", "mvk .S2 0x1c00,b5",
    # LOOP: a period of four cycles, the branch in the third
    "ldw .D2T1 *b4++,a6", "add .L1 a7,a6,a7", f"[a1] b .S1 {LOOP:08x}", "[a1] sub .L1 a1,1,a1",
    "mpysp .M1 a6,a6,a9", "stw .D2T1 a7,*b5++", "add .L1 a9,a8,a8",
    "addu .L1 a8,a9,a5:a4", "add .L1 a10,1,a10", f"b .S1 {START + 4 * 4:08x}", "nop 5",
]
SINGLE_LOOP = START + 4 * 7
SINGLE = [
    "mvk .S2 0x1400,b0", "mvc .S2 b0,istp", "mvk .S2 0x13,b1", "mvc .S2 b1,ier",
    "mvk .S1 37,a1", "mvk .S2 0x1800,b4", "mvk .S2 0x1c00,b5",
    # SINGLE_LOOP: a period of seven cycles, the branch in the second
    "ldw .D2T1 *b4++,a6", f"[a1] b .S1 {SINGLE_LOOP:08x}", "[a1] sub .L1 a1,1,a1", "add .L1 a7,a6,a7",
    "mpysp .M1 a6,a6,a9", "stw .D2T1 a7,*b5++", "add .L1 a9,a8,a8",
    "addu .L1 a8,a9,a5:a4", "add .L1 a10,1,a10", f"b .S1 {START + 4 * 4:08x}", "nop 5",
]
HANDLER = ["add .L1 a12,1,a12", "mvc .S2 irp,b14", "b .S2 irp", "nop 5"]


@unittest.skipUnless(shutil.which("g++"), "host g++ required")
class BranchLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="smpltrek-branch-loop-")
        cls.work = Path(cls.temporary.name)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def start(self, cpu):
        cpu.reset(START, return_address=None)
        cpu.set_register("csr", 0x101)  # GIE
        cpu.write(0x1800, bytes(range(256)) * 4)

    def observe(self, program, entry, mode, steps, requests):
        with CPU(self.work, decode=False) as cpu:
            cpu.map(0x1000, 4096, 7)
            for base, texts in ((START, program), (0x1480, HANDLER)):
                for index, text in enumerate(texts):
                    address = base + index * 4
                    cpu.install(address, address + 4, False, address & ~31, 32, (Instruction * 1)(instruction(address, text)))
            cpu.fast_forward(False)
            sources = ""
            if mode == "blocks":
                self.start(cpu)
                cpu.blocks(True, heat=True)
                for _ in range(30):
                    cpu.set_register("ifr", 0x10); cpu.run(150)
                self.assertGreater(compile_blocks(cpu, minimum_heat=1), 0)
                planned = cpu.block_source(entry)
                sources = planned[0] if planned else ""
                cpu.blocks(True)
            self.start(cpu)
            rows = []
            for index, step in enumerate(steps):
                if index in requests:
                    cpu.set_register("ifr", 0x10)
                rows.append(cpu.run(step))
            return rows, cpu.block_state(), sources

    def check(self, program, entry, period):
        rng = random.Random(4096 + period)
        steps = [rng.choice((1, 1, 2, 3, 4, 5, 7, 19, 64, 150)) for _ in range(500)]
        requests = {index for index in range(len(steps)) if rng.random() < 0.1}
        interpreted, _, _ = self.observe(program, entry, "lean", steps, requests)
        blocks, stats, source = self.observe(program, entry, "blocks", steps, requests)
        last = interpreted[-1]
        self.assertEqual(last["status"], "budget")
        self.assertGreater(last["registers"]["a10"], 10)          # the loop ran to its end many times
        self.assertGreater(last["interrupt_count"], 20)           # and interrupts were taken
        for index, (a, b) in enumerate(zip(interpreted, blocks)):
            self.assertEqual(a, b, f"interpreter and blocks differ after step {index}")
        self.assertIn(f"cycle {period - 1} of {period}", source)  # planned as a branch loop of this period
        self.assertGreater(stats["branch_loop_cycles"], last["cycles"] // 4)
        return interpreted

    def test_an_overlapped_loop_agrees_with_the_interpreter_at_every_boundary(self):
        self.check(OVERLAPPED, LOOP, 4)

    def test_a_loop_whose_branch_lands_as_it_ends_agrees_with_the_interpreter_at_every_boundary(self):
        rows = self.check(SINGLE, SINGLE_LOOP, 7)
        # Interrupts were taken between iterations too, not only after the loop.
        self.assertTrue(any(SINGLE_LOOP <= row["registers"]["b14"] < SINGLE_LOOP + 4 * 7 for row in rows))


if __name__ == "__main__":
    unittest.main()

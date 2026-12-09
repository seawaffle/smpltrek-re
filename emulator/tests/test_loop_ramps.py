"""Counted SPLOOP blocks run a loop's first iterations and its end as well as the middle.

Random loops: interval, length, trip count (from one iteration, so the end can overlap the first iterations),
SPLOOP or SPLOOPD, SPKERNEL delay, masked instructions (first iteration only, with and without delay slots) and
predicates. Runs are cut at random cycles with interrupts requested at random, and the interpreter and the
blocks must leave the same state and memory at every cut.
"""
import random
import shutil
import struct
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from blocks import compile_blocks
from core_demo import BIN, symbols, tools_present
from cpu import CPU

LOOPS = 61
# A masked multiply in the last stage but one lands after every stage has begun, and each iteration reads it.
LATE_MASKED = """    .global loop_60
    .balign 32
loop_60:
    mvc .S2 b5,ilc
    nop 4
    sploop 1
    ldw .D1T1 *a4++[1],a1
    nop 4
    spmask M2
    || mpysp .M2 b8,b8,b9
    || add .S1X a9,b9,a9
    spkernel 2,0
    || stw .D2T1 a9,*b4++[1]
    add .S1 1,a11,a11
    b .S2 b3
    nop 5
"""


def loop(rng, index):
    """Assembly of one loop: its trip count comes in b5, its data pointers in a4 and b4."""
    ii, rows = rng.randint(1, 6), rng.randint(6, 16)
    kind = rng.choice(("sploop", "sploopd"))
    body = [[] for _ in range(rows)]
    used = [set() for _ in range(ii)]   # units of each cycle of the interval: the buffer issues all stages at once

    def put(at, unit, text):
        if unit in used[at % ii]:
            return False
        used[at % ii].add(unit)
        body[at].append(text)
        return True

    load = rng.randrange(0, rows - 5)
    put(load, "D1", "ldw .D1T1 *a4++[1],a1")
    put(rng.randrange(load, rows - 1), "L2", rng.choice(("add .L2 1,b7,b7", "[b0] add .L2 1,b7,b7")))
    put(rng.randrange(0, rows - 1), "S2", "and .S2 1,b7,b0")
    put(load + 5 if load + 5 < rows - 1 else rows - 2, "M1", "mpysp .M1 a1,a6,a2")
    put(rng.randrange(0, rows - 1), "L1", "addsp .L1 a2,a7,a7")
    put(rows - 1, "D2", rng.choice(("stw .D2T1 a7,*b4++[1]", "[b0] stw .D2T1 a2,*b4++[1]")))
    masked = []
    for unit, text in (("S1", "add .S1 1,a9,a9"), ("M2", "mpysp .M2 b8,b8,b9"), ("L1", "mv .L1 a4,a10")):
        at = rng.randrange(0, rows - 1)
        if rng.random() < 0.5 and put(at, unit, text):
            masked.append((at, unit))
    stages = (rows + ii - 1) // ii
    lines = [f"    .global loop_{index}", "    .balign 32", f"loop_{index}:", "    mvk .S2 0,b7"]
    if kind == "sploop":
        lines += ["    mvc .S2 b5,ilc", "    nop 4", f"    sploop {ii}"]
    else:
        lines += [f"    sploopd {ii}", "    || mvc .S2 b5,ilc"]
    for at, ops in enumerate(body):
        mask = ",".join(sorted(unit for where, unit in masked if where == at))
        ops = ([f"spmask {mask}"] if mask else []) + ops
        if at == rows - 1:
            ops = [f"spkernel {rng.randint(0, min(stages, 4))},{rng.randrange(ii)}"] + ops
        lines += ["    " + ("|| " if n else "") + op for n, op in enumerate(ops)] or ["    nop 1"]
    return "\n".join(lines + ["    add .S1 1,a11,a11", "    b .S2 b3", "    nop 5", ""])


@unittest.skipUnless(shutil.which("g++") and tools_present(), "host g++ and DSP binutils required")
class LoopRamps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="smpltrek-loop-ramps-")
        cls.work = Path(cls.temporary.name)
        rng = random.Random(6748)
        (cls.work / "loops.s").write_text('    .section .text,"ax",@progbits\n' + "".join(loop(rng, n) for n in range(LOOPS - 1)) + LATE_MASKED + """
    .global vectors
    .balign 1024
vectors:
    .space 128
    add .L1 1,a12,a12
    b .S2 irp
    nop 5
""")
        cls.elf = cls.work / "loops.elf"
        for command in ([BIN / "tic6x-elf-as", "-march=c674x", "-o", cls.work / "loops.o", cls.work / "loops.s"],
                        [BIN / "tic6x-elf-ld", "-T", HERE / "core/fixtures/fixture.ld", "-o", cls.elf, cls.work / "loops.o"]):
            result = subprocess.run(list(map(str, command)), capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(result.stderr)
        cls.names = symbols(cls.elf)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def start(self, cpu, name, trips, interrupts):
        cpu.reset(self.names[name])
        cpu.write(0x4000, struct.pack("<512f", *(n * 0.375 - 40 for n in range(512))) + bytes(6144))
        for register, value in dict(a4=0x4000, b4=0x5000, b5=trips, a6=0x40400000, a7=0, a9=0, b8=0x3fc00000, b9=0,
                                    a10=0, a11=0, a12=0, b0=1).items():
            cpu.set_register(register, value)
        if interrupts:
            cpu.set_register("istp", self.names["vectors"])
            cpu.set_register("ier", 0x13)
            cpu.set_register("csr", 0x101)

    def observe(self, cpu, name, trips, cuts, requests):
        self.start(cpu, name, trips, bool(requests))
        rows = []
        for index, cut in enumerate(cuts):
            if index in requests:
                cpu.set_register("ifr", 0x10)
            state = cpu.run(cut)
            rows.append((state, cpu.read(0x4000, 8192)))
            if state["status"] != "budget":
                break
        return rows

    def machine(self):
        cpu = CPU(self.work)
        cpu.load_elf(self.elf)
        cpu.map(0x4000, 8192)
        cpu.fast_forward(False)
        return cpu

    def test_random_loops_match_the_interpreter_at_every_cut(self):
        rng = random.Random(99)
        with self.machine() as plain, self.machine() as compiled:
            compiled.blocks(True, heat=True)
            for index in range(LOOPS):
                self.start(compiled, f"loop_{index}", 30, False)
                self.assertEqual(compiled.run(5000)["status"], "returned", index)
            self.assertGreater(compile_blocks(compiled, minimum_heat=1), LOOPS)
            compiled.blocks(True)
            guarded = interrupted = 0
            for index in range(LOOPS):
                name = f"loop_{index}"
                source = compiled.block_source(self.loop_pc(plain, name))
                guarded += bool(source and "guarded cycle 0" in source[0])
                for trips in (1, 2, 3, 4, 7, 25):
                    for style in ("whole", "cut", "interrupts"):
                        cuts = [5000] if style == "whole" else [rng.choice((1, 1, 2, 3, 5, 9, 30)) for _ in range(400)]
                        requests = {n for n in range(400) if rng.random() < 0.15} if style == "interrupts" else set()
                        with self.subTest(name=name, trips=trips, style=style):
                            before = self.observe(plain, name, trips, cuts, requests)
                            after = self.observe(compiled, name, trips, cuts, requests)
                            for step, (a, b) in enumerate(zip(before, after)):
                                self.assertEqual(a, b, f"step {step}")
                            self.assertEqual(before[-1][0]["status"], "returned")
                            interrupted += before[-1][0]["registers"]["a12"]
            self.assertEqual(guarded, LOOPS)
            self.assertGreater(interrupted, 300)
            self.assertGreater(compiled.block_state()["loop_cycles"], 20000)

    def loop_pc(self, cpu, name):
        """The address of the routine's SPLOOP packet."""
        if not hasattr(self, "starts"):
            text = subprocess.run([str(BIN / "tic6x-elf-objdump"), "-d", str(self.elf)], capture_output=True, text=True).stdout
            self.starts = sorted(int(line.split(":")[0], 16) for line in text.splitlines() if "\tsploop" in line)
        return min(pc for pc in self.starts if pc >= self.names[name])


if __name__ == "__main__":
    unittest.main()

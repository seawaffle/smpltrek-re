"""Enaga's CAPACITY app as a speed benchmark: one size, a stretch of guest time, the real-time factor.

    ENAGA_TREE=~/workspace/enaga python3 -B emulator/wasm/enaga_bench.py 10x4 --seconds 2 [--blocks] [--diagnose]

The app (Enaga's tests/apps/capacity) runs TRACKSxVOICES; after two of its measuring windows the stretch is timed.
Enaga sleeps (IDLE) between interrupts and the emulator skips those cycles, so what costs is the active code:
the report gives packets and ns a packet as well as the factor. --blocks compiles hot code first (blocks.py),
--diagnose then also counts what the interpreter still runs and why compiled code was refused, by function.
With SMPLTREK_CALL_TRACE set, the run is recorded for wasm/replay.cpp.
"""
import argparse
import bisect
import collections
import hashlib
import json
import os
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
ENAGA = Path(os.environ.get("ENAGA_TREE", Path.home() / "workspace/enaga"))
os.environ.setdefault("ENAGA_EMULATOR", str(HERE.parent))
sys.path[:0] = [str(ENAGA / "tools"), str(ENAGA / "tests")]

import capacity  # noqa: E402
from emulate import MS  # noqa: E402

CLOCK = 372_000_000


def namer(emu):
    table = sorted(emu.cache_symbols())
    starts = [row[0] for row in table]

    def name(pc):
        index = bisect.bisect_right(starts, pc) - 1
        if index < 0 or (table[index][1] and pc >= table[index][0] + table[index][1]):
            return f"{pc:#010x}"
        return table[index][2]
    return name


def fingerprint(cpu):
    """A hash of what a run leaves: CPU state, the audio sent so far and every mapped region's memory."""
    digest = hashlib.sha256(json.dumps(cpu.state(), sort_keys=True).encode())
    digest.update(cpu.audio_output()[0])
    for region in cpu.regions:
        if "permissions" not in region:
            continue
        address, size = region["address"], region["size"]
        for offset in range(0, size, 1 << 22):
            digest.update(cpu.read(address + offset, min(1 << 22, size - offset)))
    return digest.hexdigest()[:16]


def by_function(rows, name, top=12):
    total = sum(count for _, count in rows) or 1
    functions = collections.Counter()
    for pc, count in rows:
        functions[name(pc)] += count
    return [(function, count, count / total) for function, count in functions.most_common(top)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("size", help="TRACKSxVOICES, as tools/capacity.py takes it")
    parser.add_argument("--seconds", type=float, default=2.0, help="guest seconds timed")
    parser.add_argument("--blocks", action="store_true", help="compile hot code first")
    parser.add_argument("--diagnose", action="store_true", help="with --blocks: what still runs interpreted, and why")
    parser.add_argument("--reference", action="store_true",
                        help="interpreter only, on --blocks' schedule: its fingerprint must equal that run's")
    parser.add_argument("--no-fast-forward", action="store_true", help="turn fast-forward off (it is exact either way)")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    emu, sym = capacity.start(50)
    try:
        if args.no_fast_forward:
            emu.cpu.fast_forward(False)
        tracks, voices = (int(x) for x in args.size.split("x"))
        emu.cpu.write(sym["g_tracks"], tracks.to_bytes(4, "little"))
        emu.cpu.write(sym["g_voices"], voices.to_bytes(4, "little"))
        first = capacity.word(emu, sym["g_windows"])
        while capacity.word(emu, sym["g_windows"]) < first + 2:
            emu.run(50 * MS)
        compiled = 0
        if args.reference:
            emu.run(1000 * MS)  # --blocks' warm-up, interpreted
        elif args.blocks:
            import blocks
            emu.cpu.blocks(True, heat=True)
            for _ in range(2):
                emu.run(500 * MS)
                compiled = blocks.compile_blocks(emu.cpu)
            if args.diagnose:
                emu.cpu.blocks(True, heat=True, interpreted=True)
        b0, r0 = emu.cpu.block_state(), emu.cpu.block_refusals()
        s0, m0 = emu.cpu.state(), emu.cpu.megamodule_sleep()
        control = os.environ.get("PERF_CONTROL")  # perf record -D -1 --control fifo:PATH: profile the timed stretch only
        if control:
            Path(control).write_text("enable\n")
        start = time.perf_counter()
        emu.run(int(args.seconds * 1000) * MS)
        host = time.perf_counter() - start
        if control:
            Path(control).write_text("disable\n")
        s1, m1 = emu.cpu.state(), emu.cpu.megamodule_sleep()
        cycles, packets = s1["cycles"] - s0["cycles"], s1["packets"] - s0["packets"]
        asleep = m1["cycles"] - m0["cycles"]
        report = dict(size=args.size, guest_seconds=cycles / CLOCK, host_seconds=host, realtime=cycles / CLOCK / host,
                      active_cycles=cycles - asleep, packets=packets, ns_per_packet=host * 1e9 / packets,
                      cycles_per_block=capacity.word(emu, sym["g_total"]), blocks=args.blocks)
        if args.blocks:
            b1, r1 = emu.cpu.block_state(), emu.cpu.block_refusals()
            report.update(compiled=compiled, block_entries=b1["entries"] - b0["entries"],
                          block_cycles=b1["block_cycles"] - b0["block_cycles"],
                          loop_cycles=b1["loop_cycles"] - b0["loop_cycles"],
                          branch_loop_cycles=b1["branch_loop_cycles"] - b0["branch_loop_cycles"],
                          refusals={k: r1[k] - r0[k] for k in r1 if r1[k] != r0[k]})
            report["block_share"] = report["block_cycles"] / report["active_cycles"]
        report["fast_forward"] = emu.cpu.fast_forward_state()
        report["fingerprint"] = fingerprint(emu.cpu)
        if args.diagnose:
            name = namer(emu)
            interpreted = emu.cpu.block_interpreted()
            report["interpreted_packets"] = sum(count for _, count in interpreted)
            report["interpreted_by_function"] = by_function(interpreted, name)
            report["refused_at"] = [(name(pc), f"{pc:#010x}", reason, count) for pc, reason, count in emu.cpu.block_refused_at()[:30]]
            report["interpreted_top"] = [(name(pc), f"{pc:#010x}", count) for pc, count in interpreted[:40]]
            loops = emu.cpu.block_interpreted(loops=True)
            report["interpreted_loop_cycles"] = sum(count for _, count in loops)
            report["interpreted_loops"] = [(name(pc), f"{pc:#010x}", count) for pc, count in loops[:12]]
            refused = collections.Counter()
            for pc, heat in emu.cpu.block_hot():
                why = emu.cpu.block_refusal(pc)
                if why:
                    refused[(name(pc), why.split(" at ")[0][:80])] += heat
            report["not_compiled"] = [(f, why, heat) for (f, why), heat in refused.most_common(12)]
    finally:
        emu.close()
    print(json.dumps(report, indent=1))
    if args.json:
        args.json.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()

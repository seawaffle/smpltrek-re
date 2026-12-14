#!/usr/bin/env python3
"""Sum the data cache model's counts (cpu.cache_model_stats(), core/cache.h) by function.

    import cache_report
    table = cache_report.symbols("app.elf", "tools/tic6x/bin/tic6x-elf-nm")
    print(cache_report.text(cpu.cache_model_stats(), table, per=frames, unit="frame"))

The model counts by the address of the fetch packet a load or store was issued from, so a function here is the
one whose code made the access, inlined callees included.
"""
import bisect
import subprocess

from cpu import CPU


def symbols(elf, nm, prefix=""):
    """[(address, size, name)] for the code symbols of an ELF, sorted by address. Compiler-local labels are left out."""
    out = subprocess.run([str(nm), "-S", "--defined-only", "-C", str(elf)], capture_output=True, text=True, check=True)
    rows = []
    for line in out.stdout.splitlines():
        if "$C$" in line or " $" in line:
            continue
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[2].lower() == "t":
            rows.append((int(parts[0], 16), int(parts[1], 16), prefix + parts[3]))
        elif len(parts) == 3 and parts[1].lower() == "t":
            rows.append((int(parts[0], 16), 0, prefix + parts[2]))
    return sorted(rows)


def by_function(rows, table, interrupt=None):
    """{name: counts} from the model's rows; a PC outside every symbol is named by its address. With `interrupt`,
    only what ran in that CPU interrupt (0: outside any)."""
    table = sorted(table)
    starts = [row[0] for row in table]
    found = {}
    for row in rows:
        if interrupt is not None and row["interrupt"] != interrupt:
            continue
        index = bisect.bisect_right(starts, row["pc"]) - 1
        if index < 0 or (table[index][1] and row["pc"] >= table[index][0] + table[index][1]):
            name = f'?{row["pc"]:#010x}'
        else:
            name = table[index][2]
        counts = found.setdefault(name, dict.fromkeys(CPU.CACHE_COUNTS, 0))
        for key in CPU.CACHE_COUNTS:
            counts[key] += row[key]
    return found


def totals(rows, interrupt=None):
    """The counts summed over the rows, or over those of one CPU interrupt."""
    return {name: sum(row[name] for row in rows if interrupt is None or row["interrupt"] == interrupt) for name in CPU.CACHE_COUNTS}


# What a miss costs in CPU cycles, measured on a SmplTrek by Enaga's unit sessions 17, 20 and 21 (2026-12-05 to
# 2026-12-07; session 17's `readings cache`, then tests/apps/memcost; TSCL, the least of several runs). Each cost is
# the unit's figure less the same loop's cycles in this emulator, which charges no miss: memcost run here reads
# 5.0 a dependent load, 1.4 an independent one, 1.0 a word store, 1.2 a store a line.
# Sessions 19 to 25 ran with Windows holding the unit's USB audio open (17 and 26 did not): two USB
# interrupts every 125 us, which lengthen any timed run over about 43,000 cycles by about 2,850, however often it repeats.
# The DDR and program-cache figures of those sessions are 6 to 8% too high for that, so the costs here are
# session 17's and 26's, and the older figures stay below only as a record.
# Session 22 repeated the DDR figures (147.0, 151.7, 159.1; a writeback 66.7) and the dependent L1D miss (13.0,
# in a layout three lines a set) and timed stores a line to lines L2 holds, in bursts: 2.2 more a store over 16,
# 4.5 over 256, 4.6 over 1,024, against 0.2 for stores that hit L1D.
#   a load that misses L1D, served by L2 (dependent)     18.0 (s17, s21)           -> 13 more
#     the same, eight in flight                           8.1 (s21)                -> 6.7 more: L2 hits overlap
#   a load that misses L2, served by DDR (dependent)    143.1 (s17), 143.4 (s26) -> 138 more (152.5, 151.5: s20, s21)
#     the same, independent                             143.0 (s26)              -> 142 more: L2 misses don't overlap
#   the same, replacing a written L2 line               200.8 (s17), 200.6 (s26) -> a writeback is 58 more (210: s20, s21)
#   a store that misses L1D, hitting L2 (word stores)     6.3 (s21)                -> 5.3 more
#   a store missing both, replacing a clean line        160.9, 161.1 (s20, s21)  -> 160 more
#   stores missing both, three in four replacing a written line   187.1 (s17)
# l1d_load_miss is the dependent figure (13), so streaming loads are charged up to twice what they cost. The L2
# store miss is charged 129 plus a writeback's 58, session 17's sustained 187, because with 160 plus 58 the rings
# app (a store miss replacing a written line on every ring write) comes out 3.8 points above the unit, while 129
# brings it within 0.6: a store's writeback seems to overlap the store. A clean replacement is charged 31 too little.
# The program cache (L1P), sessions 23 to 26: code that misses L1P costs nothing while the misses run in sequence
# (48 KiB of straight-line code; small functions one after another called cold). Calls into functions that conflict
# in L1P, so that every call misses it out of sequence (one l1p_branch_misses each here), cost session 26 16.2, 17.6
# and 17.1 cycles a call more than packed ones for functions of 2, 4 and 8 fetch packets -> 17 each, whatever the
# function's length (23 before session 26, from runs USB audio lengthened). 16 copies of a function sharing one L2
# set (every call missing L2) against the same 16 in different sets: 296.7 a call more (s26; 310.8 in s25) -> 297 for
# a code fetch out of sequence that misses L2, on top of the 17.
# Misses of L1P in sequence, session 28 (2026-12-11; memcost's `wide` code of 1, 2, 4 and 8 instructions a cycle):
# with L2 holding the code a fetch packet takes 8.0, 6.0, 6.0 and 6.0 cycles, against 8.0, 4.0, 2.0 and 1.1 from L1P.
# That is the manual's rule (SPRUFK5A 2.7.2, Table 2-13: no packet in less than 6 cycles), the model's
# `l1p_sequence_stalls` (core/cache.h) -> 1 a stall. With L2 lacking the code too it takes 40.8 cycles a packet at
# every density, 163 a 128-byte line: 131 a line more than the stalls for code of one instruction a cycle, 139 for
# denser code -> 135 for a code fetch in sequence that misses L2 (l1p_l2_misses less l1p_l2_branch_misses).
# Two accesses of a packet in one L1D bank cost a cycle (SPRUFK5A 3.3.6.1; Enaga's BENCH, session 26: the saturator
# and compressor come out exactly).
# The cache controller's block operations on L2 (L2WWC, L2WIWC, L2IWC), which take no time here. Enaga's dmacost,
# sessions 28 and 29 (2026-12-11, -13): an invalidate takes 214 cycles a KiB at 128 KiB and at 1 MiB, cached or not
# -> 0.84 a word of the range; a writeback of data just written 1,449 a KiB at 128 KiB (1,483 at 16 KiB, and 524 at
# 1 MiB, of which L2 holds a quarter) -> 154 more for each 128 bytes written back. An operation on 1 KiB took 132
# (invalidate) and 600 (writeback) more than that: a cost for each operation that is not charged, not being told
# apart from the test's own misses. The global operations and L1D's own are not timed and not charged.
UNIT_COSTS = dict(l1d_load_miss=13, l1d_store_miss=5.3, l2_load_miss=138, l2_store_miss=129, l2_writeback=58,
                  l1p_branch_miss=17, l1p_l2_branch_miss=297, bank_conflict=1, l1p_sequence_stall=1, l1p_l2_sequence_miss=135,
                  block_op_word=0.84, block_op_writeback=154)
ASSUMED_COSTS = UNIT_COSTS   # the name before the costs were measured
# What a load reported by a unit has that these costs don't: USB audio. While a computer has the unit's USB audio
# open, the unit's own counters put Enaga's USB handlers at 3.1 to 4.1% of the CPU (sessions 19 to 25). Enaga's CAPACITY
# (session 20, USB audio open) measures 2.3 to 4.5% above this estimate at its seven sizes. Until 2026-12-10 a
# fitted 0.36 cycles a store (FITTED_COSTS) stood in for that; it is gone.
# The write buffer the cache model simulates (core/cache.h: 7 entries, one drained every 6 cycles, fitted to the
# session 22 bursts) charged instead of the flat L1D store miss. Not the default: on CAPACITY it comes out 7.7 to
# 12.9% below the unit (the flat cost: 5.2 to 6.5%, at the costs of 2026-12-07), because stores scattered among other work, which never fill
# the buffer, still cost the unit about as much as a burst. It does better on the rings app's scattered layout.
BUFFER_COSTS = dict(UNIT_COSTS, l1d_store_miss=0, write_buffer_stall=1)
MANUAL_COSTS = UNIT_COSTS   # the name the stalls of L1P misses in sequence were charged under before session 28 timed them


def estimate(counts, costs=UNIT_COSTS):
    """Cycles the misses in `counts` (a row, a function's counts or totals()) would add on the chip, at `costs` a
    miss. The emulator charges none of it: add this to a load it reports to estimate the unit's. An L2 miss is
    also an L1D miss in the counts, and is charged only as the L2 miss. An optional `store` cost is charged for
    every store, `write_buffer_stall` for each cycle of `write_buffer_stalls`
    (BUFFER_COSTS), `l1p_branch_miss`, `l1p_l2_miss` and `l1p_l2_branch_miss` for the program cache's counts, and
    `bank_conflict` for L1D's, `l1p_sequence_stall` for each cycle of `l1p_sequence_stalls`, and
    `l1p_l2_sequence_miss` for each of `l1p_l2_misses` that is not one of `l1p_l2_branch_misses`, `block_op_word`
    for each of `block_op_words` and `block_op_writeback` for each of `block_op_writebacks`."""
    l2_loads, l2_stores = counts["l2_load_misses"], counts["l2_store_misses"]
    return ((counts["l1d_load_misses"] - l2_loads) * costs["l1d_load_miss"] +
            (counts["l1d_store_misses"] - l2_stores) * costs["l1d_store_miss"] +
            l2_loads * costs["l2_load_miss"] + l2_stores * costs["l2_store_miss"] + counts["l2_writebacks"] * costs["l2_writeback"] +
            counts["stores"] * costs.get("store", 0) +
            counts.get("write_buffer_stalls", 0) * costs.get("write_buffer_stall", 0) +
            counts.get("l1p_branch_misses", 0) * costs.get("l1p_branch_miss", 0) +
            counts.get("l1p_l2_misses", 0) * costs.get("l1p_l2_miss", 0) +
            counts.get("l1p_l2_branch_misses", 0) * costs.get("l1p_l2_branch_miss", 0) +
            counts.get("bank_conflicts", 0) * costs.get("bank_conflict", 0) +
            counts.get("l1p_sequence_stalls", 0) * costs.get("l1p_sequence_stall", 0) +
            (counts.get("l1p_l2_misses", 0) - counts.get("l1p_l2_branch_misses", 0)) * costs.get("l1p_l2_sequence_miss", 0) +
            counts.get("block_op_words", 0) * costs.get("block_op_word", 0) +
            counts.get("block_op_writebacks", 0) * costs.get("block_op_writeback", 0))


def text(stats, table, per=1.0, unit="", top=25, interrupt=None, costs=None):
    """A table of the functions with the most L2 misses, each count divided by `per` (frames, blocks, ...). With
    `interrupt`, only what ran in that CPU interrupt. With `costs` (UNIT_COSTS, say), a column of the cycles
    the misses would add."""
    functions = by_function(stats["rows"], table, interrupt)
    order = sorted(functions, key=lambda name: -(functions[name]["l2_load_misses"] + functions[name]["l2_store_misses"]))
    columns = (("L2 miss", ("l2_load_misses", "l2_store_misses")), ("L2 load", ("l2_load_misses",)),
               ("L2 store", ("l2_store_misses",)), ("L2 wback", ("l2_writebacks",)),
               ("L1D miss", ("l1d_load_misses", "l1d_store_misses")), ("access", ("loads", "stores")))
    def line(name, counts):
        return ("".join(f"{sum(counts[key] for key in keys) / per:10.3f}" for _, keys in columns) +
                (f"{estimate(counts, costs) / per:10.1f}" if costs else "") + "  " + name)
    head = "".join(f"{title:>10}" for title, _ in columns) + (f'{"cycles":>10}' if costs else "") + (f"  per {unit}" if unit else "")
    where = "" if interrupt is None else f", in CPU interrupt {interrupt}" if interrupt else ", outside any interrupt"
    lines = [f'L1D {stats["l1d_bytes"] // 1024} KiB, L2 {stats["l2_bytes"] // 1024} KiB{where}' +
             (f'; cycles at costs {costs}' if costs else ""), head, line("TOTAL", totals(stats["rows"], interrupt))]
    return "\n".join(lines + [line(name, functions[name]) for name in order[:top]])

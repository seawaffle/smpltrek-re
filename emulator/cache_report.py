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


# What a miss costs in CPU cycles, measured on a SmplTrek (Enaga's unit session 17, 2026-12-05, `readings cache`:
# dependent loads in cacheable DDR with interrupts off, timed with TSCL):
#   a load that hits L1D                      5.0 cycles (the baseline: the emulator already charges it)
#   a load that misses L1D, served by L2     18.0        -> 13 more
#   a load that misses L2, served by DDR    143.1        -> 138 more
#   the same, replacing a written L2 line   200.8        -> a writeback is 58 more
#   stores, one a line, missing both        187.1 each over 1 MiB -> 129 for the store's own miss, taking every
#                                                        store as replacing a written line
# Unit session 20 (2026-12-07, Enaga's tests/apps/memcost, pointer chases, the least of 7 runs, interrupts on):
#   a load that hits L1D 5.1; a load that misses L2 152.5 (147 more); with a written line replaced 210.3 (58 more,
#   as before); a store to a line in neither cache 160.9 a store, in a run that found L2 holding only clean lines.
#   Read again, session 17's store run replaced written lines on 6,144 of its 8,192 stores (the first 2,048
#   replaced clean ones), so its own miss is about 144 (187.1 less 3/4 of 58). The isolated tests put an L2 store miss at 140 to 160;
#   129 is kept because Enaga's rings app (8 L2 store misses a frame among other work) matches the unit with it.
# Not measured: a store that misses L1D and hits L2. UNIT_COSTS charges it nothing.
UNIT_COSTS = dict(l1d_load_miss=13, l1d_store_miss=0, l2_load_miss=138, l2_store_miss=129, l2_writeback=58)
ASSUMED_COSTS = UNIT_COSTS   # the name before the costs were measured
# Fitted, not measured: the unit's costs plus 5.5 cycles a store that misses L1D and hits L2 and 0.5 a store of
# any kind, the least-squares fit of what UNIT_COSTS leaves unexplained in Enaga's CAPACITY workload at seven sizes
# (unit session 20 against this emulator: residual 24,000 to 48,000 cycles a block; with these costs every size is
# within 1.3% of the unit). Checked on what the fit did not use: CAPACITY's reverb (its send part, 6,238 here,
# 18,451 on the unit) comes to 17,456 with these costs and 9,654 with UNIT_COSTS; the rings app's two layouts
# come to 35.9% and 3.9% of the CPU against the unit's 36.2% and 2.8%.
FITTED_COSTS = dict(UNIT_COSTS, l1d_store_miss=5.5, store=0.5)


def estimate(counts, costs=UNIT_COSTS):
    """Cycles the misses in `counts` (a row, a function's counts or totals()) would add on the chip, at `costs` a
    miss. The emulator charges none of it: add this to a load it reports to estimate the unit's. An L2 miss is
    also an L1D miss in the counts, and is charged only as the L2 miss. An optional `store` cost is charged for
    every store (FITTED_COSTS has one)."""
    l2_loads, l2_stores = counts["l2_load_misses"], counts["l2_store_misses"]
    return ((counts["l1d_load_misses"] - l2_loads) * costs["l1d_load_miss"] +
            (counts["l1d_store_misses"] - l2_stores) * costs["l1d_store_miss"] +
            l2_loads * costs["l2_load_miss"] + l2_stores * costs["l2_store_miss"] + counts["l2_writebacks"] * costs["l2_writeback"] +
            counts["stores"] * costs.get("store", 0))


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

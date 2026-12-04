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


# What a miss costs in CPU cycles. NOT MEASURED. The one figure behind these: STRATA's HALL reverb added about 40
# points of load on a unit (one report, 2026-12-01), and for that case this model counts 7.84 more L2 misses and
# 7.97 more L2 writebacks a frame, 15.8 trips to DDR. 40 points of a 7,750-cycle frame is 3,100 cycles, so about
# 196 cycles a trip. An L1D miss served by L2 is a guess; the unit readings in the emulator README's
# "Data cache model" will replace all three.
ASSUMED_COSTS = dict(l1d_miss=10, l2_miss=196, l2_writeback=196)


def estimate(counts, costs=ASSUMED_COSTS):
    """Cycles the misses in `counts` (a row, a function's counts or totals()) would add on the chip, at `costs` a
    miss. The emulator charges none of it: add this to a load it reports to estimate the unit's."""
    return ((counts["l1d_load_misses"] + counts["l1d_store_misses"]) * costs["l1d_miss"] +
            (counts["l2_load_misses"] + counts["l2_store_misses"]) * costs["l2_miss"] +
            counts["l2_writebacks"] * costs["l2_writeback"])


def text(stats, table, per=1.0, unit="", top=25, interrupt=None, costs=None):
    """A table of the functions with the most L2 misses, each count divided by `per` (frames, blocks, ...). With
    `interrupt`, only what ran in that CPU interrupt. With `costs` (ASSUMED_COSTS, say), a column of the cycles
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
             (f'; cycles at assumed costs {costs}' if costs else ""), head, line("TOTAL", totals(stats["rows"], interrupt))]
    return "\n".join(lines + [line(name, functions[name]) for name in order[:top]])

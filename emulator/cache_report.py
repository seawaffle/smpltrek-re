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


def by_function(rows, table):
    """{name: counts} from the model's rows; a PC outside every symbol is named by its address."""
    table = sorted(table)
    starts = [row[0] for row in table]
    found = {}
    for row in rows:
        index = bisect.bisect_right(starts, row["pc"]) - 1
        if index < 0 or (table[index][1] and row["pc"] >= table[index][0] + table[index][1]):
            name = f'?{row["pc"]:#010x}'
        else:
            name = table[index][2]
        counts = found.setdefault(name, dict.fromkeys(CPU.CACHE_COUNTS, 0))
        for key in CPU.CACHE_COUNTS:
            counts[key] += row[key]
    return found


def text(stats, table, per=1.0, unit="", top=25):
    """A table of the functions with the most L2 misses, each count divided by `per` (frames, blocks, ...)."""
    functions = by_function(stats["rows"], table)
    order = sorted(functions, key=lambda name: -(functions[name]["l2_load_misses"] + functions[name]["l2_store_misses"]))
    columns = (("L2 miss", ("l2_load_misses", "l2_store_misses")), ("L2 load", ("l2_load_misses",)),
               ("L2 store", ("l2_store_misses",)), ("L2 wback", ("l2_writebacks",)),
               ("L1D miss", ("l1d_load_misses", "l1d_store_misses")), ("access", ("loads", "stores")))
    def line(name, counts):
        return "".join(f"{sum(counts[key] for key in keys) / per:10.3f}" for _, keys in columns) + "  " + name
    head = "".join(f"{title:>10}" for title, _ in columns) + (f"  per {unit}" if unit else "")
    lines = [f'L1D {stats["l1d_bytes"] // 1024} KiB, L2 {stats["l2_bytes"] // 1024} KiB', head, line("TOTAL", stats["total"])]
    return "\n".join(lines + [line(name, functions[name]) for name in order[:top]])

#!/usr/bin/env python3
"""liven_dump.py -- Bass&Beats 1.1.27 with its EXPT pointed at the flash a backup leaves out; offline only.

The app's own export sends flash 0xA56000-0x1000000. The rest, the bootloader, the installed system and the factory
PRESET image, is in no file. Two builds change only where the export reads:

    LOW   flash 0x000000-0x5AA000
    HIGH  flash 0x4AC000-0xA56000     (the overlap with LOW checks one against the other)

    python3 -B tools/liven_dump.py build OUTDIR
    python3 -B tools/liven_dump.py check OUTDIR/DUMP_LOW.recipe.json
    python3 -B tools/liven_dump.py join LOW_CAPTURE.syx HIGH_CAPTURE.syx OUT.bin

The edits, five instructions, the splash and both CRCs (listed in the recipe with old and new bytes):
- the export's flash address (0xC13E3474, 0xC13E3480);
- the transfer kind, 6 -> 15, in the begin message and the end CRC (0xC13E34A4, 0xC13E34AC; the CRC is then plain). A dump is NOT a backup:
  a stock app's IMPT takes only kind 6, and liven_midi.py and liven_backup.py refuse kind 15;
- IMPT's OK runs the export instead (0xC13E3842), so this build cannot overwrite the unit's data from a backup;
- the splash, L.BNB -> D.BNB (LOW) or H.BNB (HIGH), to show which build is installed.

NOT RUN ON A UNIT. Installing one is the same step as the plan's W1 (a modified file is executed): only after LB1 has
passed, and with the official 1.1.27 ready to put back. Captures and the joined image hold Sonicware's code: keep them
out of the repository.
"""
import argparse
import json
from pathlib import Path
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import liven_probes as probes  # noqa: E402
from liven_probes import digest, require  # noqa: E402
import sonicware_integrity as integrity  # noqa: E402

FORMAT, KIND, LENGTH, TOP = "liven-dump/1", 15, 0x5AA000, 0xA56000
BUILDS = {"LOW": (0x000000, b"D.BNB\0"), "HIGH": (TOP - LENGTH, b"H.BNB\0")}


def mv_constant(word, value):
    """An `mvk .S` / `mvkh .S` word with another 16-bit constant (bits 22-7)."""
    return word & ~(0xFFFF << 7) | (value & 0xFFFF) << 7


def patches(build):
    base, splash = BUILDS[build]
    w = lambda value: struct.pack("<I", value)          # noqa: E731
    return [
        (0xC13E3474, w(0x0230002A), w(mv_constant(0x0230002A, base)), "export address, low half"),
        (0xC13E3480, w(0x020052EA), w(mv_constant(0x020052EA, base >> 16)), "export address, high half"),
        (0xC13E34A4, w(0x0218A358), w(0x0218A358 & ~(31 << 18) | KIND << 18), "kind for the CRC constant, 6 -> 15 (none)"),
        (0xC13E34AC, w(0x0418A35A), w(0x0418A35A & ~(31 << 18) | KIND << 18), "kind in the begin message, 6 -> 15"),
        (0xC13E3842, struct.pack("<H", 0xCE5B), struct.pack("<H", 0xC21B), "IMPT's OK calls the export"),
        (probes.SPLASH_ADDRESS, probes.SPLASH_OLD, splash, "splash"),
    ]


def build_file(build):
    source = integrity.unwrap_sysex(probes.read_source("bnb"))
    c = bytearray(source)
    edits = []
    for address, old, new, reason in patches(build):
        at = probes.file_offset(source, address, len(old))
        require(bytes(c[at:at + len(old)]) == old, f"{address:#x}: not the expected code")
        c[at:at + len(new)] = new
        edits.append({"address": f"{address:#x}", "offset": at, "old_hex": old.hex(), "new_hex": new.hex(), "reason": reason})
    sealed = probes.reseal(bytes(c))
    mmtd, _ = probes.mmtd_layout(source)
    for at, reason in ((8, "outer cmtd CRC"), (mmtd.offset + 8, "inner mmtd CRC")):
        edits.append({"offset": at, "old_hex": source[at:at + 4].hex(), "new_hex": sealed[at:at + 4].hex(), "reason": reason})
    covered = {i for e in edits for i in range(e["offset"], e["offset"] + len(e["old_hex"]) // 2)}
    require(len(sealed) == len(source) and all(i in covered for i in range(len(source)) if source[i] != sealed[i]),
            "a byte outside the listed edits changed")
    syx = integrity.wrap_sysex(sealed, probes.BNB_DEVICE)
    base = BUILDS[build][0]
    return syx, {
        "format": FORMAT, "build": build, "name": f"DUMP_{build}",
        "exports": f"flash {base:#08x}-{base + LENGTH:#08x}, kind {KIND}", "status": "NOT RUN ON A UNIT; after LB1 only",
        "source": dict(probes.SOURCES["bnb"]), "device": probes.BNB_DEVICE, "edits": edits,
        "output": {"sha256": digest(syx), "length": len(syx)}}


def parse_dump(raw):
    """The data of a complete, CRC-checked kind-15 capture."""
    messages = [m + b"\xf7" for m in bytes(b for b in raw if b < 0xF8).split(b"\xf7")[:-1]]
    header = bytes.fromhex("f00048040000") + bytes([probes.BNB_DEVICE, 0x60])
    require(len(messages) > 2 and all(m.startswith(header) for m in messages), "not a Bass&Beats transfer")
    require([m[8] for m in messages] == [1] + [2] * (len(messages) - 2) + [3], "incomplete or out of order transfer")
    payloads = [bytes(integrity.unpack7(m[9:-1])) for m in messages]
    kind, length = struct.unpack("<II", payloads[0][:8])
    require((kind, length) == (KIND, LENGTH), f"kind {kind}, {length:#x} bytes: not a dump")
    data = b"".join(payloads[1:-1])
    require(len(data) == length, f"received {len(data):#x} bytes")
    # kind_magic (0xC13F87CC) gives -1 for every kind above 6, and the app then leaves the seed out
    require(struct.unpack("<I", payloads[-1][:4])[0] == zlib.crc32(data), "end CRC does not verify")
    return data


def join(low, high):
    at = BUILDS["HIGH"][0]
    require(low[at:] == high[:LENGTH - at], "the two dumps differ where they overlap")
    return low + high[LENGTH - at:]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("build"); sub.add_argument("outdir", type=Path)
    sub = commands.add_parser("check"); sub.add_argument("recipes", nargs="+", type=Path)
    sub = commands.add_parser("join")
    for name in ("low", "high", "out"):
        sub.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            args.outdir.mkdir(parents=True, exist_ok=True)
            for build in BUILDS:
                syx, recipe = build_file(build)
                paths = [args.outdir / f"{recipe['name']}{end}" for end in (".syx", ".recipe.json")]
                require(not any(p.exists() for p in paths), f"{paths[0]} or its recipe already exists")
                paths[0].write_bytes(syx)
                paths[1].write_text(json.dumps(recipe, indent=2) + "\n")
                print(f"{paths[0].name}  {recipe['exports']}  SHA-256 {recipe['output']['sha256']}")
        elif args.command == "check":
            for path in args.recipes:
                recipe = json.loads(path.read_text())
                require(recipe.get("build") in BUILDS, "not a liven-dump recipe")
                syx, expected = build_file(recipe["build"])
                require(recipe == expected, "recipe differs from a fresh build")
                require(path.with_name(recipe["name"] + ".syx").read_bytes() == syx, "file differs from a fresh build")
                print(f"OK  {path.name}")
        else:
            data = join(parse_dump(args.low.read_bytes()), parse_dump(args.high.read_bytes()))
            with args.out.open("xb") as out:
                out.write(data)
            print(f"{args.out}: flash 0x000000-{len(data):#08x}, SHA-256 {digest(data)}")
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""liven_backup.py -- check, extract and compare Liven backups (EXPT captures); offline only.

A Liven backup is sent by the unit as SysEx in the update's framing (docs/15-liven.md section E):

    F0 00 48 04 00 00 <device> 60 <command> <7-bit packed payload> F7

    command 1  begin : u32 kind, u32 total length (8 raw bytes)
    command 2  data  : up to 210 raw bytes, in order
    command 3  end   : u32 CRC

The CRC is zlib's CRC-32 over the data, started from the CRC-32 of the kind's 4-byte constant
(kind_magic), or a plain CRC-32 for kinds without a constant (magic None; Sonicware's Ambient NOISE backup,
kind 3, and every content-import file they publish, docs/15-liven.md H.3). For the Bass&Beats 1.1.27 (device 4, kind 6) the constant is 0x6BF095E0 and the length
0x5AA000 (5,939,200 bytes): both read from the image (kind_magic 0xC13F87CC, jump table 0xC14AFC2C,
case 0xC13F87F0; kind length 0xC13F8BEC, table 0xC14AFC10, case 0xC13F8C1A). Framed, that is exactly the
7,070,513 bytes the manual states. The CRC convention (constant stored little-endian, seed 0, zlib's
inversion) is the 8bit warps 3.0.76 receiver's (0xC052A164); Sonicware's 8bit drum-sound files (kind 1,
constant 0xA9D34B2B) match it, but no Bass&Beats kind-6 capture has checked it yet, so `check` also tries the
obvious alternatives and names the one that matches, if the primary one fails.

Captures may start with the unterminated tail of an earlier message (Sonicware's published Ambient NOISE
backup does): parsing resynchronises on each F0 and reports the bytes it dropped.

The raw data is flash 0xA56000..0x1000000: the export path reads 0x5AA000 bytes from flash 0xA56000 and then
takes the kind constant (read: 0xC13E3474-0xC13E34A0, read request 0xC13DB2E0, then kind_magic). `diff` prints
both the offset in the backup and that flash address.

Usage (--product bnb by default, or ambient-noise):
    python3 -B tools/liven_backup.py check CAPTURE.syx [CAPTURE2.syx ...]
    python3 -B tools/liven_backup.py extract CAPTURE.syx OUT.bin
    python3 -B tools/liven_backup.py diff A.syx|A.bin B.syx|B.bin

Exit codes: 0 = all good / identical, 1 = check failed / backups differ, 2 = error.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sonicware_integrity import SYSEX_HEADER, pack7, unpack7  # noqa: E402

CATEGORY = 0x60
SECTOR = 0x1000

PRODUCTS = {
    "bnb": {
        "label": "Liven Bass&Beats 1.1.27",
        "device": 4,
        "kind": 6,
        "magic": 0x6BF095E0,
        "length": 0x5AA000,
        "flash_base": 0xA56000,   # read: export reads 0x5AA000 bytes from here (0xC13E3474)
        # docs/15-liven.md C.6.1; extents of the first region and the meaning of every region are not read.
        "regions": [
            (0xA56000, 0xA57000, "0xA56000 region (helper 0xC13BC570)"),
            (0xA57000, 0xE57000, "0xA57000 (built, not traced)"),
            (0xE57000, 0xE77000, "0xE57000 16 KiB entries"),
            (0xE77000, 0xE7F000, "0xE77000 4 KiB entries"),
            (0xE7F000, 0xFFF000, "0xE7F000 128 x 12 KiB (patterns?)"),
            (0xFFF000, 0x1000000, "0xFFF000 4 KiB"),
        ],
    },
    "ambient-noise": {
        "label": "Liven Ambient 1.5.45 NOISE backup",
        "device": 13,
        "kind": 3,
        "magic": None,            # plain CRC-32: Sonicware's published NOISE backup (H.3)
        "length": 0x97E000,       # read: kind-length case 0xC1697B8C
        "flash_base": 0x682000,   # read: BackupHandler +24 == 2 (0xC167BED0-0xC167BEF0)
        "regions": [
            (0x682000, 0x684000, "NOISE table (16-byte entries) and header block"),
            (0x684000, 0x1000000, "NOISE slots, 512000 bytes each"),
        ],
    },
}


class BackupError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BackupError(message)


def backup_crc(data, magic, magic_order="<"):
    if magic is None:
        return zlib.crc32(data)
    return zlib.crc32(data, zlib.crc32(struct.pack(magic_order + "I", magic)))


def parse_capture(raw, product):
    """Return dict(kind, length, data, crc_stored, realtime_dropped) from a captured EXPT .syx."""
    p = PRODUCTS[product]
    realtime = sum(raw.count(bytes([b])) for b in range(0xF8, 0x100))
    if realtime:   # MIDI real-time bytes (clock, active sensing) may be interleaved by a capture tool
        raw = bytes(b for b in raw if b < 0xF8)
    chunks = raw.split(b"\xf7")
    require(chunks and chunks.pop() == b"", "capture does not end with F7 (truncated?)")
    messages, dropped = [], 0
    for index, chunk in enumerate(chunks):   # resynchronise: a message runs from its last F0 to the F7
        start = chunk.rfind(b"\xf0")
        require(start >= 0, f"bytes outside any SysEx message before message {index}")
        dropped += start
        messages.append(chunk[start:])
    require(len(messages) >= 3, f"only {len(messages)} SysEx messages; a backup has begin, data and end")
    head = SYSEX_HEADER + bytes([p["device"], CATEGORY])
    commands, payloads = [], []
    for index, message in enumerate(messages):
        require(message[:8] == head and len(message) >= 9,
                f"message {index} is not a {p['label']} backup message (header {message[:9].hex(' ')})")
        commands.append(message[8])
        payloads.append(unpack7(message[9:]))
    require(commands[0] == 1 and commands[-1] == 3 and set(commands[1:-1]) == {2},
            f"command sequence is not begin, data..., end (got {commands[0]}, ..., {commands[-1]})")
    require(len(payloads[0]) == 8, f"begin payload is {len(payloads[0])} bytes, not 8")
    require(len(payloads[-1]) == 4, f"end payload is {len(payloads[-1])} bytes, not 4")
    require(all(len(x) <= 210 for x in payloads[1:-1]), "a data message holds more than 210 bytes")
    kind, length = struct.unpack("<II", payloads[0])
    data = b"".join(payloads[1:-1])
    return {"kind": kind, "length": length, "data": data, "crc_stored": struct.unpack("<I", payloads[-1])[0],
            "crc_stored_be": struct.unpack(">I", payloads[-1])[0], "realtime_dropped": realtime,
            "messages": len(messages), "framed_size": len(raw) - dropped, "dropped": dropped}


def check(raw, product):
    """Return (ok, lines, parsed). Never raises for a well-framed capture with wrong contents."""
    p = PRODUCTS[product]
    c = parse_capture(raw, product)
    lines = [f"capture : {len(raw):,} bytes, {c['messages']} messages, SHA-256 {hashlib.sha256(raw).hexdigest()}"]
    if c["realtime_dropped"]:
        lines.append(f"note    : {c['realtime_dropped']} MIDI real-time bytes removed before parsing")
    if c["dropped"]:
        lines.append(f"note    : {c['dropped']} bytes of unterminated message(s) skipped (resynchronised on F0)")
    ok = True

    def item(good, text):
        nonlocal ok
        ok = ok and bool(good)
        lines.append(f"{'OK  ' if good else 'FAIL'}    {text}")

    item(c["kind"] == p["kind"], f"kind {c['kind']} (expected {p['kind']})")
    item(c["length"] == p["length"], f"declared length {c['length']:#x} (expected {p['length']:#x})")
    item(len(c["data"]) == c["length"], f"received {len(c['data']):#x} data bytes")
    expected_size = len(build_capture(bytes(p["length"]), product))
    item(c["framed_size"] == expected_size, f"framed size {c['framed_size']:,} (expected {expected_size:,})")
    primary = backup_crc(c["data"], p["magic"])
    good = primary == c["crc_stored"]
    rule = "plain CRC-32" if p["magic"] is None else f"kind-{p['kind']} constant {p['magic']:#010x}"
    item(good, f"end CRC {c['crc_stored']:08x}, computed {primary:08x} ({rule})")
    if not good:
        alternatives = {"CRC sent big-endian": primary == c["crc_stored_be"]}
        if p["magic"] is not None:
            alternatives.update({
                "constant stored big-endian": backup_crc(c["data"], p["magic"], ">") == c["crc_stored"],
                "plain CRC-32, no constant": zlib.crc32(c["data"]) == c["crc_stored"],
                "seeded with the constant as the zlib start value":
                    zlib.crc32(c["data"], p["magic"]) == c["crc_stored"],
            })
        hits = [name for name, hit in alternatives.items() if hit]
        lines.append("        alternative conventions matching: " + (", ".join(hits) if hits else "none")
                     + ("  <- update backup_crc() before trusting this tool" if hits else ""))
    lines.append(f"data    : SHA-256 {hashlib.sha256(c['data']).hexdigest()}")
    return ok, lines, c


def build_capture(data, product, kind=None):
    """Frame raw backup data the way the unit sends it (used for tests and size checks; not a restore tool:
    IMPT takes the captured file unchanged)."""
    p = PRODUCTS[product]
    kind = p["kind"] if kind is None else kind
    head = SYSEX_HEADER + bytes([p["device"], CATEGORY])
    parts = [head + b"\x01" + pack7(struct.pack("<II", kind, len(data))) + b"\xf7"]
    parts += [head + b"\x02" + pack7(data[i:i + 210]) + b"\xf7" for i in range(0, len(data), 210)]
    parts.append(head + b"\x03" + pack7(struct.pack("<I", backup_crc(data, p["magic"]))) + b"\xf7")
    return b"".join(parts)


def load_raw(path, product):
    blob = Path(path).read_bytes()
    if blob[:1] == b"\xf0":
        return parse_capture(blob, product)["data"]
    require(len(blob) == PRODUCTS[product]["length"],
            f"{path}: {len(blob):#x} bytes is neither a capture nor a raw backup")
    return blob


def region_name(address, product):
    for start, end, name in PRODUCTS[product]["regions"]:
        if start <= address < end:
            return name
    return "below the traced regions"


def diff(a, b, product):
    """Return [(first_offset, last_offset_exclusive, sectors, differing_bytes)] of runs of changed 4 KiB sectors."""
    require(len(a) == len(b), "backups differ in length")
    runs = []
    for offset in range(0, len(a), SECTOR):
        x, y = a[offset:offset + SECTOR], b[offset:offset + SECTOR]
        if x != y:
            changed = sum(1 for i, j in zip(x, y) if i != j)
            if runs and runs[-1][1] == offset:
                start, _, sectors, count = runs[-1]
                runs[-1] = (start, offset + SECTOR, sectors + 1, count + changed)
            else:
                runs.append((offset, offset + SECTOR, 1, changed))
    return runs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--product", choices=PRODUCTS, default="bnb")
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("check", help="verify framing, kind, length and end CRC of captures")
    sub.add_argument("captures", nargs="+", type=Path)
    sub = commands.add_parser("extract", help="write the raw backup bytes of a capture that passes check")
    sub.add_argument("capture", type=Path)
    sub.add_argument("output", type=Path, help="new file (never overwritten)")
    sub = commands.add_parser("diff", help="compare two backups by 4 KiB sector")
    sub.add_argument("a", type=Path)
    sub.add_argument("b", type=Path)
    args = parser.parse_args(argv)
    p = PRODUCTS[args.product]
    try:
        if args.command == "check":
            failures = 0
            for path in args.captures:
                ok, lines, _ = check(path.read_bytes(), args.product)
                print(path)
                print("\n".join("  " + line for line in lines))
                failures += not ok
            print(f"{len(args.captures) - failures}/{len(args.captures)} captures pass")
            return int(bool(failures))
        if args.command == "extract":
            ok, lines, parsed = check(args.capture.read_bytes(), args.product)
            print("\n".join(lines))
            require(ok, "capture fails its checks; nothing written")
            with args.output.open("xb") as out:
                out.write(parsed["data"])
            print(f"Wrote {args.output} ({len(parsed['data']):,} bytes)")
            return 0
        a, b = load_raw(args.a, args.product), load_raw(args.b, args.product)
        runs = diff(a, b, args.product)
        base = p["flash_base"]
        if not runs:
            print(f"identical ({len(a):,} bytes, {len(a) // SECTOR} sectors)")
            return 0
        total = sum(r[2] for r in runs)
        print(f"{total} of {len(a) // SECTOR} sectors differ, in {len(runs)} run(s). Backup offset 0 = flash {base:#x}.")
        print(f"{'backup offset':>21}  {'flash':>21}  sectors  bytes  region")
        for start, end, sectors, count in runs:
            print(f"{start:#09x}-{end:#09x}  {base + start:#09x}-{base + end:#09x}  {sectors:7}  {count:5}  "
                  f"{region_name(base + start, args.product)}")
        return 1
    except (BackupError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

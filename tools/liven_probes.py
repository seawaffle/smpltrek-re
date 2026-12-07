#!/usr/bin/env python3
"""liven_probes.py -- build the Liven Bass&Beats probe files P1-P6 and the hang image H1; offline only.

Each probe is the official Bass&Beats 1.1.27 .syx (P6: XFM 3.0.46) with a few recorded container edits, packed
as SysEx with tools/sonicware_integrity.wrap_sysex. Every build writes NAME.syx and NAME.recipe.json; the
recipe holds the source hash, every changed container offset with old and new bytes and the reason, the SysEx
device byte, and the output hash. `check` rebuilds a probe from its recipe and the source and compares.

    python3 -B tools/liven_probes.py build all OUTDIR
    python3 -B tools/liven_probes.py build P4 OUTDIR
    python3 -B tools/liven_probes.py check OUTDIR/P4_*.recipe.json
    python3 -B tools/liven_probes.py list

Resealed probes use the Bass&Beats seeds, which are a SINGLE-RELEASE FIT (sonicware_integrity.PROVISIONAL);
P4 is the test of the cmtd seed and W1 (executing P4) of the mmtd seed. See the Liven palette-swap test plan
for the order, the expected results and the stop rules. P5 must never be executed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import palette_swap  # noqa: E402
import sonicware_integrity as integrity  # noqa: E402

FORMAT = "liven-probe/1"
FIRMWARE = ROOT / "firmware/other"
SOURCES = {
    "bnb": {"file": "LIVEN_BnB_SYSTEM_1_1_27.syx",
            "sha256": "6a6c384e4b17a1f7c096190777d8c05124231150f6e00a4c2beb25dd11c73e0a"},
    "xfm": {"file": "LIVEN_XFM_SYSTEM_3_0_46.syx",
            "sha256": "64defa405697bb84067fdcc0c6d53b87b1f7f50b5bb329532dd1c7ad41d2c60c"},
}
BNB_DEVICE = 4
SEEDS = "livenbnb"
# P4: the splash string. One code reference (0xC13C2674, at the top of a start-up function), passed to the
# show-text routine 0xC1404304, which other callers use with a RAM text buffer (0xC14AEB90). That it is the
# power-on splash is an inference by analogy with 8bit warps' LVN.8.
SPLASH_ADDRESS, SPLASH_OLD, SPLASH_NEW = 0xC14ACFA8, b"L.BNB\0", b"P.BNB\0"
# H1: branch to itself + nop 5 (the two words of SmplTrek D0), over the first two words at the entry point.
# The entry fetch packet (0xC141E180) has no header word, so these are two plain 32-bit instructions and the
# branch's five delay slots are the nop: nothing after the branch ever executes.
HANG_WORDS = struct.pack("<II", 0x00000012, 0x00008000)

PROBES = {
    "P1": {"name": "P1_outer_crc_bit_flipped", "source": "bnb",
           "purpose": "outer cmtd CRC checked before the confirm stage",
           "expected": "ER.21 before execute/cancel; if it reaches confirm: cancel and STOP"},
    "P2": {"name": "P2_device_byte_3", "source": "bnb",
           "purpose": "whether the SysEx device byte is a gate",
           "expected": "ignored (no RCV progress) or ER.20/ER.21; if it reaches confirm: cancel, note it"},
    "P3": {"name": "P3_family_word_3_resealed", "source": "bnb",
           "purpose": "family word checked (SmplTrek A2a)",
           "expected": "ER.21; if it reaches confirm: cancel (the seeds alone keep products apart)"},
    "P4": {"name": "P4_splash_P.BNB_resealed", "source": "bnb",
           "purpose": "the fitted cmtd seed is the bootloader's (given P1); executing it is W1 (mmtd seed)",
           "expected": "reaches confirm; cancel. ER.21: the fit is wrong, STOP all swap work"},
    "P5": {"name": "P5_inner_crc_wrong_DO_NOT_EXECUTE", "source": "bnb", "do_not_execute": True,
           "purpose": "whether the inner mmtd CRC is checked before writing",
           "expected": "ER.21, or reaches confirm. NEVER EXECUTE: cancel. Run it last."},
    "P6": {"name": "P6_xfm_3.0.46_for_bnb", "source": "xfm",
           "purpose": "a foreign Liven image passes the check (SmplTrek W1)",
           "expected": "reaches confirm; cancel. ER.21: something beyond family, header and seeds is checked"},
    "H1": {"name": "H1_hang_at_entry", "source": "bnb",
           "purpose": "update mode (SHIFT + POWER) is reachable with an app that hangs at its first instruction",
           "expected": "installs; unit stays on, POWER dead; pull the adapter, SHIFT + POWER, send official 1.1.27"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_source(key, firmware_dir=FIRMWARE):
    spec = SOURCES[key]
    raw = (Path(firmware_dir) / spec["file"]).read_bytes()
    require(digest(raw) == spec["sha256"], f"{spec['file']} is not the recorded official file (SHA-256 differs)")
    return raw


def mmtd_layout(container):
    """(mmtd Image, [(load address, file offset, length)] per section) of a system-only container."""
    images = integrity.parse(container)
    system = [image for image in images if image.tag == "mmtd"]
    require(len(system) == 1 and len(images) == 2, "expected a system-only container")
    mmtd = system[0]
    sections, pos = [], mmtd.offset + 36
    for _ in range(integrity.word(container, mmtd.offset + 32)):
        address, length = integrity.word(container, pos + 4), integrity.word(container, pos + 8)
        sections.append((address, pos + 12, length))
        pos += 12 + length
    return mmtd, sections


def file_offset(container, address, length):
    _, sections = mmtd_layout(container)
    for base, offset, size in sections:
        if base <= address and address + length <= base + size:
            return offset + address - base
    raise ValueError(f"{address:#x} is not inside one loaded section")


def reseal(container, family_mismatch=False):
    return integrity.reseal(container, SEEDS, allow_family_mismatch=family_mismatch, provisional=True)


def build_container(probe, source_container):
    """Return (container, device, reasons) where reasons maps container offset -> label for every edit."""
    c = bytearray(source_container)
    mmtd, _ = mmtd_layout(source_container)
    crc_reasons = {8: "outer cmtd CRC", mmtd.offset + 8: "inner mmtd CRC"}
    if probe == "P1":
        c[8] ^= 0x01
        return bytes(c), BNB_DEVICE, {8: "outer cmtd CRC, bit 0 flipped"}
    if probe == "P2":
        return bytes(c), 3, {}
    if probe == "P3":
        struct.pack_into("<I", c, 16, 3)
        return reseal(bytes(c), family_mismatch=True), BNB_DEVICE, {16: "family word 4 -> 3", **crc_reasons}
    if probe in ("P4", "P5"):
        if probe == "P4":
            at = file_offset(source_container, SPLASH_ADDRESS, len(SPLASH_OLD))
            require(bytes(c[at:at + len(SPLASH_OLD)]) == SPLASH_OLD, "splash string not where expected")
            require(source_container.count(SPLASH_OLD) == 1, "splash string is not unique")
            c[at:at + len(SPLASH_NEW)] = SPLASH_NEW
            out = reseal(bytes(c))
            return out, BNB_DEVICE, {at: f"splash {SPLASH_OLD[:-1].decode()} -> {SPLASH_NEW[:-1].decode()} "
                                         f"({SPLASH_ADDRESS:#x})", **crc_reasons}
        out = bytearray(reseal(bytes(c)))   # official content; both CRCs correct ...
        out[mmtd.offset + 8] ^= 0x01         # ... then the inner one broken ...
        struct.pack_into("<I", out, 8, integrity.checksum(out, integrity.Image("cmtd", 0, len(out)),
                                                           integrity.seed_for(SEEDS, "cmtd", True)))
        return bytes(out), BNB_DEVICE, {mmtd.offset + 8: "inner mmtd CRC, bit 0 flipped",
                                        8: "outer cmtd CRC resealed over the wrong inner CRC"}
    if probe == "H1":
        entry = integrity.word(source_container, mmtd.offset + 28)
        require(entry % 32 == 0, "entry point not fetch-packet aligned")
        at = file_offset(source_container, entry, 32)
        require(integrity.word(source_container, at + 28) >> 28 != 0xE, "entry fetch packet has a header word")
        c[at:at + 8] = HANG_WORDS
        return reseal(bytes(c)), BNB_DEVICE, {at: f"entry {entry:#x}: b .S2 self; nop 5", **crc_reasons}
    raise ValueError(f"unknown probe {probe}")


def edits(old, new, reasons):
    """Contiguous changed runs, each attributed to the reason whose offset starts or contains it."""
    require(len(old) == len(new), "probe changed the container length")
    runs, i = [], 0
    while i < len(old):
        if old[i] != new[i]:
            j = i
            while j < len(old) and old[j] != new[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    spans = {}   # owner offset -> (first, end): runs of one edit are merged (H1's words share some bytes)
    for start, end in runs:
        owner = [off for off in reasons if off <= start and end <= off + max(8, len(SPLASH_NEW))]
        require(len(owner) == 1, f"unattributed change at container offset {start:#x}")
        first, last = spans.get(owner[0], (start, end))
        spans[owner[0]] = (min(first, start), max(last, end))
    return [{"offset": start, "old_hex": old[start:end].hex(), "new_hex": new[start:end].hex(),
             "reason": reasons[owner]} for owner, (start, end) in sorted(spans.items(), key=lambda kv: kv[1])]


def build(probe, firmware_dir=FIRMWARE):
    spec = PROBES[probe]
    raw = read_source(spec["source"], firmware_dir)
    source = integrity.unwrap_sysex(raw)
    if probe == "P6":
        info = palette_swap.parse_system_update(source)
        require(palette_swap.identify(source, info) == "livenxfm", "P6 source is not an official XFM file")
        syx, container, _ = palette_swap.convert_syx(raw, source, info, "livenbnb")
        mmtd, _ = mmtd_layout(source)
        reasons = {8: "outer cmtd CRC", 16: "family word 3 -> 4", mmtd.offset + 8: "inner mmtd CRC"}
        device = BNB_DEVICE
    else:
        container, device, reasons = build_container(probe, source)
        syx = integrity.wrap_sysex(container, device)
    changes = edits(source, container, reasons)
    recipe = {
        "format": FORMAT, "probe": probe, "name": spec["name"], "purpose": spec["purpose"],
        "expected": spec["expected"], "do_not_execute": bool(spec.get("do_not_execute")),
        "seeds": f"{SEEDS} (PROVISIONAL single-release fit)",
        "source": {"file": SOURCES[spec["source"]]["file"], "sha256": SOURCES[spec["source"]]["sha256"],
                   "container_sha256": digest(source), "device": raw[6]},
        "device": device,
        "edits": changes,
        "output": {"sha256": digest(syx), "length": len(syx), "container_sha256": digest(container)},
    }
    check(recipe, syx, firmware_dir)
    return syx, recipe


def check(recipe, syx, firmware_dir=FIRMWARE):
    """Replay the recipe on the official source and compare with syx; enforce the change policy."""
    require(recipe.get("format") == FORMAT and recipe.get("probe") in PROBES, "not a liven-probe recipe")
    spec = PROBES[recipe["probe"]]
    raw = read_source(spec["source"], firmware_dir)
    require(recipe["source"]["sha256"] == digest(raw), "recipe source hash mismatch")
    container = bytearray(integrity.unwrap_sysex(raw))
    for edit in recipe["edits"]:
        off, old, new = edit["offset"], bytes.fromhex(edit["old_hex"]), bytes.fromhex(edit["new_hex"])
        require(len(old) == len(new) and bytes(container[off:off + len(old)]) == old, f"edit at {off:#x} mismatch")
        container[off:off + len(new)] = new
    replayed = integrity.wrap_sysex(bytes(container), recipe["device"])
    require(replayed == syx, "file differs from the recipe replay")
    require(digest(syx) == recipe["output"]["sha256"], "output hash differs from the recipe")
    integrity.parse(bytes(container))
    # change policy: only header words, plus the one payload change P4/H1 make
    payload_edits = [e for e in recipe["edits"] if e["offset"] not in (8, 16) and "mmtd CRC" not in e["reason"]]
    require(len(payload_edits) <= 1 and recipe["probe"] in ("P4", "H1") or not payload_edits,
            "unexpected payload change")
    require(sum(len(e["new_hex"]) // 2 for e in recipe["edits"]) <= 16, "more bytes changed than any probe needs")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("build")
    sub.add_argument("probe", choices=[*PROBES, "all"])
    sub.add_argument("outdir", type=Path)
    sub = commands.add_parser("check")
    sub.add_argument("recipes", nargs="+", type=Path)
    commands.add_parser("list")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            for key, spec in PROBES.items():
                print(f"{key}  {spec['name']}\n    tests:    {spec['purpose']}\n    expected: {spec['expected']}")
            return 0
        if args.command == "check":
            for path in args.recipes:
                recipe = json.loads(path.read_text())
                check(recipe, path.with_name(recipe["name"] + ".syx").read_bytes())
                print(f"OK  {path.name}  {recipe['output']['sha256']}")
            return 0
        args.outdir.mkdir(parents=True, exist_ok=True)
        for probe in (PROBES if args.probe == "all" else [args.probe]):
            syx, recipe = build(probe)
            paths = [args.outdir / f"{recipe['name']}.syx", args.outdir / f"{recipe['name']}.recipe.json"]
            require(not any(p.exists() for p in paths), f"{paths[0]} or its recipe already exists")
            paths[0].write_bytes(syx)
            paths[1].write_text(json.dumps(recipe, indent=2) + "\n")
            print(f"{probe}  {paths[0].name}  {len(syx):,} bytes  SHA-256 {recipe['output']['sha256']}")
            for e in recipe["edits"]:
                print(f"      {e['offset']:#08x}: {e['old_hex']} -> {e['new_hex']}  ({e['reason']})")
            print(f"      device byte {recipe['device']}" + ("   ** DO NOT EXECUTE **" if recipe["do_not_execute"] else ""))
        print("Seeds: livenbnb, a PROVISIONAL single-release fit. Offline build only; nothing was sent.")
        return 0
    except (ValueError, OSError, KeyError, palette_swap.Refused) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

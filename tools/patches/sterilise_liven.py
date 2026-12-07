#!/usr/bin/env python3
"""sterilise_liven.py -- build and check sterilised Liven donor apps for a Bass&Beats (Liven plan T5); offline.

A sterilised donor can read SPI flash but never program or erase it. The patch is two words per donor, in the
`HAL::FlashMemoryDriver` WORKERS, not the request functions the plan first named:

- Every worker starts `cmplt 0,size,a0` then `[!a0] b <epilogue>`: its own early exit for a zero-length job,
  which pops the registers the prologue pushed and returns A4 = 0 without touching SPI. The patch clears that
  branch's predicate (top nibble 0xD -> 0x0), so every erase and program job takes the early exit. The delay-slot
  instructions are the ones the original runs on that path, so the stack stays balanced by construction.
- The flash task then completes the job as after a real write: it ignores the worker's A4, clears the
  synchronous-wait flag or calls the listener that clears the job's id bit and resumes audio. Callers behave as
  if the write succeeded.
- Stubbing the REQUEST functions instead would skip that completion: Lofi-12, Mega and Ambient spin forever in
  `while (busy())` after an asynchronous save (Lofi 0xC1F27988, Mega 0xC1FEFB74, Ambient 0xC16693E8), and 8bit and
  XFM never restart the engine they paused.

The driver is the same code in all five donors (put_address-0x1B8..+0xAC8 identical after masking addresses), so
the patch sits at the same offsets from put_address in each: erase worker +0x14 (branch +0x1C, word 0xD0003111),
program worker +0x1A8 (branch +0x1C0, word 0xD0002A11). Read worker, task loop and request functions untouched.

Not patched, deliberately: the start-up flash-protection routine (function register bit 1 via 0x42, status
register BP bits via WRSR, through write_register at put_address+0x970) writes only when the registers differ
from FR bit 1 = 1, SR & 0x3C = 0x0C. Bass&Beats 1.1.27 sets exactly those values on every boot (0xC1409E28,
0xC1409F48-0xC1409F50), so on a unit that has run its own app the donor finds them set and writes nothing.
Stubbing write_register would instead make both routines retry 100 times and return -1 to a caller whose
handling was not read.

Evidence: Liven plan T5 analysis (2026-12-07); XFM 3.0.46 worker exits read at 0xC102E4E8 and 0xC102E650.

    python3 -B tools/patches/sterilise_liven.py build xfm OUTDIR      # sterilised, sealed for Bass&Beats, .syx
    python3 -B tools/patches/sterilise_liven.py check xfm OUTDIR/CANDIDATE.syx --decode
    python3 -B tools/patches/sterilise_liven.py list

Output is sealed with the Bass&Beats seeds (a PROVISIONAL single-release fit) and device byte 4. Ambient's update
bundles a PRESET image and is refused, as palette_swap.py refuses it.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import sonicware_integrity as integrity  # noqa: E402

FORMAT = "liven-sterilise/1"
FIRMWARE = ROOT / "firmware/other"
BINUTILS = ROOT / "tools/tic6x/bin"
TARGET, TARGET_FAMILY = "livenbnb", 4
PATCH = [  # (offset from put_address, old word, new word, what)
    (0x1C, 0xD0003111, 0x00003111, "erase worker: early-exit branch made unconditional"),
    (0x1C0, 0xD0002A11, 0x00002A11, "program worker: early-exit branch made unconditional"),
]
DONORS = {
    "xfm": {"file": "LIVEN_XFM_SYSTEM_3_0_46.syx", "profile": "livenxfm", "put_address": 0xC102E358,
            "sha256": "64defa405697bb84067fdcc0c6d53b87b1f7f50b5bb329532dd1c7ad41d2c60c"},
    "8bit": {"file": "LIVEN_8SYSTEM_2_0_67.syx", "profile": "liven8bit", "put_address": 0xC051E3B8,
             "sha256": "f115ff3e0f8bfd28e126e508487add09ac203b8f4887b28d24962d8b9fea7ff7"},
    "lofi12": {"file": "LIVEN_LOFI_SYSTEM_2_1_65.syx", "profile": "livenlofi12", "put_address": 0xC1F28578,
               "sha256": "117b9df0ebf328d2e093801cf2cc6b724da2bea451bb9a042284b85ba0810c5e"},
    "mega": {"file": "LIVEN_MEGA_SYSTEM_1_1_37.syx", "profile": "livenmega", "put_address": 0xC1FFBED8,
             "sha256": "5f9d630303e2853576e36ed9b048af89a7d24acac0dde7808f20674d55b26d6e"},
    "ambient": {"file": "LIVEN_AMBIENT_1_5_45.syx", "profile": "livenambient", "put_address": 0xC1680098,
                "sha256": "a07bfde89344a5d7fb95bf26edfe4e99421ad8f1ca4533d8891f053059ce8986"},
}
require = integrity.require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_source(donor, firmware_dir=FIRMWARE):
    spec = DONORS[donor]
    raw = (Path(firmware_dir) / spec["file"]).read_bytes()
    require(digest(raw) == spec["sha256"], f"{spec['file']} is not the recorded official file")
    container = integrity.unwrap_sysex(raw)
    tags = [image.tag for image in integrity.parse(container)]
    require(tags == ["cmtd", "mmtd"], f"{spec['file']} bundles a PRESET (pmtd) image; only system-only "
                                      "donors are supported (Ambient needs a system-only rebuild, not done)")
    provisional = spec["profile"] in integrity.PROVISIONAL
    require(all(a == b for _, a, b in integrity.verify(container, spec["profile"], provisional=provisional)),
            "source does not verify under its own profile")
    return container


def offset_of(container, address, length=4):
    images = integrity.parse(container)
    mmtd = [image for image in images if image.tag == "mmtd"][0]
    pos = mmtd.offset + 36
    for _ in range(integrity.word(container, mmtd.offset + 32)):
        base, size = integrity.word(container, pos + 4), integrity.word(container, pos + 8)
        if base <= address and address + length <= base + size:
            return pos + 12 + address - base
        pos += 12 + size
    raise ValueError(f"{address:#x} is not in a loaded section")


def sites(donor, container):
    put = DONORS[donor]["put_address"]
    return [(put + rel, offset_of(container, put + rel), old, new, what) for rel, old, new, what in PATCH]


def sterilise(donor, container):
    out = bytearray(container)
    for address, offset, old, new, _ in sites(donor, container):
        require(integrity.word(container, offset) == old, f"{address:#x}: expected {old:#010x}")
        struct.pack_into("<I", out, offset, new)
    struct.pack_into("<I", out, 16, TARGET_FAMILY)
    return integrity.reseal(bytes(out), TARGET, provisional=True)


def allowed_offsets(donor, container):
    mmtd = [image for image in integrity.parse(container) if image.tag == "mmtd"][0]
    allowed = set(range(8, 12)) | set(range(16, 20)) | set(range(mmtd.offset + 8, mmtd.offset + 12))
    for _, offset, _, _, _ in sites(donor, container):
        allowed |= set(range(offset, offset + 4))
    return allowed


def check(donor, candidate_syx, decode=False, firmware_dir=FIRMWARE):
    """Return a list of report lines; raise ValueError on any failure."""
    source = read_source(donor, firmware_dir)
    lines = []
    require(integrity.sysex_device(candidate_syx) == TARGET_FAMILY, "candidate's SysEx device byte is not 4")
    candidate = integrity.unwrap_sysex(candidate_syx)
    require(integrity.wrap_sysex(candidate, TARGET_FAMILY) == candidate_syx, "candidate is not canonically framed")
    require(len(candidate) == len(source), "candidate length differs from the source")
    integrity.parse(candidate)
    require(integrity.word(candidate, 16) == TARGET_FAMILY, "candidate family word is not 4 (Bass&Beats)")
    require(all(a == b for _, a, b in integrity.verify(candidate, TARGET, provisional=True)),
            "candidate CRCs do not verify under the (provisional) Bass&Beats seeds")
    changed = {i for i in range(len(source)) if source[i] != candidate[i]}
    require(changed <= allowed_offsets(donor, source), "candidate differs outside the patch words and header")
    for address, offset, old, new, what in sites(donor, source):
        require(integrity.word(source, offset) == old and integrity.word(candidate, offset) == new,
                f"{address:#x}: patch word not as specified")
        lines.append(f"  {address:#x} (file {offset:#x}): {old:08x} -> {new:08x}  {what}")
    if decode:
        for address, offset, _, _, _ in sites(donor, source):
            before, after = disassemble(source, address), disassemble(candidate, address)
            require(len(before) == len(after), "packet decodes to a different number of lines")
            for b, a in zip(before, after):
                if b[0] == address:
                    par_b, par_a = b[1].startswith("||"), a[1].startswith("||")
                    ib, ia = b[1].lstrip("| ").strip(), a[1].lstrip("| ").strip()
                    require(par_a == par_b and ia.startswith("b .S1 ") and ib.startswith("[!a0] b .S1 ")
                            and ia.split()[-1] == ib.split()[-1], f"{address:#x} decodes as {a[1]!r}")
                    lines.append(f"  decode {address:#x}: {b[1]}  ->  {a[1]}")
                else:
                    require(a == b, f"{a[0]:#x} decodes differently: {b[1]!r} vs {a[1]!r}")
    return lines


def disassemble(container, address):
    packet = address & ~0x1F
    offset = offset_of(container, packet, 32)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "p.bin"
        path.write_bytes(container[offset:offset + 32])
        text = subprocess.run([str(BINUTILS / "tic6x-elf-objdump"), "-D", "-b", "binary", "-m", "tic6x", "-EL",
                               f"--adjust-vma={packet:#x}", str(path)], capture_output=True, text=True,
                              check=True).stdout
    out = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].rstrip(":").strip().isalnum() and parts[0].strip().endswith(":"):
            out.append((int(parts[0].strip().rstrip(":"), 16), parts[2].strip()))
    return out


def build(donor, firmware_dir=FIRMWARE):
    source = read_source(donor, firmware_dir)
    container = sterilise(donor, source)
    syx = integrity.wrap_sysex(container, TARGET_FAMILY)
    spec = DONORS[donor]
    edits = []
    for address, offset, old, new, what in sites(donor, source):
        edits.append({"address": f"{address:#010x}", "offset": offset, "old_hex": source[offset:offset + 4].hex(),
                      "new_hex": container[offset:offset + 4].hex(), "reason": what})
    mmtd = [image for image in integrity.parse(source) if image.tag == "mmtd"][0]
    for offset, what in ((16, "family word -> 4"), (mmtd.offset + 8, "inner mmtd CRC"), (8, "outer cmtd CRC")):
        edits.append({"offset": offset, "old_hex": source[offset:offset + 4].hex(),
                      "new_hex": container[offset:offset + 4].hex(), "reason": what})
    recipe = {"format": FORMAT, "donor": donor,
              "source": {"file": spec["file"], "sha256": spec["sha256"], "container_sha256": digest(source)},
              "target": "Bass&Beats (family 4, device byte 4)", "seeds": f"{TARGET} (PROVISIONAL single-release fit)",
              "edits": edits, "output": {"sha256": digest(syx), "length": len(syx),
                                         "container_sha256": digest(container)}}
    check(donor, syx, firmware_dir=firmware_dir)
    return syx, recipe


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("build")
    sub.add_argument("donor", choices=DONORS)
    sub.add_argument("outdir", type=Path)
    sub = commands.add_parser("check")
    sub.add_argument("donor", choices=DONORS)
    sub.add_argument("candidate", type=Path)
    sub.add_argument("--decode", action="store_true", help="disassemble both patched packets (tic6x binutils)")
    commands.add_parser("list")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            for key, spec in DONORS.items():
                print(f"{key:8} {spec['file']:30} put_address {spec['put_address']:#x}  profile {spec['profile']}")
            return 0
        if args.command == "check":
            lines = check(args.donor, args.candidate.read_bytes(), args.decode)
            print(f"OK  {args.candidate}")
            print("\n".join(lines))
            print("Offline conformance only; device behaviour not established.")
            return 0
        syx, recipe = build(args.donor)
        args.outdir.mkdir(parents=True, exist_ok=True)
        name = f"{args.donor.upper()}_sterilised_for_bnb"
        paths = [args.outdir / f"{name}.syx", args.outdir / f"{name}.recipe.json"]
        require(not any(p.exists() for p in paths), f"{paths[0]} or its recipe already exists")
        paths[0].write_bytes(syx)
        paths[1].write_text(json.dumps(recipe, indent=2) + "\n")
        print(f"Wrote {paths[0]} ({len(syx):,} bytes), SHA-256 {recipe['output']['sha256']}")
        for e in recipe["edits"]:
            print(f"  {e['offset']:#08x}: {e['old_hex']} -> {e['new_hex']}  ({e['reason']})")
        print("Sealed with the PROVISIONAL Bass&Beats seeds. Offline build only; nothing was sent.")
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

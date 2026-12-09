#!/usr/bin/env python3
"""liven_midi.py -- capture and send Liven SysEx over a USB-MIDI interface (Windows MIDI, run from WSL).

WSL has no MIDI, so when started under Linux this script re-runs itself with Windows Python (default
/mnt/c/Python313/python.exe, override with $LIVEN_WINPY), converting file paths with `wslpath -w`. The Windows
side needs mido and python-rtmidi. Ports are matched by name (default "USB Uno"), since Windows appends a
number that can change.

    python3 -B tools/liven_midi.py ports
    python3 -B tools/liven_midi.py capture OUT.syx            # e.g. work/liven/bnb_expt_1.syx
    python3 -B tools/liven_midi.py send FILE.syx --sha256 HEX [--gap-ms 100] [--dry-run]

capture: start it, then start EXPT on the unit. Every SysEx message is written to OUT as it arrives (OUT is
never overwritten), MIDI real-time messages are dropped, progress is shown from the backup's begin message, and
the capture stops by itself at the end message. It also stops if nothing arrives for --idle seconds after the
transfer started (default 120), or --first-wait seconds before it (default 600), or on Ctrl-C; the file is
kept and reported INCOMPLETE. A full Bass&Beats export is 7,070,513 bytes, at least ~38 minutes at MIDI speed.
Check the result with `liven_backup.py check`.

send: only for files whose SHA-256 you pass (--sha256), only device byte 4 (Bass&Beats, the only unit here)
unless --device says otherwise, and only after typing YES. Category 0x60 (backup/content import): framing,
declared length and end CRC must verify (kind constant for Bass&Beats kind 6, plain CRC-32 otherwise).
Category 0x7F (firmware update): refused unless --update and an explicit --gap-ms (take it from the official
update guide); the container must hold only a system (mmtd) image, no pmtd/BOOT/MCU, with +0x0C == 0 and
family word = device, and both CRCs must verify with the Bass&Beats seeds. Official files pause 60 ms after each
message (the MIDI-OX setting in Sonicware's Lofi-12 v2.1 update guide). Anything else is refused.

The plan's deliberately wrong files (P1, P2, P3, P5 of liven_probes.py) are sent only with --probe RECIPE.json: the
file must be the recipe's output by SHA-256, and the recipe must replay from the official source. The probe's
expected result is printed, and these four must always be cancelled at the end of RCV, never executed.
--dry-run runs every check and opens no port.

Exit codes: 0 = done / complete capture, 1 = refused, cancelled or incomplete capture, 2 = error.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import struct
import subprocess
import sys
import time
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sonicware_integrity as integrity  # noqa: E402

HEADER = bytes([0xF0, 0x00, 0x48, 0x04, 0x00, 0x00])
BACKUP, UPDATE = 0x60, 0x7F
OFFICIAL_1_1_27 = "6a6c384e4b17a1f7c096190777d8c05124231150f6e00a4c2beb25dd11c73e0a"
MIDI_BYTES_PER_SECOND = 3125
KIND6_MAGIC = 0x6BF095E0     # Bass&Beats kind 6 (liven_backup.py)
DEFAULT_WINPY = "/mnt/c/Python313/python.exe"


class Refused(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Refused(message)


# ---------------------------------------------------------------- WSL -> Windows

def on_windows():
    return os.name == "nt"


def to_windows_path(path):
    """wslpath -w for an existing file, or for a new file in an existing directory."""
    path = Path(path).resolve()
    target = path if path.exists() else path.parent
    converted = subprocess.run(["wslpath", "-w", str(target)], capture_output=True, text=True, check=True).stdout.strip()
    return converted if path.exists() else str(PureWindowsPath(converted) / path.name)


def reexec_on_windows(args, argv):
    winpy = os.environ.get("LIVEN_WINPY", DEFAULT_WINPY)
    if not Path(winpy).exists():
        print(f"error: Windows Python not found at {winpy} (set LIVEN_WINPY)", file=sys.stderr)
        return 2
    converted = list(argv)
    for attr in ("output", "file", "probe"):
        value = getattr(args, attr, None)
        if value is not None:
            flag = f"--{attr}="
            at = next(i for i, a in enumerate(converted)
                      if a.startswith(flag) or (not a.startswith("-") and Path(a) == Path(value)))
            converted[at] = (flag if converted[at].startswith(flag) else "") + to_windows_path(value)
    script = to_windows_path(Path(__file__))
    return subprocess.run([winpy, "-B", script, *converted]).returncode


# ---------------------------------------------------------------- file checks (both sides)

def split_strict(raw):
    """A sendable file is SysEx messages back to back, nothing else."""
    messages, i = [], 0
    while i < len(raw):
        require(raw[i] == 0xF0, f"byte {i:#x} is not the start of a SysEx message")
        j = raw.find(b"\xf7", i)
        require(j > i, "last message has no F7")
        message = raw[i:j + 1]
        require(0xF0 not in message[1:-1], f"message at {i:#x} contains a nested F0")
        messages.append(message)
        i = j + 1
    require(messages, "empty file")
    return messages


def describe_backup(messages):
    commands = [m[8] for m in messages]
    require(commands[0] == 1 and commands[-1] == 3 and set(commands[1:-1]) <= {2},
            "backup framing is not begin, data..., end")
    kind, length = struct.unpack("<II", integrity.unpack7(messages[0][9:-1])[:8])
    require(kind != 15, "kind 15 is a flash dump (liven_dump.py), not a backup: never send it to a unit")
    data = b"".join(integrity.unpack7(m[9:-1]) for m in messages[1:-1])
    crc = struct.unpack("<I", integrity.unpack7(messages[-1][9:-1])[:4])[0]
    require(len(data) == length, f"declared length {length:#x} but {len(data):#x} data bytes")
    if messages[0][6] == 4 and kind == 6:
        expected, rule = zlib.crc32(data, zlib.crc32(struct.pack("<I", KIND6_MAGIC))), "kind-6 constant"
    else:
        expected, rule = zlib.crc32(data), "plain CRC-32"
    require(crc == expected, f"end CRC {crc:08x} does not verify ({rule}: {expected:08x})")
    return f"backup/content transfer: kind {kind}, {length:,} data bytes, end CRC verifies ({rule})"


def describe_update(raw, device, probe=None):
    container = integrity.unwrap_sysex(raw)
    tags = [image.tag for image in integrity.parse(container)]
    require(tags == ["cmtd", "mmtd"], f"container holds {tags[1:]}; only a system (mmtd) image may be sent")
    require(integrity.word(container, 12) == 0, "container +0x0C is not 0 (skip-version bit): refused")
    if probe is None:
        require(integrity.word(container, 16) == device, "container family word differs from the device byte")
    try:
        sealed = all(a == b for _, a, b in integrity.verify(container, "livenbnb", provisional=True))
    except ValueError:
        sealed = False
    require(sealed or probe is not None, "container CRCs do not verify with the Bass&Beats seeds (a probe needs --probe)")
    official = hashlib.sha256(raw).hexdigest() == OFFICIAL_1_1_27
    return (f"{'OFFICIAL Bass&Beats 1.1.27' if official else 'MODIFIED firmware, NOT an official release'}\n          "
            f"firmware update: system image only, {len(container):,}-byte container; CRCs "
            f"{'verify' if sealed else 'DO NOT verify'} with the (provisional) Bass&Beats seeds")


def load_probe(recipe, raw):
    """The recipe of a deliberately wrong probe file, checked against the file and the official source."""
    import liven_probes
    data = json.loads(Path(recipe).read_text())
    require(data.get("probe") in ("P1", "P2", "P3", "P5"), "--probe is only for the recipes of P1, P2, P3 and P5")
    try:
        liven_probes.check(data, raw)
    except ValueError as error:
        raise Refused(f"the file does not match its recipe: {error}") from error
    return data


def check_send(path, sha256, device, update, gap_ms, probe=None):
    raw = Path(path).read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    require(sha256.lower() == actual, f"SHA-256 mismatch: file is {actual}")
    messages = split_strict(raw)
    require(all(m[:6] == HEADER for m in messages), "not every message is Sonicware SysEx (F0 00 48 04 00 00)")
    recipe = load_probe(probe, raw) if probe is not None else None
    if recipe is not None:
        device = recipe["device"]
    devices, categories = {m[6] for m in messages}, {m[7] for m in messages}
    require(devices == {device}, f"device byte(s) {sorted(devices)}; this session sends only to device {device}")
    require(len(categories) == 1, f"mixed categories {sorted(categories)}")
    category = categories.pop()
    if category == BACKUP:
        summary = describe_backup(messages)
        gap = 100 if gap_ms is None else gap_ms
    elif category == UPDATE:
        require(update, "this is a firmware update (category 0x7F): pass --update to send one")
        require(gap_ms is not None, "firmware updates need an explicit --gap-ms from the official update guide")
        summary = describe_update(raw, device, recipe)
        if recipe is not None:
            summary += f"\nProbe   : {recipe['probe']}: {recipe['purpose']}\nExpected: {recipe['expected']}"
        gap = gap_ms
    else:
        raise Refused(f"category {category:#x} is neither a backup (0x60) nor an update (0x7F)")
    seconds = len(raw) / MIDI_BYTES_PER_SECOND + len(messages) * gap / 1000
    return raw, messages, summary, gap, seconds, category


# ---------------------------------------------------------------- MIDI (Windows side)

def find_port(names, needle, kind):
    hits = [n for n in names if needle.lower() in n.lower()]
    require(len(hits) == 1, f"{len(hits)} MIDI {kind} ports match {needle!r}: {names}")
    return hits[0]


def cmd_ports(args):
    import mido
    for kind, names in (("in", mido.get_input_names()), ("out", mido.get_output_names())):
        for name in names:
            mark = "  <- match" if args.port.lower() in name.lower() else ""
            print(f"{kind:3}  {name}{mark}")
    return 0


def cmd_capture(args):
    import mido
    name = find_port(mido.get_input_names(), args.port, "input")
    out = Path(args.output)
    started = last = None
    begun_at = time.monotonic()
    count = skipped = got = 0
    length = kind = None
    complete = False
    shown = 0.0
    digest = hashlib.sha256()
    with out.open("xb") as handle, mido.open_input(name) as port:
        print(f"Listening on {name}; writing {out}. Start EXPT on the unit now. (Ctrl-C stops.)")
        try:
            while True:
                message = port.poll()
                now = time.monotonic()
                if message is None:
                    if started is None and now - begun_at > args.first_wait:
                        print(f"\nnothing received in {args.first_wait} s")
                        break
                    if started is not None and now - last > args.idle:
                        print(f"\nno message for {args.idle} s after the transfer started")
                        break
                    time.sleep(0.002)
                    continue
                if message.type != "sysex":
                    skipped += 1
                    continue
                raw = bytes([0xF0, *message.data, 0xF7])
                handle.write(raw)
                digest.update(raw)
                count += 1
                started = started or now
                last = now
                if raw[:6] == HEADER and len(raw) >= 10 and raw[7] == BACKUP:
                    payload = integrity.unpack7(raw[9:-1])
                    if raw[8] == 1 and len(payload) >= 8:
                        kind, length = struct.unpack("<II", payload[:8])
                        print(f"begin: device {raw[6]}, kind {kind}, {length:,} bytes")
                    elif raw[8] == 2:
                        got += len(payload)
                    elif raw[8] == 3:
                        complete = length is not None and got == length
                        print(f"\nend message received ({got:,} data bytes)")
                        break
                if now - shown > 2 and length:
                    rate = got / max(now - started, 1e-6)
                    eta = (length - got) / rate if rate else 0
                    print(f"\r  {got:,}/{length:,} bytes  {100 * got / length:5.1f}%  "
                          f"~{eta / 60:4.1f} min left   ", end="", flush=True)
                    handle.flush()
                    shown = now
        except KeyboardInterrupt:
            print("\nstopped by Ctrl-C")
    print(f"Wrote {out}: {out.stat().st_size:,} bytes, {count} SysEx messages"
          + (f", {skipped} non-SysEx messages dropped" if skipped else ""))
    print(f"SHA-256 {digest.hexdigest()}")
    if complete:
        print("Transfer COMPLETE. Next: python3 -B tools/liven_backup.py check " + out.name)
        return 0
    print("Transfer INCOMPLETE: do not use this file as a backup.")
    return 1


def cmd_send(args):
    raw, messages, summary, gap, seconds, category = check_send(
        args.file, args.sha256, args.device, args.update, args.gap_ms, args.probe)
    name = Path(args.file).name
    print(f"File    : {name}, {len(raw):,} bytes, {len(messages)} messages, device {args.device}")
    print(f"Content : {summary}")
    print(f"Timing  : {gap} ms between messages, about {seconds / 60:.1f} minutes")
    if "DO_NOT_EXECUTE" in name.upper() or args.probe is not None:
        print("WARNING : this file must NEVER be executed. Press CLR at the end of RCV, whatever the display says.")
    if category == UPDATE:
        print("Update  : the unit must be in update mode; read the LEDs at the end of RCV and cancel "
              "unless this step of the plan says execute. Never interrupt power or MIDI during a write.")
    if args.dry_run:
        print("Dry run: all checks passed; no port opened.")
        return 0
    import mido
    port_name = find_port(mido.get_output_names(), args.port, "output")
    print(f"Port    : {port_name}")
    if not args.yes and input("Type YES to send (anything else cancels): ").strip() != "YES":
        print("Cancelled; nothing sent.")
        return 1
    index = 0
    with mido.open_output(port_name) as port:
        try:
            for index, message in enumerate(messages, 1):
                port.send(mido.Message("sysex", data=message[1:-1]))
                if index % 50 == 0 or index == len(messages):
                    print(f"\r  sent {index}/{len(messages)}", end="", flush=True)
                time.sleep(gap / 1000)
        except KeyboardInterrupt:
            print(f"\nstopped by Ctrl-C after {index} of {len(messages)} messages")
            return 1
    print("\nSent.")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", default="USB Uno", help="substring of the MIDI port name (default: USB Uno)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ports", help="list MIDI ports")
    sub = commands.add_parser("capture", help="record SysEx from the unit (e.g. an EXPT backup)")
    sub.add_argument("output", type=Path, help="new .syx file (never overwritten)")
    sub.add_argument("--idle", type=float, default=120, help="seconds of silence that end a started transfer")
    sub.add_argument("--first-wait", type=float, default=600, help="seconds to wait for the first message")
    sub = commands.add_parser("send", help="send a checked .syx file to the unit")
    sub.add_argument("file", type=Path)
    sub.add_argument("--sha256", required=True, help="SHA-256 the file must have")
    sub.add_argument("--device", type=int, default=4, help="device byte the file must carry (default 4, Bass&Beats)")
    sub.add_argument("--update", action="store_true", help="allow a firmware update (category 0x7F)")
    sub.add_argument("--gap-ms", type=float, help="pause between messages (default 100 for backups)")
    sub.add_argument("--probe", type=Path, metavar="RECIPE", help="the recipe of a deliberately wrong probe file")
    sub.add_argument("--dry-run", action="store_true", help="run all checks, open no port")
    sub.add_argument("--yes", action="store_true", help="skip the YES prompt")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    try:
        if args.command == "send" and args.dry_run:
            return cmd_send(args)              # checks only: runs anywhere
        if not on_windows():
            return reexec_on_windows(args, argv)
        return {"ports": cmd_ports, "capture": cmd_capture, "send": cmd_send}[args.command](args)
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

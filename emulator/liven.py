"""Run a Liven app (Bass&Beats, XFM, 8bit warps, Lofi-12, Mega Synthesis, Ambient) on the Liven board model.

    python3 -B emulator/liven.py --seconds 5                                       # Bass&Beats, blank flash
    python3 -B emulator/liven.py --backup work/liven/bnb_expt_1.syx --hold 21 --seconds 2
    python3 -B emulator/liven.py --backup work/liven/bnb_expt_1.syx --export OUT.syx

--backup loads a Bass&Beats EXPT capture at flash 0xA56000; everything below it (PRESET image, bootloader) stays
erased, because no file holds it. --hold presses a switch bit (0-31) or keyboard bit + 32 at power-on: 21 is PRM LOCK
(backup mode), 26 OK, 25 CLR (docs/20-liven-key-map.md). --export enters backup mode, presses OK and saves what the app
sends on MIDI OUT; the whole export takes about a minute or two. Nothing here touches a MIDI port.

The DSP runs at the SmplTrek's 372 MHz. The Liven apps set their MIDI baud rate for a 96 MHz peripheral clock, so the
unit's DSP runs at about 192 MHz: audio, the 1 ms tick and the display refresh keep real time here, while MIDI OUT and
SPI run 1.94 times fast and CPU load reads low. Pots read mid-scale and the battery full.
"""
import argparse
from collections import Counter
from pathlib import Path
import sys

from build import ROOT, WORK
from cpu import CoreFault
from stock import Stock

FIRMWARE = ROOT / "firmware/other"
PRODUCTS = {"livenbnb": "LIVEN_BnB_SYSTEM_1_1_27.syx", "livenxfm": "LIVEN_XFM_SYSTEM_3_0_46.syx",
            "liven8bit": "LIVEN_8SYSTEM_2_0_67.syx", "livenlofi12": "LIVEN_LOFI_SYSTEM_2_1_65.syx",
            "livenmega": "LIVEN_MEGA_SYSTEM_1_1_37.syx", "livenambient": "LIVEN_AMBIENT_1_5_45.syx"}
HZ, BOARD, BACKUP_BASE = 372000000, 3, 0xA56000
PRM_LOCK, OK = 21, 26
BNB_TEXT = 0xC14AEB90          # Bass&Beats 1.1.27: the text buffer most screens format into


class Liven(Stock):
    def __init__(self, image=None, profile="livenbnb", backup=None, work=WORK):
        super().__init__(image or FIRMWARE / PRODUCTS[profile], work, profile=profile, board=BOARD,
                         reserved_low_writes=True, reserved_low_reads=True)
        if backup is not None:
            if len(backup) == 0x1000000 - BACKUP_BASE:
                backup = bytes([255]) * BACKUP_BASE + backup
            if len(backup) != 0x1000000:
                raise ValueError("a Bass&Beats backup is 0x5AA000 bytes, a whole flash image 0x1000000")
            self.cpu.nor_load(0, backup)

    def go(self, seconds):
        end = self.cpu.cycles() + int(seconds * HZ)
        while self.cpu.cycles() < end:
            status = self.step(min(3000000, end - self.cpu.cycles()))["status"]
            if status not in ("budget", "breakpoint"):
                raise CoreFault(status)

    def panel(self):
        """The LED matrix over 20 ms: {row: 16 column levels, 0 to 12}. Rows 0-3 are the display's characters."""
        self.cpu.capture_start([(0x01e26018, 0x01e26020), (0x01e2608c, 0x01e26090)], writes_only=True)
        self.go(0.02)
        lit, shown, rows = Counter(), Counter(), 0
        for access in self.cpu.capture_take(stop=True):
            if access["pc"] != 0xfffffff0:              # the refresh is all DMA
                continue
            value = access["value"] >> 16
            if access["address"] == 0x01e26018: rows |= value
            elif access["address"] == 0x01e2601c: rows &= ~value
            else:
                off = [i for i, pin in enumerate((15, 14, 13, 12, 11, 10, 8)) if not rows >> pin & 1]
                if len(off) == 1:                       # row pins GP1[8, 10-15]: the selected row's is low
                    shown[off[0]] += 1
                    for column in range(16):
                        lit[off[0], column] += access["value"] >> column & 1
        return {row: [round(12 * lit[row, c] / shown[row]) for c in range(16)] for row in sorted(shown)}

    def backup_mode(self):
        self.cpu.key_input(PRM_LOCK, True); self.go(2)
        self.cpu.key_input(PRM_LOCK, False); self.go(0.5)
        if self.text() != "EXPT":
            raise RuntimeError(f"backup mode did not open: display text {self.text()!r}")

    def press(self, key):
        self.cpu.key_input(key, True); self.go(0.1); self.cpu.key_input(key, False)

    def export(self):
        """Backup mode from power-on, then OK: the bytes the app sends until its display says DONE."""
        self.backup_mode()
        return self.send_all()

    def send_all(self):
        self.press(OK)
        out, total = bytearray(), 0
        while self.text() != "DONE" or len(self.cpu.uart_sent(0, total)[0]):
            self.go(0.2)
            data, now = self.cpu.uart_sent(0, total)
            if len(data) != now - total:
                raise RuntimeError("MIDI OUT bytes were lost")
            out += data; total = now
        return bytes(out)

    def text(self):
        return self.cpu.read(BNB_TEXT, 8).split(b"\0")[0].decode("ascii", "replace")


def backup_bytes(path):
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import liven_backup
    finally:
        sys.path.pop(0)
    raw = Path(path).read_bytes()
    return raw if len(raw) == 0x1000000 - BACKUP_BASE else liven_backup.parse_capture(raw, "bnb")["data"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--product", choices=PRODUCTS, default="livenbnb")
    parser.add_argument("--firmware", type=Path, help="another update for that product (.syx), e.g. a resealed probe")
    parser.add_argument("--backup", type=Path, help="Bass&Beats EXPT capture, .syx or extracted")
    parser.add_argument("--hold", type=int, action="append", default=[], help="key held from power-on (see above)")
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--export", type=Path, help="run the app's own EXPT and write its MIDI OUT to this new file")
    args = parser.parse_args(argv)
    try:
        backup = backup_bytes(args.backup) if args.backup else None
        with Liven(args.firmware, args.product, backup) as liven:
            if args.export:
                with args.export.open("xb") as out:
                    out.write(liven.export())
                print(f"{args.export}: {args.export.stat().st_size:,} bytes")
                return 0
            for key in args.hold:
                liven.cpu.key_input(key, True)
            liven.go(args.seconds)
            for row, levels in liven.panel().items():
                print(f"row {row}: " + " ".join(f"{level:2d}" for level in levels))
            nor, audio = liven.cpu.nor_stats()[0], liven.cpu.audio_output()[1]
            print(f"{liven.input['version']} ran {args.seconds} s: flash read {nor['bytes_read']:,}, programs "
                  f"{nor['programs']}, erases {nor['erases']}; audio words {audio['transmitted_words']:,}")
            if args.product == "livenbnb":
                print(f"text buffer: {liven.text()!r}")
        return 0
    except (CoreFault, ValueError, RuntimeError, OSError) as error:
        print(f"liven: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())

"""Run the unit's own bootloader (BOOT 1.0.17) from a power-on, and re-enter it through a DSP local reset.

The bootloader is Sonicware's and is not in this repository. It comes from a flash dump of a unit:

    python3 -B analysis/ais_extract.py work/a4/A4DUMP.BIN --out work/a4/boot-1.0.17
    python3 -B emulator/bootloader.py                                   # the SYSTEM in the dump
    python3 -B emulator/bootloader.py --system SmplTrek.bin             # another update file as the SYSTEM
    python3 -B emulator/bootloader.py --system X.bin --card card.img --reenter 0xC0400800 --after-ms 5000

The run starts where the boot ROM's AIS stream ends: the bootloader's sections in DDR, the CPU at the stream's
Jump & Close address, the chip as a power-on leaves it (board profile 2; README.md "Running the bootloader"
lists what is assumed) and POWER held. It prints a timeline: the power hold GP4[11], the logo, the jump to
SYSTEM, and every timed wait the bootloader made.

`--reenter ADDRESS` then does what a PRU would do to restart the DSP without a power cycle (Enaga's PRU
experiment, STEP 9 and 10): with POWER held it holds the DSP in local reset, runs the teardown (unless
`--no-teardown`), sets HOST1CFG and releases the DSP at ADDRESS. ADDRESS is code already in memory: the
bootloader's own entry (the default for a bare `--reenter`), or a stub in the running SYSTEM that prepares the
chip and branches there. In Python, `Bootloader` gives the same steps one at a time: hold(), write32(),
module_off(), teardown(), release().
"""
import argparse
import json
from pathlib import Path
import struct
import sys

from build import ROOT, WORK
from cpu import CPU, CoreFault

DUMP = ROOT / "work/a4/A4DUMP.BIN"
SECTIONS = ROOT / "work/a4/boot-1.0.17"
MS = 372_000                                    # CPU cycles in a millisecond
RAM = ((0xc0000000, 0x08000000, None), (0x11800000, 0x40000, 0x00800000), (0x11e00000, 0x8000, 0x00e00000),
       (0x11f00000, 0x8000, 0x00f00000), (0x80000000, 0x20000, None))
PSC0, PSC1, MDSTAT, MDCTL, PTCMD, PTSTAT = 0x01c10000, 0x01e27000, 0x800, 0xa00, 0x120, 0x128
KICK0R, KICK1R, HOST1CFG = 0x01c14038, 0x01c1403c, 0x01c14044
SYSTEM_AT, SYSTEM_AREA = 0x40000, 0x400000      # SYSTEM's place in flash device 0 (docs/05-bootloader.md)
PARK = 0x8001ffe0                               # the held CPU spins here: the last 32 bytes of shared RAM
STUB = 0x8001fc00                               # release()'s branch stub for an unaligned entry
# BOOT 1.0.17 (the A4 dump), from docs/05-bootloader.md and the traces in README.md "Running the bootloader".
BOOT_1_0_17 = dict(entry=0xc70a1160, pend=0xc70a46b0, power_on_check=0xc708f92c, power_on_check_return=0xc7089f70,
                   sleep=0xc7093840, failed_flag=0xc707444a)
# The teardown of Enaga's PRU experiment STEP 9 (its tests/apps/pru/app.cpp), as register writes with the DSP held.
TEARDOWN_PSC1, TEARDOWN_PSC0, TEARDOWN_LAST = (7, 1, 10), (5, 9, 1, 0), (12,)


def system_image(update):
    """The `mmtd` SYSTEM image of an update file (.bin or official .zip), with its install marker cleared as the
    bootloader's updater leaves it in flash."""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import sonicware_integrity as integrity
    finally:
        sys.path.pop(0)
    (_, data), = integrity.inputs([Path(update)])
    images = [image for image in integrity.parse(data) if image.tag == "mmtd"]
    if len(images) != 1:
        raise ValueError("expected one SYSTEM (mmtd) image in the update file")
    image = bytearray(data[images[0].offset:images[0].offset + images[0].size])
    if len(image) > SYSTEM_AREA:
        raise ValueError("the SYSTEM image is larger than its 4 MiB flash area")
    struct.pack_into("<I", image, 12, struct.unpack_from("<I", image, 12)[0] & ~1)
    return bytes(image)


class Bootloader:
    def __init__(self, dump=DUMP, sections=SECTIONS, system=None, erase_system=False, card=None, work=WORK,
                 power_held=True, verbose=False):
        dump, sections = Path(dump), Path(sections)
        if not dump.is_file() or not (sections / "manifest.json").is_file():
            raise ValueError(f"needs a flash dump ({dump}) and its extracted bootloader ({sections}); see the module text")
        manifest = json.loads((sections / "manifest.json").read_text())
        self.entry = manifest["entry"]
        self.known = BOOT_1_0_17 if self.entry == BOOT_1_0_17["entry"] else None
        flash = bytearray(dump.read_bytes())
        if len(flash) != 0x2000000:
            raise ValueError("expected a 32 MiB dump: flash device 0, then device 1")
        if system is not None or erase_system:
            flash[SYSTEM_AT:SYSTEM_AT + SYSTEM_AREA] = b"\xff" * SYSTEM_AREA
        if system is not None:
            image = system_image(system)
            flash[SYSTEM_AT:SYSTEM_AT + len(image)] = image
        self.verbose = verbose
        self.cpu = cpu = CPU(work)
        cpu.enable_board(profile=2)
        for address, size, alias in RAM:
            cpu.map(address, size, 7)
            if alias is not None:
                cpu.alias(alias, address, size)
        for path in sorted(sections.glob("section-*.bin")):
            cpu.write(int(path.stem.split("-")[2], 16), path.read_bytes())
        cpu.nor_load(0, bytes(flash[:0x1000000]))
        cpu.nor_load(1, bytes(flash[0x1000000:]))
        if card is not None:
            cpu.sd_load(Path(card).read_bytes())
        for bank, pin in ((3, 14), (3, 15), (3, 12), (3, 10), (5, 2), (5, 0), (5, 5), (5, 4), (5, 7), (5, 8)):
            cpu.gpio_input(bank, pin, True)                 # the encoders at rest
        cpu.gpio_watch(4, 11)
        cpu.reset(self.entry, return_address=None)
        self.power_key(power_held)
        self.origin = 0                                     # the cycle times are counted from: the last (re)start
        self.events, self.waits, self.sleeps = [], [], []
        self._frames, self._picture, self._trace, self._in_system = 0, None, 0, False
        self._returns, self._held, self._parked = set(), None, None
        self.note("bootloader entry")

    # -- time and the timeline ------------------------------------------------------------------------------
    def seconds(self, cycle=None):
        return ((self.cpu.state()["cycles"] if cycle is None else cycle) - self.origin) / (1000 * MS)

    def note(self, what, cycle=None):
        self.events.append((round(self.seconds(cycle), 4), what))
        if self.verbose:
            print(f"  {self.seconds(cycle):9.4f} s  {what}", flush=True)

    def at(self, what):
        """When the first event containing `what` happened since the last (re)start, in seconds, or None."""
        return next((time for time, text in self._since_start() if what in text), None)

    def _since_start(self):
        last = max((i for i, (_, text) in enumerate(self.events) if text.startswith(("bootloader entry", "released"))),
                   default=0)
        return self.events[last:]

    # -- the board from outside ------------------------------------------------------------------------------
    def read32(self, address):
        return struct.unpack("<I", self.cpu.read(address, 4))[0]

    def write32(self, address, value):
        self.cpu.write(address, struct.pack("<I", value & 0xffffffff))

    def power_key(self, held):
        self.cpu.gpio_input(3, 0, not held)                 # GP3[0], low while POWER is held

    def power_hold(self):
        """True while GP4[11] is an output driven high (False with the GPIO module off: every pin an input)."""
        if self.read32(PSC1 + MDSTAT + 4 * 3) & 0x3f != 3:
            return False
        return bool(self.read32(0x01e26064) >> 11 & 1) and not self.read32(0x01e26060) >> 11 & 1

    def failed(self):
        """BOOT 1.0.17's "no SYSTEM started" flag (0xC707444A), or None for another bootloader."""
        return bool(self.cpu.read(self.known["failed_flag"], 1)[0]) if self.known else None

    # -- running --------------------------------------------------------------------------------------------
    def trace_waits(self, enabled=True):
        """Record BOOT 1.0.17's timed waits (waits: start, handle, timeout in ticks, caller, end, result: 1 timed
        out) and its sleeps (sleeps: start, ms, caller) other than the key scanner's 1 ms ones."""
        if not self.known:
            raise ValueError("wait tracing knows only BOOT 1.0.17")
        for name in ("pend", "sleep", "power_on_check_return"):
            self.cpu.breakpoint(self.known[name], enabled)
        if not enabled:
            for address in self._returns:
                self.cpu.breakpoint(address, False)
            self._returns.clear()

    def _breakpoint(self, state):
        cpu, pc, r = self.cpu, state["pc"], state["registers"]
        if self.known and pc == self.known["pend"]:
            self.waits.append([self.seconds(), r["a4"], r["b4"], r["b3"], None, None])
            if r["b3"] not in self._returns:
                self._returns.add(r["b3"]); cpu.breakpoint(r["b3"])
        elif self.known and pc == self.known["sleep"]:
            if r["a4"] != 1:
                self.sleeps.append((self.seconds(), r["a4"], r["b3"]))
        elif self.known and pc == self.known["power_on_check_return"]:
            self.note(f"power_on_check returned {r['a4']}")
        if pc in self._returns:
            for wait in reversed(self.waits):
                if wait[3] == pc and wait[4] is None:
                    wait[4], wait[5] = self.seconds(), r["a4"]
                    break
        cpu.breakpoint(pc, False); cpu.run(1); cpu.breakpoint(pc)

    def run(self, ms, until=None):
        """Run for `ms` of emulated time, or until `until(self)` is true (checked every millisecond). Returns
        "time", "until", or the fault's text."""
        cpu = self.cpu
        end = cpu.state()["cycles"] + int(ms * MS)
        while cpu.state()["cycles"] < end:
            try:
                state = cpu.run(min(MS, end - cpu.state()["cycles"]))
            except CoreFault as fault:
                self.note(f"fault: {fault}")
                return str(fault)
            if state["status"] == "breakpoint":
                self._breakpoint(state)
            elif state["status"] != "budget":
                self.note(f"stopped: {state['status']} at {state['pc']:#010x}")
                return state["status"]
            self._observe(state)
            if until is not None and until(self):
                return "until"
        return "time"

    def _observe(self, state):
        frame, oled = self.cpu.oled_frame()
        if oled["complete_frames"] != self._frames:
            self._frames = oled["complete_frames"]
            if frame != self._picture:
                self._picture = frame
                self.note(f"display: new picture ({sum(1 for byte in frame if byte)} bytes lit)")
        rows, self._trace = self.cpu.gpio_trace(self._trace)
        for row in rows:
            if (row["bank"], row["pin"]) == (4, 11):
                self.note(f"power hold GP4[11] driven {'high' if row['high'] else 'low'}", row["cycles"])
        in_system = 0xc0000000 <= state["pc"] < 0xc7000000 and self._held is None
        if in_system and not self._in_system:
            self.note(f"running SYSTEM (pc {state['pc']:#010x})")
        self._in_system = in_system

    # -- the local reset ------------------------------------------------------------------------------------
    def hold(self):
        """PSC0 MDCTL15 LRST low: the DSP is held in local reset. Board time goes on (run() still works); the
        peripherals, memory and the megamodule's registers stay as they are."""
        if self._held is not None:
            raise ValueError("the DSP is already held")
        self._held = self.read32(PSC0 + MDCTL + 4 * 15)
        self.write32(PSC0 + MDCTL + 4 * 15, self._held & ~0x100)
        self._parked = self.cpu.read(PARK, 32)
        self.cpu.write(PARK, struct.pack("<8I", 0x00000010, 0x00008000, 0, 0, 0, 0, 0, 0))   # b .S1 self; nop 5
        self.cpu.local_reset(PARK)
        self._in_system = False
        self.note("DSP held in local reset")

    def module_off(self, psc, modules, state=0):
        """Move the modules that are on (Enable) to `state` (0 SwRstDisable), as one PTCMD transition."""
        on = [m for m in modules if self.read32(psc + MDSTAT + 4 * m) & 0x3f == 3]
        for module in on:
            self.write32(psc + MDCTL + 4 * module, (self.read32(psc + MDCTL + 4 * module) & ~0x1f) | state)
        if on:
            self.write32(psc + PTCMD, 1)
            self.run(0.01)
            if self.read32(psc + PTSTAT) & 1:
                raise RuntimeError("the PSC transition did not finish")
        return on

    def teardown(self):
        """STEP 9's teardown, with the DSP held: no new or pending DMA events; McASP0, USB0, SPI1, MMC/SD0, UART0
        and EDMA3 to SwRstDisable; TIMER64P0 and TIMER64P2 stopped and in reset; UART1 last. SPI0, GPIO, DDR2 and
        the PRU's module are left as they are. (The model resets every one of these but USB0: its registers stay.)"""
        if self.read32(PSC0 + MDSTAT) & 0x3f == 3:
            for offset in (0x1028, 0x1008, 0x1040, 0x1070):                   # EECR, ECR, SECR, ICR
                self.write32(0x01c00000 + offset, 0xffffffff)
            self.run(1)
        self.module_off(PSC1, TEARDOWN_PSC1)
        self.module_off(PSC0, TEARDOWN_PSC0)
        for address in (0x01c20020, 0x01c20024, 0x01f0c020, 0x01f0c024):     # TCR, TGCR of TIMER64P0 and P2
            self.write32(address, 0)
        self.module_off(PSC1, TEARDOWN_LAST)
        self.note("teardown done")

    def release(self, entry=None):
        """HOST1CFG set to `entry` (default: the bootloader's own entry) and LRST high again: the CPU starts
        there with its registers at reset. Times are counted from here on."""
        if self._held is None:
            raise ValueError("the DSP is not held")
        entry = self.entry if entry is None else entry
        if entry & 0x3ff:
            # HOST1CFG holds bits 31-10 of the address (SPRUH79C 10.5.6), and the bootloader's entry is not one:
            # go through a stub in shared RAM. mvkl/mvkh entry,b0; b .S2 b0; nop 5.
            self.cpu.write(STUB, struct.pack("<8I", (entry & 0xffff) << 7 | 0x2a, (entry >> 16) << 7 | 0x6a,
                                             0x00000362, 0x00008000, 0, 0, 0, 0))
            entry = STUB
        self.write32(KICK0R, 0x83e70b13); self.write32(KICK1R, 0x95a4f1e0)
        self.write32(HOST1CFG, entry)
        self.run(0.1)
        self.cpu.write(PARK, self._parked)
        self.write32(PSC0 + MDCTL + 4 * 15, self._held | 0x100)
        self._held = None
        self.cpu.local_reset(entry)
        self.origin = self.cpu.state()["cycles"]
        self.waits.clear(); self.sleeps.clear()
        self.note(f"released at {entry:#010x}")

    def close(self): self.cpu.close()
    def __enter__(self): return self
    def __exit__(self, *_): self.close()


def report(boot, title):
    print(title)
    for time, text in boot._since_start():
        print(f"  {time:9.4f} s  {text}")
    if boot.sleeps:
        print("  sleeps (ms at s): " + ", ".join(f"{ms} at {time:.4f}" for time, ms, _ in boot.sleeps))
    groups = {}
    for start, handle, timeout, caller, end, result in boot.waits:
        outcome = "still waiting" if end is None else "TIMED OUT" if result else "signalled"
        group = groups.setdefault((caller, handle, timeout, outcome), [0, start, 0.0])
        group[0] += 1
        group[2] = max(group[2], (boot.seconds() if end is None else end) - start)
    for (caller, handle, timeout, outcome), (count, first, longest) in groups.items():
        print(f"  waits from {caller:#010x} on {handle:#010x}, timeout {timeout} ticks: {count}, first at {first:.4f} s, "
              f"longest {longest * 1000:.1f} ms, {outcome}")
    failed = boot.failed()
    print(f"  at the end: power hold {'on' if boot.power_hold() else 'OFF'}"
          + ("" if failed is None else f", failed-boot flag {'set' if failed else 'clear'}"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dump", type=Path, default=DUMP, help="32 MiB flash dump (device 0, then device 1)")
    parser.add_argument("--sections", type=Path, default=SECTIONS, help="analysis/ais_extract.py's output folder")
    parser.add_argument("--system", type=Path, help="update file whose SYSTEM replaces the dump's")
    parser.add_argument("--erase-system", action="store_true", help="leave the SYSTEM area erased")
    parser.add_argument("--card", type=Path, help="SD card image for the SYSTEM that boots")
    parser.add_argument("--run-ms", type=float, default=1500, help="emulated time for the boot (default 1500)")
    parser.add_argument("--release-power-ms", type=float, default=1000, help="when POWER is let go (default 1000)")
    parser.add_argument("--reenter", nargs="?", const="entry", metavar="ADDRESS",
                        help="then restart the DSP through a local reset at ADDRESS (default: the bootloader's entry)")
    parser.add_argument("--after-ms", type=float, default=3000, help="how long SYSTEM runs before the re-entry")
    parser.add_argument("--no-teardown", action="store_true", help="re-enter with every peripheral left running")
    parser.add_argument("--reenter-ms", type=float, default=4000, help="emulated time after the release")
    args = parser.parse_args(argv)
    try:
        boot = Bootloader(args.dump, args.sections, args.system, args.erase_system, args.card)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    with boot:
        if boot.known:
            boot.trace_waits()
        boot.run(min(args.release_power_ms, args.run_ms))
        boot.power_key(False)
        boot.run(max(0, args.run_ms - args.release_power_ms))
        report(boot, "Power-on (times from the bootloader's entry; the boot ROM's own time is not included)")
        if args.reenter is None:
            return 0
        if boot.known:
            boot.trace_waits(False)
        boot.run(args.after_ms)
        boot.power_key(True)
        boot.run(5)
        boot.hold()
        if not args.no_teardown:
            boot.teardown()
        boot.release(None if args.reenter == "entry" else int(args.reenter, 0))
        if boot.known:
            boot.trace_waits()
        boot.run(args.reenter_ms)
        report(boot, f"Re-entry through a local reset, {'no teardown' if args.no_teardown else 'after the teardown'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

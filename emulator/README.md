# SmplTrek emulator

An emulator for the SmplTrek's TI C6748 DSP and its board, built to run the unmodified stock
firmware. The [C++ C674x core](core/README.md) executes original DSP binaries, instruction by
instruction and cycle by cycle, with models of the board's peripherals: timers and interrupts,
EDMA, SPI1 and the OLED panel, I2C0 and the TLV320AIC3106 codec, McASP0 audio, MMC/SD with a FAT
card image, the SPI NOR flash, UART1 to the panel MCU, UART0 with a MIDI IN sender and timestamped
MIDI OUT, USB0 as a device with a scripted USB 2.0 host (full or high speed), and the GPIO key matrix, encoders and SYNC pins. It runs SmplTrek, Lofi-12 XT and CyDrums updates (one board, the same panel) and a linked
DSP program (ELF) you supply. It starts where the bootloader hands over to the SYSTEM image; the
unit's own bootloader can be run too, from a flash dump you supply ([Running the bootloader](#running-the-bootloader-2026-12-02)). The emulator builds no firmware of its own, and no Sonicware code is
in this repository: download the updates into `firmware/` (layout in `firmware/README.md`).

Requirements: Linux, Python 3.10 or newer and a C++20 host compiler (`g++` or `clang++` on the
path, or `CXX`). Decoding new code pages needs the patched `tic6x-elf-objdump` under
`tools/tic6x/bin` (build it with `tools/toolchain/build_tic6x_*.sh`). Commands below run from the
repository root; generated files (core build, caches, cards, reports) go to the ignored
`work/emulator/`, and most scripts take `--work` to use another folder.

## Run the stock firmware

Interactive panel, at real-time pace:

```sh
python3 -B emulator/stock_ui.py                       # SmplTrek 3.2.174 from firmware/
python3 -B emulator/stock_ui.py --card card.img --flash flash.img
python3 -B emulator/stock_ui.py --profile lofi12 --firmware firmware/lofi12/<update>.zip
```

Open **http://127.0.0.1:8766**: live display, every button, the five encoders, the pads, the panel
LEDs and 48 kHz audio (press **Enable audio**). Start-up to the sequencer takes about four guest
seconds. The panel compiles hot guest code to host code in the background, and with it a generated
song plays at about 1.2× real time on the development host; heavier projects run late, never
wrong. Details: [Stock firmware panel](#stock-firmware-panel).

Headless, with a JSON report (hashes, checkpoints, CPU state, recent MMIO), the display as
`frame.png` and the audio as `audio.wav`:

```sh
python3 -B emulator/stock.py --cycles 250000000 --until-frame        # stop at the first frame
python3 -B emulator/stock.py --cycles 1800000000 --reserved-low-writes
```

`stock.py` is strict by default: anything not modelled, and any access the unit was not measured
for, stops with a diagnostic. The stock SmplTrek start-up stops that way at cycle 1,333,972,500, at
a null-pointer byte store to `0x00000008` in USB audio class setup
([USB investigation](usb-investigation.md)); `--reserved-low-writes` discards such stores, as the
unit does (measured in device session M2, `experiments/sessions/M2-bench.md`), and start-up then
reaches the sequencer by cycle 1.5 billion. `--reserved-low-reads` applies the measured rule for
reads of reserved low memory (needed by CyDrums from its start, and by Lofi-12 XT with a card). The
panel enables both unless `--strict` is given. `--card` and `--flash` take private copies of an SD
card image and a 32 MiB flash image; `card_image.py`, `flash_image.py` and `project_card.py` build
them. Details: [Stock runs in detail](#stock-runs-in-detail).

## Run your own program

```sh
python3 -B emulator/custom.py --elf path/to/program.elf
python3 -B emulator/custom.py --elf program.elf --cycles 372000000 --break main --watch status_word \
    --card work/emulator/cards/card.img --export-card
```

The input is a linked little-endian ELF32 C6000 executable whose sections lie in the RAM the stock
bootloader hands over (DDR2 at `0xC0000000`, L2, L1P/L1D or shared RAM). Execution starts at the ELF
entry with no stack set up. The board, the strict stops and the report are the stock runner's.
Details, including link constraints: [Custom DSP programs](#custom-dsp-programs). A complete update
in the stock container format (for example one resealed with `tools/sonicware_integrity.py`) runs
through `stock.py --firmware` or `stock_ui.py --firmware` instead.

## What is and isn't modelled

Modelled, from TI's manuals ([SPRUFE8B](https://www.ti.com/lit/ug/sprufe8b/sprufe8b.pdf) for the
CPU, [SPRUH79C](https://www.ti.com/lit/ug/spruh79c/spruh79c.pdf) for the peripherals) and checked
against the stock firmware's behaviour:

- **CPU:** the whole C674x instruction set (fixed and floating point, compact packets, SPLOOP
  hardware loops with reload and interrupts, `IDLE`, exceptions), pipeline delays, branch delay
  slots and interrupts inside multicycle NOPs. A second, independent simulator
  (`analysis/c6sim.py`) is the reference; compiled C from TI's cl6x and from GCC is run in both and
  compared with the host ([CPU model](#cpu-model-loops-compiled-c-and-the-instruction-set)).
- **Board:** interrupt event routing, PSC, pin mux, GPIO, the four timers, EDMA3, SPI0 (NOR) and
  SPI1 (OLED), I2C0 and the codec's control registers, McASP0 and its DMA ring, MMCSD0 with PIO and
  EDMA (SD 2.0 SDSC, single and multiblock), UART0 (MIDI DIN) and UART1, the SYNC IN and SYNC OUT
  pins ([MIDI and SYNC](#midi-and-sync-2026-11-20)), TIMER64P1's watchdog mode
  ([Hardware watchdog](#hardware-watchdog-2026-11-30)), USB0 as a full- or high-speed device with a scripted
  host ([USB device](#usb-device-and-scripted-host-2026-11-20)), the DDR controller's status registers, and the cache control registers
  (memory is coherent). One guest clock drives everything: 372 MHz CPU, 24 MHz timer 0/1 input.
- **Unit measurements** from device sessions M1 to M3 (`experiments/README.md`): misaligned
  accesses, the USB reserved words, EMIFA stores, the cache hand-off state, reserved low-memory
  reads and stores, the reciprocal-estimate tables, and the panel MCU's report stream (order and
  rate) ([Bench results applied](#bench-results-applied)).

Not modelled, or modelled from assumption:

- the PRUs' interrupt controller, pins, SCAN and SLP (the cores, memories and control registers are:
  [The PRUs](#the-prus-2026-12-03));
- the boot ROM and its AIS stream (a run starts from a hand-off state, or from an assumed power-on state when
  it runs the bootloader: [Running the bootloader](#running-the-bootloader-2026-12-02));
- analogue audio (codec analogue stages, gain knobs), physical channel routing beyond the
  headphones check in M1 (even words = left, HW-61), and key bounce, ghosting and settling;
- the panel MCU beyond its analogue report stream: no `A1` version reply, no jitter or bursts, an
  untouched pad reads 0 (0 to 4 on the unit);
- SD erase, SDIO and hot-plug; NOR program/erase timing and the part number; USB
  DMA traffic, high speed and host mode; DMA accesses to reserved memory; cache timing (misses can be counted, not charged:
  [Data cache model](#data-cache-model-2026-12-04));
- the places where the model continues with an unmeasured value, listed in
  [What the model assumes without stopping](#what-the-model-assumes-without-stopping).

An emulator result never upgrades a claim to `observed-device` in `claims.json`; electrical
behaviour, exact panel timing, physical routing and performance need the unit.

## Test

```sh
python3 -B emulator/tests/verify.py                # every check, in parallel (about 8 minutes on 16 cores)
python3 -B emulator/tests/verify.py --tier fast    # while editing (about 2 minutes)
python3 -B -m unittest discover -s emulator/tests -p "test_*.py"
```

The unit tests use only source-built and synthetic inputs; those that assemble or compile guest
code need the DSP toolchain under `tools/tic6x/bin` and skip without it. The stock checks
(`tests/stock_*.py --conditional`) need the updates under `firmware/` and skip without them; each
compares display, audio, card traffic and faults with a saved result under `tests/fixtures/`.
Details: [Validation](#validation).

The rest of this page is the detailed record, with the date each result was obtained. Throughput
figures from before the fast-forward work of 2026-11-15 are kept in
[the performance notes](performance-investigation.md#throughput-history-2026-11-14-to-2026-11-15).

## Stock runs in detail

`stock.py` verifies the container CRCs, loads the original SYSTEM sections, and executes the original
entry without guest function hooks. Unsupported behaviour stops with a diagnostic. The report,
`work/emulator/stock/result.json` (or `--output`), holds hashes, reached checkpoints, CPU state and
recent MMIO; `frame.bin` and `frame.png` are written beside it, and `--until-frame` stops after the
first complete stock frame (the SmplTrek splash, visually inspected). Budget exhaustion alone is not
a boot result. The runner accepts up to ten billion cycles and records throughput over each
execution window. It holds the power key for 600 guest milliseconds to exercise the stock power-on
sequence; `--power-held-ms 0` starts with the key released.

**Start-up on the empty-card, erased-flash profile (SmplTrek 3.2.174).** MMC/SD controller
initialisation completes with an empty socket, settings are read from SPI NOR through EDMA, the
codec is configured through its real I2C ISR, and the audio-render task runs through clocked
McASP/EDMA. A three-second start-up delay follows (`tests/stock_smoke.py --startup-delay` checks it
completes with audio still active). Then, at cycle 1,333,972,500, USB audio class setup writes the
vendor ID through a null descriptor pointer: a byte store to `0x00000008`, PC `0xc162a4f0`. It
loads the pointer from `0xc16ecfd4 + 48`, which is zero in the independently decoded copy-table
data and stays zero through all 147 guest constructors. Composite setup updates its own valid
descriptor first; the audio class's descriptor and configuration pointers are both null, and the
same initialised fields and store pattern occur in 1.0.65, 3.0.148 and 3.2.174: a longstanding
composite-class adaptation fault in the firmware. TI's
[C6748 datasheet, section 3.4](https://www.ti.com/lit/ds/symlink/tms320c6748.pdf) calls reserved
accesses potentially undefined, so the model does not guess: strict mode stops there, and
`python3 -B emulator/usb_probe.py` reproduces the fault and its pointer trace
([USB investigation](usb-investigation.md)). Neither a guest patch nor RAM at address 0 has been
added.

`--reserved-low-writes` discards CPU stores to reserved low memory, without mapping RAM there, as
the unit does (M2, rows W1-W3: such stores store nothing and raise nothing). The six stores of USB
setup are logged. The two USB status reads that follow (`0x01e0080c`, `0x01e0084c`) return 0 and the
stores of 0 to `0x01e00808` and `0x01e00848` are ignored, as measured in session M1 (row I5); this is
built in. `tests/stock_smoke.py --usb-reset` checks USB0's reset and PHY clock-good polling.

```sh
python3 -B emulator/tests/stock_boot.py --conditional
```

With the low-store option the unmodified start-up routine returns at cycle 1,372,170,255 and the
sequencer screen is visible by cycle 1.5 billion. The check then verifies USB return, the codec
unmute, PLAY/STOP scanning, FUNC+HOME, VALUE encoder navigation, changing METRONOME through the guest
UI and returning home. It sends synthetic MCU-info and pad press/release bytes through UART1 and
checks the values the original parser stores; these are test inputs, not an emulated MCU reply.
Reports, raw frames and PNGs are under `work/emulator/stock-boot/`. Reports mark such runs
`conditional_execution: true`, with no guest hooks. Digital output is silent in this empty-project
profile. See [the boot investigation](boot-investigation.md).

**Other images (2026-11-16, start-up only).** SmplTrek 1.1.72 through 3.2.174 reach the same
sequencer screen with the low-store option; 1.0.65 stops at a low read after its splash screen.
`stock.py --profile lofi12 --firmware firmware/lofi12/<update>.zip` runs a CRC-checked Lofi-12 XT
image on the same board model: all three releases draw their splash screen and, with no card, reach
"INSERT CARD!". With a card they stop at a low read (`0x10`) unless `--reserved-low-reads` is given.

`--profile cydrums` (2026-11-18) accepts the two CyDrums updates, 1.1.84 and 2.0.97 beta: their
checksum seeds were confirmed when the second release recovered the same two as the first
(`tools/sonicware_integrity.py`). The profile is the checksum profile and nothing else: CyDrums runs
on the same board model. Both releases stop 0.6 s after start at a read of address 0, with or
without a card, so `stock.py` needs `--reserved-low-reads` for them, as `stock_ui.py` has by
default. With it both reach their main screen with a card built from the 1.1.84 card contents
(`stock_ui.py --profile cydrums --labels drum --firmware firmware/cydrums/<update>.zip --card <image>`);
whether 2.0 expects other card contents was not looked into. No CyDrums unit has been compared with
any of this.

**Liven apps (2026-12-09).** `liven.py` runs the six Liven products' apps on their own board model (board profile 3):
flash on SPI1 CS0, the 64-key matrix on GP0, GP4 and GP5, the LED matrix on GP6 and GP1, the McASP as clock master at
48 or 32 kHz, and the serial ADC with its multiplexer ([doc 15](../docs/15-liven.md) C).

```sh
python3 -B emulator/liven.py --seconds 5
python3 -B emulator/liven.py --backup CAPTURE.syx --export OUT.syx
```

- **Compared with a unit:** Bass&Beats 1.1.27 with a unit's backup as its flash, put in backup mode and told to
  export, sends the same 7,070,513 bytes on MIDI OUT as that unit did. This covers the start-up path, the keys, the
  flash reads, the SysEx framing and the CRC. It says nothing about audio, the display or timing.
- **Seen but not compared:** all six apps run 4 guest seconds with audio and no fault on erased flash. Bass&Beats reads low memory 135 times on the way, probably because its PRESET image is missing.
- **Not modelled:** the Liven boot loader (no file holds it), the encoder, POWER, and SYSTEM updates. Pots read
  mid-scale and the battery full. The DSP runs at the SmplTrek's 372 MHz where the unit's is probably 192 MHz, so MIDI
  and SPI run 1.94 times fast and CPU load reads low: no performance figure from this model applies to a Liven.
- **So it cannot say** whether the boot loader accepts a file, or that a converted app runs on a unit.

Tests: `tests/test_liven.py` (skipped without the update file or the backup) and the key matrix in `tests/test_board.py`.

**Flash.** Stock mode defaults to two erased 16 MiB SPI NOR chips. Supply a local 32 MiB image with
`--flash /path/to/flash.img` (CS0 then CS1); the runner copies it into private memory. Guest writes
affect only that copy. `--export-flash` saves `flash.img` beside the report. The report records the
input hash and per-chip transactions, bytes read, completed programs/erases and WIP/WEL status.
The physical flash part number and real program/erase timing are not modelled.

**Card.** `stock.py --card /path/to/card.img` inserts a private SD 2.0 SDSC image (a power-of-two size
from 2 MiB to 1 GiB). `card_image.py --size-mb 128 --long-names --tree FOLDER` builds one from a
folder; `--long-names` writes VFAT long names (ASCII only), which the default 8.3 builder refuses.
`--export-card` saves the private state beside the report. The controller supports identification,
synthetic CID/CSD, byte-addressed single/multiblock reads/writes and a clocked 64-byte FIFO with PIO
or EDMA service; MMCST0 clears every read status flag on read, as TI specifies. EDMA channels 16/17
handle reads/writes, including short final transfers. Since 2026-12-04 the card has high-speed mode (SD
Physical Layer 2.00, 4.3.10): CMD6 reports it, a CMD6 switch with function 1 of group 1 selects it, the CSD's
TRAN_SPEED then reads `0x5A`, and CMD0 returns the card to default speed. A data transfer clocked faster than
the mode allows (25 MHz, or 50 MHz in high speed) stops the run; the memory clock is 186 MHz / (2 x (CLKRT + 1)),
so CLKRT 3 (23.25 MHz) is the fastest at default speed and CLKRT 1 (46.5 MHz) in high speed.
`cpu.sd_clock_limit(False)` turns the check off; `cpu.sd_state()["high_speed"]` says which mode the card is in.
The card answers CMD55 only with RCA 0 before CMD3 (idle, ready and ident, so after every CMD0) and
only with its published RCA (1) after; any other address gets no response, a command timeout.
Erase, SDIO and hot-plug are not modelled. The empty socket is the default.

**Audio output.** Both `stock.py` and `custom.py` export `audio.wav` alongside `audio.pcm32`. The WAV
holds the captured signed 32-bit words at 48 kHz; its two channels are McASP slots 0 and 1.
Incomplete stereo frames at the rolling capture's edges are trimmed and recorded in the report. No
gain or analogue codec processing is applied. The capture window holds up to 65,536 words (about
0.683 seconds), not the whole run. `audio.pcm32` is little-endian, alternating raw slots 0/1; the
report records the first slot, cycles and counts so truncated captures can be aligned.

**Audio input.** `stock.py --cycles 250000000 --audio-input /path/to/adc.pcm32 --loop-audio-input`
supplies digital ADC data: raw little-endian 32-bit slot pairs at 48 kHz, up to 64 MiB, copied
privately before the first RX slot. Words are signed sample bits as delivered by the codec, with no
host resampling, gain or analogue filtering. EOF supplies zeros unless looping is selected.
Consumption follows modelled receive clocks, beginning with slot 0. Reports record the source hash,
loop/position, consumed words, padding and nonzero receive counts. `performance.py` accepts the
same options. `tests/stock_smoke.py --audio-input` creates a two-slot +0.125/-0.25 fixture and
checks its passage through original RX DMA and stock input processing: the guest first programs a
short 255-word RX descriptor, then repeating 256-word ping/pong descriptors, so the short one
changes the stream's pair phase; both settled buffers and both floating-point planes keep the
distinct signs and the 2:1 level ratio. Stock's monitor output is silent in that start-up window.

## Stock checks

`python3 -B emulator/tests/stock_midi.py --conditional` checks the MIDI and SYNC models against
3.2.174; what it drives and what it found are under [MIDI and SYNC](#midi-and-sync-2026-11-20).
`python3 -B emulator/tests/stock_usb.py --conditional` plugs a host into 3.2.174, enumerates it and
exchanges USB MIDI ([USB device](#usb-device-and-scripted-host-2026-11-20)).
`python3 -B emulator/tests/stock_usb_audio.py --conditional` streams USB audio both ways with 3.2.174
(same section, "Isochronous streams").

`python3 -B emulator/tests/stock_survey.py --conditional` repeats the start-up survey above as a
regression check: all thirteen SmplTrek, Lofi-12 XT and CyDrums updates, each with no card and with a blank
card, booted and given MIXER and HOME. The display after each stage, the audio output, the card traffic and any
fault must match `tests/fixtures/stock_survey.json`; `--record` rewrites that file. Faults that are
expected (1.0.65, Lofi-12 XT with a card, and CyDrums always) are recorded there with their
instruction and cycle, so a change in either direction shows up. All nine are reads of reserved low
memory, so each is run again with `--reserved-low-reads` as a separate saved result (since
2026-11-17): with that assumption 1.0.65 reaches its sequencer, the three Lofi-12 XT releases their
main screen, and the two CyDrums releases run through all three stages with no fault.
`--blocks` repeats the 35 runs with compiled blocks against the same interpreter results (about ten
minutes, most of it host compilation).

`python3 -B emulator/tests/stock_fuzz.py --conditional --seeds 6 --seconds 20` is a soak with
seeded random panel input (keys, FUNC chords, knob detents, pad hits) on 3.2.174 with a blank card.
Each seed runs on the interpreter and with compiled blocks; the two must end in the same CPU state,
display, audio, card contents and device trace, and a guest fault is reported with the inputs that
preceded it.
`--samples` starts the soak from a card with four WAV files in the sample pool.
`--project FUNK` starts it from a generated project card with the factory-like flash (see below), so
the random input also reaches playback of a real song, saving and loading.
`--reserved-low-reads` applies the measured low-read rule ([Bench results applied](#bench-results-applied)),
so that a seed goes on past the strict faults on such reads; the default stays strict.

A longer soak on 2026-11-18, 60 guest seconds a seed with the panel stream unless noted, seeds
100 upward, after the change to interrupts inside multicycle NOPs:

| Starting card | Seeds | Inputs applied | Interpreter and blocks agree | Guest faults |
| --- | --- | --- | --- | --- |
| blank, strict | 12 | 10,953 | 12 | 1 |
| four samples, strict | 6 | 5,349 | 6 | 1 |
| four samples, low reads | 16 | 15,224 | 16 | 0 |
| FUNK project, low reads | 12 | 11,386 | 12 | 0 |
| FUNK project, low reads, no stream | 6 | 6,626 | 6 | 0 |

Both faults are the known strict one, a read of address 8 at `0xc163ac44`. No audio underrun in
any seed. A seed of this length holds 0.9 GB to 1.9 GB, and twelve at once ran a 16 GB host out
of memory, the more so because each machine with compiled blocks started up to fifteen host
compilers. Since then the default number of machines is limited by the memory available when
the run starts, and programs that run several machines (`stock_fuzz.py`, `stock_survey.py`)
divide the CPUs among their host compilers. Eight project seeds of 60 seconds with those
defaults finished with 2.5 GB to spare at the lowest point, before the allowance per machine
was raised once more.

**Factory content and generated projects (2026-11-17).** `flash_image.py` builds a factory-like
flash image from the 2.0.129 update's preset content, so the stock firmware has its kits, sounds and
patterns instead of erased flash. `project_card.py --genre FUNK --seed 1` then builds a card with a
playable project:

- the stock firmware itself, run with that flash and a blank 256 MiB card, is driven through SYSTEM
  MENU > CARD > DUPLICATE PRESETS > DRUM KIT and writes the fifteen factory kits and their drum
  sounds (about 39 MB, cached under the work folder);
- `projects/make_config.mjs` writes a project `Config` from a seeded generated song, using the npm
  packages `smpltrek-builder` and `drum-pattern-engine` (MIT, by Alexander Schornberg), pinned in
  `projects/package-lock.json` and installed with `npm ci` into the work folder, not the repository.

It prints the `stock_ui.py --card ... --flash ...` command to open the result in the panel.
`python3 -B emulator/tests/stock_song.py --conditional` loads that project, presses PLAY and
checks ten guest seconds of playback against `tests/fixtures/stock_song.json` (display, audio, card
traffic); `--blocks` repeats it with compiled blocks. On this host the song plays at 0.6× real time
on the interpreter and 2.1× with compiled blocks, which the panel uses by default.

**A project with every track type (2026-11-16).**
`python3 -B emulator/tests/stock_multitrack.py --conditional` has the stock firmware build a
project through the emulated panel on a card that holds only the factory kits: the track-type dialog
makes two DRUM tracks (two kits, each with one of the kit's patterns), an INST and a MIDI track with
step-recorded notes, and an empty LOOP and SHOT track; PROJECT MENU > SAVE writes it. A second
machine then starts from the saved card, reloads the project and plays six guest seconds. The result
is compared with `tests/fixtures/stock_multitrack.json`; `--blocks` repeats all of it with compiled
blocks. Playback runs at 0.5× real time on the interpreter and 2.1× with compiled blocks on this host.

Only the DRUM tracks sound. Under the strict low-memory policy two firmware paths stop, and both
are firmware logic, not device state:

- **Assigning a sample (LOOP and SHOT tracks).** OK on a file name in SAMPLE POOL reads through a
  null object (`0xc16166a0`, address `0xc`), with or without a preview running. `0xc1640b0c` asks
  whether a stream is playing (`0xc1625bf8`, state word at B14+884); when none is, it calls
  `0xc16262d0` with no stream, which passes the empty current-stream pointer (B14+880) plus eight to
  the getter. The check pins this stop.
- **Creating an INST track when the preset instruments are on the card** (DUPLICATE PRESETS > INST).
  The WAV chunk code near `0xc163a92c` reaches its `labl` case (the preset WAVs carry a
  `LIST`/`adtl`/`labl` chunk, "Marker 1"), sets A14 to zero (`mvk 0,a14` at `0xc163abec`) and copies
  14 bytes from that address (first read at `0xc163ac44`, address `0x8`). Where the copy ends up
  was not traced: an earlier note here said it is written into a WAV on the card, but saving the
  project writes only its `Config`, which names the preset WAV by path (checked 2026-11-17).
  Without the preset instruments the INST track is created with no instrument and stays silent.
  `python3 -B emulator/tests/stock_inst.py --conditional` pins this stop, then repeats the
  presses with `--reserved-low-reads`: the track gets A.Guitar.wav, two step-recorded notes play
  audibly, and the only low reads are the label copy's four, five times over
  (`tests/fixtures/stock_inst.json`; `--blocks` for compiled blocks).

Both stops are strict-policy results. What the firmware reads there on the unit was not measured
for these two code paths (the stock parts of sessions M1 to M3 were not run); the low-read option
applies the bench's general rule to them.

**Card-reader mode and the USB DMA set-up registers (2026-11-16).** SYSTEM MENU > CARD > CARD READER
programs the CPPI 4.1 DMA before any transfer: the endpoint mode register (`0x01E00010`), a generic
RNDIS size (`0x50`), transmit and receive channel configuration (`0x1800`-`0x187F`), the scheduler
control and table (`0x2000`, `0x2800`-`0x28FC`), the queue manager's linking RAM (`0x4080`-`0x4088`)
and a descriptor memory region (`0x5000`, `0x5004`). `core/usb.cpp` now holds these registers with
the field masks of SPRUH79C section 33.4; registers whose fields are write-only accept writes and
fault on reads, a channel teardown faults, and queues and revision registers stay
unimplemented. Since 2026-12-04 three status registers read 0, which is what they hold with no DMA traffic:
QMGR's PEND0 and PEND1, and the interrupt distributor's starvation status at `0x3200`, which SPRUH79C does not
list but TI's own driver reads on every USB interrupt in DMA mode (StarterWare 1.20.04.01 `cppi41dma.c`,
`CppiDmaGetINTD0Status`; cleared by a write of 3 to `0x3280`). CyDrums, which starts in card-reader mode with a
blank card, therefore survives a cable going in and enumerates as a mass-storage device (`2fd7:0009`, bulk
endpoints `0x81` and `0x02`, 512 bytes); it stops at its first command, when the firmware pushes a descriptor to
a queue (`0x01E0610C`). DMA traffic is not modelled (also not with the host of 2026-11-20), so nothing is transferred that way. `tests/test_usb.py` covers this.

The stock firmware does not reach that set-up under the repository's policy: it first writes zero
to the reserved offset `0x01E00808` (PC `0xc15e2264`), which still faults. In a study copy of the
core that discards that write and its twin at `0x848`, card-reader mode shows its page and CLR
leaves it again with these registers and no further gap.

`python3 -B emulator/tests/stock_project.py --conditional` verifies a complete stock project
persistence path on a private FAT card. Original UI input creates Project002, changes its tempo
from 120 to 121 BPM and confirms SAVE. An independent read-only FAT12/16 inspector checks the
guest's 5,924-byte CONFIG and project list. A fresh stock boot loads 121 BPM from the exported
card, with byte-identical CONFIG data and no changes to either input image. Reports and stage
frames are under `work/emulator/stock-project/`. This uses the low-store option;
no guest filesystem, allocation or UI function is hooked. See
[the storage regression](storage-investigation.md).

`python3 -B emulator/tests/stock_audio.py --conditional` verifies nonzero stock sample-pool
playback. It builds a private card with a two-second stereo PCM16 WAV, navigates the original UI
to its preview column, and checks the exact 750/1500 Hz output samples, stop/restart, a quieter
second half and the return to the first half on looping. Original filesystem, WAV reader, mixer,
EDMA and McASP code run without hooks. Reports, frames, raw captures and playable WAV snapshots
are under `work/emulator/stock-audio/`. It is a digital result: the analogue stages are not
modelled. Complete slot-0/1 frames show a one-frame source-channel offset, an open I2S/DMA phase
question. OK on a file name (the filename action) faults on a null-object read, described above
under the six-track project; the documented preview-column action works. See
[the audio investigation](audio-investigation.md).

`python3 -B emulator/tests/stock_smoke.py --sd-card` builds an empty FAT card and verifies that
the original stock driver/filesystem creates `SMPLTREK/PROJECT` and `SMPLTREK/POOL` through EDMA.
It stops at the minimum startup-delay checkpoint and exports the private image for inspection. With the generated
HELLO card, stock reads 36,936 bytes and writes 30,208 bytes by the time start-up reaches the USB
setup described above; the input image stays unchanged.

For a shorter scheduler/key-scan check, run `python3 -B emulator/tests/stock_smoke.py`; add
`--first-frame` to validate display transfer too.

`python3 -B emulator/tests/stock_smoke.py --storage` also checks 384 parameter bytes from NOR
chip 0, both 4096-byte settings sectors from chip 1 and the guest settings buffer, stopping before
the first I2C0 access. This proves the actual read path on erased backing, not a complete boot.

`python3 -B emulator/tests/stock_smoke.py --codec` verifies the 40 codec writes, 80 acknowledged
I2C data bytes, PLL/interface/routing registers and both ADC filter coefficient sets, stopping before
McASP0. The report includes the bounded codec write trace and register state.

`python3 -B emulator/tests/stock_smoke.py --audio` verifies stock audio-render task entry and
multiple McASP/EDMA blocks at a modelled 48 kHz with digital-silence input and zero under/overruns.

## CPU model: loops, compiled C and the instruction set

**Hardware loops: the SPLOOPW exit rule, reload, and interrupts (2026-11-16).** Checking the
remaining loop-buffer gaps against TI's manual and compiler found an error in a case that was
thought finished. An SPLOOPW ended on the current value of its condition register; SPRUFE8B 7.10.2
says the condition is read 3 cycles before the stage boundary, and TI's compiler depends on it. The
C loop `do { sum += *x++ * *y++; n -= m; } while (n >= 0);`, compiled by cl6x 8.5 with ii 3, returned
wrong sums in the reference simulator (37 of 1,360 compiled-C runs at `-O2`); with the rule
corrected in `analysis/c6sim.py`, in the core's interpreter and in its compiled loop code, all
six optimisation levels agree with the host. A static scan suggests about 47 of the 1,206 SPLOOPW
loops in SmplTrek 3.2.174 exit at a different boundary under the corrected rule. Whether any of
them changed a result the stock checks observe is in the list below.

The same work added what was refused before: a body ending in SPKERNELR, a reload with RILC = 0
(the invocation is skipped), and interrupts during a loop, which now drain the loop and pipe it up
again on return instead of waiting for it to finish (SPRUFE8B 7.13; details and remaining
differences in [the core documentation](core/README.md)). `tests/test_loops.py` runs each case in
the core and in the reference simulator, on assembled fixtures that include two loops copied from
cl6x output, and requests an interrupt at every cycle of ten loop cases in turn: the result must be
the uninterrupted one and cycle counts, registers and return address must match the reference. The
core and the reference were written from the same reading of the manual, so their agreement shows
consistent implementation, not a correct reading; the independent evidence is the compiled C (for
the exit rule) and the requirement that an interrupt changes no result.

What changed in the stock checks, each compared with the result saved before the change:

- The stock firmware takes interrupts inside loops: 546 of 19,983 over boot plus five seconds of the
  six-track project, with no fault.
- `stock_boot`, `stock_forward`, `stock_project`, `stock_audio` and both `stock_fuzz` runs pass
  unchanged. In `stock_survey`, 17 of 22 runs are identical; the other five stop at the same fault,
  PC and display, 67 to 1,334 cycles later (one of them has sent one more audio word by then).
- `stock_song`: audio and card traffic are bit-identical. The frames at 8 and 10 seconds differ in
  the output level meter only: sampled every 10 ms, the meter runs one step apart for about 600 ms
  from 7.7 seconds, and counter, scene and clips are the same. Either change alone leaves all
  frames identical, so this is the meter being read at a slightly different instant.
- `stock_multitrack`: build, saved project, frames and audio are identical; the pinned null read
  comes 12 cycles later. The INST-track null read (`0xc163ac44`) was retested and is unchanged.

The three saved results were recorded again on that basis. No observed display, audio or card
result changed because of the SPLOOPW rule, so none of the firmware stops listed above was an
artifact of it.

**TI-compiled C in the core (2026-11-16).** `python3 -B emulator/tests/compiled_c.py` builds the
functions of `analysis/c6sim_diff/tests.c` (58 then, 78 now) with TI's cl6x at six optimisation levels, runs
them in the core, once interpreted and once with compiled blocks, and compares every result with
the same C built by gcc for the host; `analysis/c6sim_diff.py` does the same for the reference
simulator. Before this the core met only two compiler-generated loops, both transcribed by hand.
The source gained 25 loop functions: trip counts from zero, 8, 16 and 32-bit elements, 64-bit and
saturating sums, nested loops, loops that end on data, and single-precision loops. At `-O3` the
compiler turns them into 13 SPLOOP, 31 SPLOOPD and 3 SPLOOPW loops.

What it found: no wrong result. The compiler used five instructions the core refused (`MPYLH`,
`MPYLHU`, `DOTP2`, `MPY2`, `DPACK2`); none occurs in the SmplTrek 3.2.174 or Lofi-12 XT 1.5.205
image. They are now implemented in the core and the reference, with hand-worked values in
`tests/test_core.py`. Putting the old SPLOOPW exit rule back makes this check fail, so it would
have caught that error. Limits: the compiler emitted no loop-buffer reload for any C or option
tried, so reload still rests on the hand-derived CyDrums case and the assembled fixtures; only
results are compared, not cycle counts; and interrupts are not part of it.

**GCC-compiled C in the core (2026-11-17).** The same check now also builds the functions with GCC
(`tools/tic6x`, GCC 13.3 with libgcc) at `-O0`, `-O1`, `-O2`, `-O3` and `-Os`. Until now every
compiled-code comparison used TI's compiler, and a fault found the same day had sat exactly where
only GCC's output goes: its integer division helpers fill branch delay slots with a skipped
`ADDKPC`, whose wait the core dropped (see `core/README.md`). The source gained four functions
that take a quotient or a remainder alone, signed and unsigned, because the existing division
function reaches GCC's combined divide-and-remainder helpers, which do not use that pattern;
with them, putting the fault back makes the GCC part fail.

What it found: no wrong result in the core or the reference simulator at any level. One thing a
firmware author should know: **with GCC's default options, float and double division is not
correctly rounded.** GCC divides by a reciprocal estimate (`RCPSP`, `RCPDP`) refined twice, and a
result can be one unit in the last place off; TI's compiler calls an exact routine.
`-fno-reciprocal-math` makes GCC call libgcc's exact routine instead. The check builds each level
both ways: with that option every result must equal the host's, and with the defaults a result
may differ from the host only if the exact build agreed and the reference simulator returns the
core's value (16 of 2,480 results at `-O2` with 40 inputs). Those results rest on the estimate
itself. Since the 2026-11-18 bench session (M2) both simulators round the exact value to nearest at
eight mantissa bits, as the unit does: `RCPSP`, `RSQRSP`, `RCPDP` and `RSQRDP` there gave exactly
those results for the 256 mantissas 1 + k/256 at exponents 0, +1 and -3, and for the special inputs
(`tests/test_core.py` holds the unit's twelve checksums). Before, both cut the value off, which was
wrong in 116 to 132 of every 256. The 2026-11-19 session (M3, image 0.3.4) measured inputs with
mantissa bits below the eighth: the unit gave the same tables again, so only the top eight mantissa
bits of the input count, as in a table, and both simulators now drop the rest first. Before that
they used the whole input, which was wrong in 78 to 212 of every 256 such inputs.

**Instructions GCC emits that were missing (2026-11-17).** Running every instruction form found in
real code alone in both simulators (a scratch audit: 887 forms, 21,000 runs with random registers,
skipped and executed) showed no supported instruction misbehaving, but also that GCC's own machine
description can emit about 30 instructions that the core and the reference simulator refused,
because the stock firmware and TI's compiler output never needed them. Plain C is enough:
`(a >> 16) * (b >> 16)` becomes `MPYH`. The stop was a clean "unsupported instruction", never a
wrong result. Now implemented in both, 39 instructions in all:

- the 16 x 16 multiplies of chosen halves (`MPYH`, `MPYHU`, `MPYHUS`, `MPYHSU`, `MPYHL`, `MPYHLU`,
  `MPYHULS`, `MPYHSLU`, `MPYLUHS`, `MPYLSHU`);
- saturating arithmetic (`SADD`, `SSUB`, 32 and 40-bit; `SMPY`, `SMPYH`, `SMPYHL`, `SMPYLH`,
  `SMPY2`);
- packed 16-bit and 8-bit arithmetic (`ADD2`, `SUB2`, `ADD4`, `SUB4`, `SADD2`, `SSUB2`, `SADDU4`,
  `SADDUS2`, `SADDSU2`, `ABS2`, `AVG2`, `AVGU4`, `MAX2`, `MIN2`, `MPYU4`, `MPYSU4`, `MPYUS4`,
  `DPACKX2`);
- `BITR`, `SWAP4`, `SHLMB`, `SHRMB`.

With them comes the saturation flag, which was not modelled at all: `CSR.SAT` and the unit's bit
in `SSR` are set one cycle after a clipped result is written, also for the already supported
`SAT` and `SSHL`. `SHL` of a 32-bit source into a register pair now keeps 40 bits; it kept 32.
In the reference simulator, `RCPSP`, `RSQRSP` and `SPDP` of a NaN now give the manual's NaN_out,
as the core did, and `MAXU4`, `MINU4` and `NOT` exist.

How they are checked: the manual's worked examples for each instruction that has one, and values
worked from its definitions for the six that have none (`tests/test_core.py`); the core against
the reference simulator on random operands (the audit); and C in which each DSP compiler's
intrinsic executes the instruction while the host computes the manual's definition in plain C
(`tests.c`, six more functions). cl6x's output contains 32 of them and GCC's 19. Neither compiler
emitted `MPYHSU`, `MPYHLU`, `SMPYLH`, `SADDSU2`, `MPYUS4` or `DPACKX2`, which rest on the first
two checks.

**A GCC fault found on the way, for firmware authors:** GCC 13.3's `_smpyh`, `_smpyhl` and
`_smpylh` intrinsics (`c6x_intrinsics.h`) all emit `SMPY`, the product of the two low halves,
whatever halves they name. It is visible in the disassembly and has nothing to do with the
emulator; `_smpy` itself is right. The test source does not use those three with GCC.

**The rest of the instruction set (2026-11-17).** The instructions of the manual that were still
refused are now in both simulators, 51 more: the packed comparisons and masks (`CMPEQ2`, `CMPEQ4`,
`CMPGT2`, `CMPGTU4`, `XPND2`, `XPND4`, `BITC4`), packing (`PACKH2`, `PACKH4`, `UNPKHU4`,
`UNPKLU4`, `SPACK2`, `SPACKU4`, `RPACK2`), `SHRU2`, `SUBABS4`, `ADDSUB2`, `SADDSUB`, `SADDSUB2`,
the dot products (`DOTPN2`, `DOTPNRSU2`, `DOTPRSU2`, `DOTPSU4`, `DOTPU4`, `DDOTP4`, `DDOTPH2`,
`DDOTPH2R`, `DDOTPL2`, `DDOTPL2R`), the complex multiplies (`CMPY`, `CMPYR`, `CMPYR1`), the
rounded and wide multiplies (`MPY2IR`, `MPYHIR`, `MPYLIR`, `SMPY32`, `MPYI`, `MPYID`), `SSHVL`,
`SSHVR`, `DEAL`, `SHFL`, `SHFL3`, the Galois field multiplies (`GMPY`, `GMPY4`, `XORMPY`),
`RSQRDP`, and the register forms of `SET` and `CLR`. No compiler here has emitted any of them;
hand-written assembly or a library could.

They are checked against the manual's worked examples, 85 of them (`tests/test_core.py`), and the
core against the reference simulator on random operands with `CSR.SAT` and `SSR` read back
afterwards (a scratch run: all 89 instructions added this week, 60 runs each, no difference).
Three things rest on a reading rather than on an example:

- Two of the manual's examples disagree with its own stated operation and are taken as misprints:
  `RPACK2` (it prints FDBAh where the operation gives FDB9h) and one `SSHVL` result.
- `GMPY4` is exemplified only for the field the CPU has after reset (8 bits, polynomial 1Dh);
  other field sizes in `GFPGFR` follow the usual shift-and-reduce and are unverified.
- `RSQRDP`, like the other reciprocal estimates, follows the unit's rule measured in sessions M2
  and M3 (above): the top eight mantissa bits of the input, the exact result rounded to nearest at
  eight mantissa bits.

The assembler's pseudo-operations (`CMPLT2`, `CMPLTU4`,
`SWAP2`, `DOTPUS4`, `DOTPRUS2`, `DOTPNRUS2`, `MPYIH`, `MPYIHR`, `MPYIL`, `MPYILR`) need nothing:
the disassembler prints the real instruction they stand for.

**Interrupts in compiled code (2026-11-17).** `compiled_c.py --interrupts` runs the same compiled
functions with one interrupt requested at each cycle of the call in turn (up to 600 evenly spread
cycles of a long call). The handler pushes registers on the interrupted stack, works with them and
returns, as a compiled handler does. Whatever the cycle, the result must be the uninterrupted one:
inside branch delay slots, multi-cycle instructions, SPLOOPs and the run-time helpers. At `-O2`,
cl6x and GCC, interpreted and with compiled blocks: 238,000 interrupted calls, no function
differs. After interrupts became possible inside multicycle NOPs (below) it was run at every
level of both compilers, six of cl6x and five of GCC, interpreted and with compiled blocks:
106,000 to 149,000 interrupted calls each, no function differs. `verify.py` runs it at `-O2`,
`-O3` and `-O3 -ms3` for cl6x and at `-O1`, `-O2`, `-O3` and `-Os` for GCC.

**A second GCC fault found on the way, and this one matters to any firmware with interrupts.** At
`-O2`, `-O3` and `-Os`, GCC 13.3 can release a function's stack frame before its last read of a
local array: in two of the test functions the stack pointer is raised (`addk 32,b15`) several
instructions before a load that still reads the array, now below the stack pointer. An interrupt
in that window, whose handler pushes onto the interrupted stack as handlers do, overwrites the
array and the function returns a wrong value. The emulator is right to show it; the unit would do
the same. Measured over all 78 functions (about 90,000 interrupted calls per build):

| GCC options | Functions giving a wrong result under interrupts |
| --- | --- |
| `-O1` | none |
| `-O2`, `-O3`, `-Os` | two (`t_bytes`, `t_halves`) |
| the same with `-fno-schedule-insns2` | none |
| the same with `-fno-omit-frame-pointer` or `-fno-delayed-branch` | two or three: no help |

So code that runs with interrupts enabled should be built with `-fno-schedule-insns2` (or at
`-O1`), or every interrupt handler should leave the bytes just below the interrupted stack pointer
alone. The sweep builds its GCC images with the flag. The flag's cost in speed was not measured
here; it turns off GCC's second scheduling pass, which matters on this CPU. cl6x's output showed
no such problem.

The second way was checked too. `compiled_c.py --interrupts --stack-gap 16384` builds the GCC
levels with GCC's default scheduling and has the handler move the stack pointer 16 KiB down
before its first push and back as it returns. At `-O2`, `-O3` and `-Os`, interpreted and with
compiled blocks (114,000 to 121,000 interrupted calls each), no function differs. With a gap of 8
bytes the same two functions fail again, so it is the gap that protects them. A gap protects
only frames smaller than itself, so a build that relies on it should refuse larger frames,
variable-length arrays and `alloca`. `verify.py` runs it at `-O2`.

**`IDLE` and `SWENR` (2026-11-17)** complete the instruction set in the core. `IDLE` waits until
an interrupt is entered (the handler returns to the instruction after it) or a branch already in
flight lands. `SWENR` enters at `REP`, sets `TSR.IB` and leaves `NRP` and `NTSR` alone. The
reference simulator has `IDLE`; it has no exceptions at all, so `SWENR` (like `SWE`) is checked
only by the core's own tests.

**Interrupts inside a multicycle NOP (2026-11-17).** The core used to hold an interrupt until a
`NOP n` had finished. SPRUFE8B 5.5.4 says otherwise: a multicycle NOP is interrupted like any
instruction, and once its first cycle has run the return address is the next packet's, so the
rest of the NOP is never executed. The core and the reference simulator now both do that (waits
that are the delay slots of a branch, a `BNOP` or a `CALLP` stay protected, as before). They agree
on cycle count and return address for a request at each of 40 cycles of a function holding a
load, `NOP 9` and `IDLE` (`tests/test_loops.py`), and the loop interrupt tests, which disagreed
by one or two cycles while only the core had changed, agree again. In the stock runs nothing
changed except the cycle at which five strict-mode survey runs and the strict rows of
`stock_inst` and `stock_multitrack` reach their fault: 1 to 8 cycles from where it was, at the
same instruction and address, with the same audio. Those saved cycles were recorded again. On the
unit (M2, row N1) interrupts were also taken inside the NOP, at two points; the request-to-handler
delay there varies with the loop position in a pattern the core does not reproduce (M3, N3; see
[What the model assumes without stopping](#what-the-model-assumes-without-stopping)).

**A whole program (2026-11-17).** `tests/test_app.py` builds a small synthesiser with GCC
(`tests/fixtures/app/`): Timer 0's interrupt renders one block at a time through an oscillator, a
filter, a delay and a clipper, the main program does unrelated work and then sleeps in `IDLE`.
The result is compared with a host build that renders the blocks in a loop, for 14 timer periods
at two levels, so the interrupts fall on different instructions each time, and once with compiled
blocks. GCC for this CPU ignores `__attribute__((interrupt))`, so the handler is entered through
an assembly stub that saves the registers a C function may change. What this does not cover is
the audio path itself (McASP, EDMA and the codec), which the stock checks drive.

**Audio kernels (2026-11-17).** The compiled-C comparison gained ten block-processing kernels of
the kind a synthesiser or effect is built from, with their state in structs: a biquad, a state
variable filter, a one-pole, an FIR, a wavetable oscillator with interpolation, a shaped ramp
oscillator, a modulated delay line, a soft clipper, a ramped stereo mix and noise with conversion
to 16-bit samples. Both compilers, every level, interpreted and with compiled blocks: no
difference from the host.

The manual's other rules that hold whatever the predicate says were read against the core and the
reference simulator the same day: BNOP's wait, the block on interrupts in the delay slots of a
branch that is not taken, and a skipped load still counting as a protected load were already
right; BDEC does not decrement when its predicate is false, as the manual has it.

## Bench results applied

Device sessions M1 (2026-11-16, image 0.3.1; rows B1, I1, I4, I5 and I6 of
`experiments/sessions/M1-bench.md`), M2 (2026-11-18, image 0.3.2, `M2-bench.md`) and M3 (2026-11-19,
image 0.3.4, `M3-bench.md`; its values are recorded here and in the tests, not in the sheet) answered
questions this emulator had left as stops or assumptions. In M1 each value below was the same in
three runs, with no exception and no event flag.
- **Misaligned accesses.** An aligned-form load or store (`LDH`, `LDW`, `LDDW`, `STH`, `STW`,
  `STDW`) at a misaligned address in RAM ignores the low address bits instead of stopping.
  Measured: `LDDW`, `LDW` and `STW` in cached DDR (M1); `LDH`, `LDHU`, `STH` and `STDW` in DDR and
  in L2 RAM (M2, rows M1: every misaligned width rounds down to its size). Such an access to a peripheral, or to low memory under a low-memory
  option, still stops. The reference simulator `analysis/c6sim.py` does the same, and
  `tests/test_loops.py` compares the two on one fixture.
- **USB reserved words.** `0x01e0080c` and `0x01e0084c` read 0 and stores of 0 to `0x01e00808` and
  `0x01e00848` are ignored, as on the unit with USB0 clocked, the PHY ready and no host attached
  (the only USB profile here). This is now the model's behaviour, not an option: the
  `--usb-reserved-status-zero` flag and its interrupt-routing guards are gone. The accesses are
  still counted and the first 4096 logged. A non-zero store, a narrower or DMA access, or an
  access before the PHY is ready still stops.
- **EMIFA.** CPU stores to chip select 0 (`0x40000000`-`0x5fffffff`, nothing fitted) are dropped and
  counted (`emifa` in the run report). The unit was measured at three words from `0x4630314c`
  and, in the 2026-11-18 session, at both ends of the range (`0x40000000`, `0x5ffffffc`); the rest is
  assumed to behave alike. Reads there stop unless `--reserved-low-reads` is given (next but one item).
- **Cache hand-off.** `L2CFG` starts as `0x01010000` (it was 4 here, which was a guess) and `MAR17`,
  `MAR128`, `MAR192`-`195` and `MAR199` as 1.
- **Reads of reserved low memory and of EMIFA chip select 0** (opt-in, `--reserved-low-reads`; strict
  stays the default). On the unit such a read returns data the CPU loaded earlier, with no exception
  or event flag. The rule the 2026-11-18 bench session (M2, image 0.3.2) established is used: the data
  of the CPU's loads is held as eight byte lanes; each load replaces the lanes it reads (one for
  `LDBU`, four for `LDW`, eight for `LDDW`, by address bits 2:0); a load from a device counts; stores,
  low reads and EMIFA reads leave the data alone; the read returns the lanes its own address picks.
  `tests/test_reserved.py` holds the bench's sequences and values, and the image itself, run here,
  shows the unit's values in its LOW2, L8 and LOWW views, including two (`C20004E4`, `C2002204`) that
  come from the image's own table loads. Every read is counted and the first 4096 logged with PC and
  value. Limits:
  - Each data path holds its own data (2026-11-19 session, M3, image 0.3.4, view SIDE): a load into
    a side A register (path T1) and a load into a side B register (T2) replace different data, and
    a read returns the data of the path of its own destination register. The side of the address
    register plays no part, and a load made in an interrupt handler counts like any other. All
    twelve of that session's sequences are reproduced (eleven in `tests/test_reserved.py`).
  - Side A's data is 0 after reset, as the unit's first two reads showed. Side B's first value was
    not measured and is taken to be 0 too. What the boot loader really leaves in either is not
    known.
  - A misaligned aligned-form low or EMIFA read still stops (not measured); `LDNW` and `LDNDW` at
    odd low addresses were measured and work.
  - The one read-back of 4 in the M1 session (I6) is still unexplained.
  The panel enables the option together with the low-store option unless `--strict` is given.
- **A period written to a running timer.** In the 2026-11-19 session a handler rewrote `PRD12` of a
  timer running in continuous mode on each of 4,096 interrupts and the unit's period did not
  change. The board model applies a written period to the running count. It is left that way: when
  the unit takes a written period up was not measured, and no stock image writes the period of a
  running timer in any run of the stock checks (logged once, 2026-11-19). Only the diagnostic
  image's own varied-period view (NOP2, N4) differs from the unit because of it.
- **Stores to reserved low memory** (`--reserved-low-writes`). Measured on the unit in the same
  session: `STW`, `STH` and `STB` at `0x0`, `0x10` and `0x200` store nothing and set no exception or
  event flag, so the event flags can now be read after such a store. The option's other guards
  (exception masks, event routing) are unchanged.
- **Ending either policy mid-run (2026-12-04).** `cpu.reserved_low_writes(False)` and
  `cpu.reserved_low_reads(False)` now work at any time, for a run that goes on to another firmware on the same
  machine (stock, then a local reset, then the bootloader and Enaga). From then on a low store or read stops the
  run as it does by default, and the guard on the exception masks and event routing no longer applies; the
  record of what was discarded is kept. Neither can be switched on again on that machine. This says nothing
  about the chip: the host is stating that the firmware that needed the policy has ended.

An independent review of these changes (2026-11-17) found one real fault, since fixed: a compiled
block that left a packet holding both a low read and a RAM load had already recorded that packet's
load, so the low read then saw its own neighbour's data instead of the previous load's
(`tests/test_reserved.py` reproduces it). Also from the review: with the board on, RAM can no
longer be mapped in the EMIFA range (a store there was kept or dropped depending on the path
taken), enabling the board again clears the EMIFA count, and a low read after a load whose
doubleword is not all RAM now stops with a message that says so.

With `--reserved-low-reads`, run by hand on 2026-11-17 (start-up, MIXER, HOME, PLAY; 4.9 × 10⁹
cycles, no stop): SmplTrek 1.0.65 reaches its sequencer; Lofi-12 XT 1.1.156, 1.2.179 and 1.5.205
with a blank card reach their main screen; CyDrums 1.1.84 (integrity check bypassed in a scratch
script, since it had no checksum profile then) shows INSERT CARD with no card, BLANK MEDIA with a blank
card and its main screen with its own card. In these runs some low reads return non-zero leftover
data (for example a pointer-like word, 109 times, in Lofi-12 XT), so their results depend on the
model's details in a way the SmplTrek 3.2.174 checks do not.

## Custom DSP programs

The emulator does not build firmware, but it runs a DSP program you supply on the same board model:

```sh
python3 -B emulator/custom.py --elf path/to/program.elf
python3 -B emulator/custom.py --elf program.elf --cycles 372000000 --break main --break my_loop \
    --watch status_word --card work/emulator/cards/card.img --export-card
```

The input is a linked little-endian ELF32 C6000 executable (`ET_EXEC`). Its loadable sections must
lie in the RAM the stock bootloader hands over, at global addresses: DDR2 (`0xC0000000`, 128 MiB),
L2 (`0x11800000`, 256 KiB), L1P/L1D (`0x11E00000`, `0x11F00000`) or shared RAM (`0x80000000`); the
local L2/L1 aliases are mapped for execution but an ELF cannot load there. Zero-filled sections count
too: GNU ld's default tic6x script adds a 32 MiB `.heap` and a 1 MiB `.stack`, which fit only in
DDR2, so link anything else with your own script. Execution starts at the ELF entry with no stack
set up, so the program's startup code must set B15 itself.
`--handoff gpio` (the default) leaves the GPIO functional clock enabled, so a program can drive the
power hold before its own clock setup; `--handoff stock` is exactly the stock SYSTEM handoff.
Unsupported MMIO, reads below the L2 (unless `--reserved-low-reads`) and other undefined behavior
stop with a diagnostic, as for stock. Symbols are read from the ELF itself, so no DSP toolchain is
needed to run a program: `--break SYMBOL` records the cycle each symbol is first reached (default
`main`, when present) and `--watch SYMBOL` reports the 32-bit word there after the run.

The report, `work/emulator/custom/result.json` (or `--output`), holds the program hash, CPU state,
checkpoints, watched words, recent MMIO, codec transactions, SD counts and audio slot timing; the
display is saved as `frame.bin`/`frame.png` once a complete frame arrives, and transmitted audio as
`audio.pcm32` and `audio.wav`. `--card` takes a private copy of a power-of-two SDSC image (see
`card_image.py` above) and `--export-card` saves the program's changes beside the report. The same
`--audio-input`/`--loop-audio-input` options as stock supply digital ADC data. From Python,
`custom.Custom(elf, ...)` gives the same session with `key_input(bit, down)` for the key matrix
(row-aware GPIO with edge interrupts; contact bounce, ghosting and settling are not modeled).

A complete update in the stock container format (`.bin`, `.zip` or `.syx` with valid CRCs, for
example one resealed with `tools/sonicware_integrity.py`) runs through the stock path instead:
`python3 -B emulator/stock.py --firmware path/to/update.bin` or `emulator/stock_ui.py --firmware ...`.
Checkpoints named after stock functions are only set when the image matches the 3.2.174 symbols.

On the audio path, the initial 255-word TX descriptor a program programs changes the slot phase:
settled even buffer words reach modelled slot 1, odd words slot 0. On the unit even words are the
left headphone channel (session M1, HW-61); line outputs were not checked. GPIO row output mux/direction and edge interrupts are modeled; input pads remain
readable regardless of pin mux, as SPRS590G section 3.6 requires.

## Stock firmware panel

```sh
python3 -B emulator/stock_ui.py
```

Open **http://127.0.0.1:8766**. The page shows the stock display as the guest draws it and plays
the McASP output once you press **Enable audio** (browsers require a click before sound). Start-up
to the sequencer takes about four guest seconds; the first run also decodes about 320 code pages
(roughly ten more seconds), which later runs read from `work/emulator/decode-cache/`.

Speed on the development host (2026-11-15, interpreter with fast-forward of repeating guest state):
the stock WAV preview about real time and warmed start-up audio about 1.15× (from 0.14× and 0.17×
before fast-forward), the idle project screen about 0.8×; anything that needed more than about 9% of
stock's cycles ran below real time, which the compiled blocks described below address. Evidence:
[the performance notes](performance-investigation.md#fast-forward-and-the-lean-path).

The page draws the instrument's panel: the display, the two selection buttons, knobs A to D
and VALUE, the direction keys, the eight function keys, OK and CLR, STEP 1 to 16 in two rows, and
the fifteen pads in their two staggered rows. Session controls and technical read-outs are in the
column beside it.

- **Buttons** are the 48 switch bits, placed after the stock test page's panel map. Hold with the
  mouse, or Shift-click to latch a button for combinations such as FUNC + HOME. The keyboard works
  too; the page lists it.
- **Knobs** turn by dragging up or down or with the scroll wheel (`[` and `]` for VALUE), and a
  click without a drag is the knob's push switch. They send complete quadrature sequences on the
  encoder GPIO pins, two stock polls per phase. Encoders 0 to 4 are A, B, C, D and VALUE, as the
  stock encoder test page labels them. The VOL knob and the speaker grille control the page's own
  sound; the input-gain and microphone knobs are drawn but not emulated.
- **Pads** send the panel MCU's analogue report (`Bn lo hi`) on UART1 at the stock byte rate, with
  the chosen pressure on press and zero on release. Analogue channel n is assumed to be pad n of
  the stock pad LED numbering (lower row even, upper row odd). That agrees with the channel order
  noted in device session D1 (run 7: index 0 = TRK 8, 1 = TRK 1, 2 = TRK 9, ...) and with M2's
  levels for TRK 1 (channel 1) and TRK 8 (channel 0); the other pads were not checked by level. The battery slider sends channel 15. Since 2026-11-17 the panel runs the continuous
  report stream described under "Panel MCU stream" below, as the unit's MCU does, and a press
  sets the level its channel reports; drum pads play. With `--no-panel-stream` one report is sent
  per change instead, which is faster but plays nothing on a drum pad (`tests/stock_pad.py`).
- **MIDI** (side column, **Connect MIDI devices**; a browser with Web MIDI, such as Chrome, Edge or
  Firefox). Every MIDI input the browser offers plays the emulated MIDI IN jack through the paced
  sender described under [MIDI and SYNC](#midi-and-sync-2026-11-20), and the bytes the firmware
  sends on MIDI OUT go to every MIDI output, cut into whole messages. So a keyboard plays the
  firmware's tracks and its clock or notes drive a synth. Input timing inside the guest is exact;
  output leaves when the page receives it, each emulation slice (2 ms) plus the page's own delay,
  so it is late and uneven by a few milliseconds: fine for playing, not for measuring clock
  jitter. System exclusive passes only if the browser grants it. The page's message assembly and
  the server path are tested (`tests/stock_ui_smoke.js`, `tests/test_stock_ui.py`); no MIDI
  hardware was connected to it.
- **Panel LEDs** light the control they belong to: the `C1 a b c value` commands stock transmits
  to the panel MCU are mapped through the table that `analysis/led_table.py` prints (keys and
  steps green and red, pads and the VALUE knob red, green and blue). The raw 144 addresses are
  still shown in the side column.
- **Panel labels** in the side column chooses the printing. The default, Generic, is meant for
  work on other firmware and names nothing product-specific. The function
  keys read F1 to F8 (left to right, upper row first: switch bits 19, 26, 20, 27, then 22, 29, 21,
  28) with no icons or shifted functions, the pads PAD 0 to 14 (the analogue channel, lower row even and upper row odd), then the steps,
  knobs A to D, VALUE, OK and CLR. Sampler, Lo-fi sampler and Drum synth give the SmplTrek,
  Lofi-12 XT and CyDrums printing; the three panels are physically the same and only the function
  keys and pads are printed differently (`docs/10-cross-flash-button-map.md`). The browser remembers
  the choice and `--labels` sets what a fresh browser starts with. `--profile lofi12` runs a
  Lofi-12 XT image.
- **Pause**, **Power key** and **Save display** are in the side column, with guest time, the share
  of idle cycles skipped, the achieved speed and the audio underrun count.

`--card image` and `--flash image` supply media; private copies are used. `--no-panel-stream`
turns off the panel MCU's continuous reports (see "Panel MCU stream"). `--state directory`
loads `card.img` and `flash.img` from that directory when present and writes them back on **Save
card & flash** and at exit, so settings and projects persist between runs. `--speed`, `--port`,
`--slice-ms` and `--no-fast-forward` are also available.

The panel compiles hot guest code with the host C++ compiler while it runs, in the background, and
switches to it as each batch is ready (about 20 s after start for most of it the first time a
firmware is run; later runs find the blocks compiled before and have them within a second or two
of the code turning hot). This is on by default
since 2026-11-17; `--no-blocks` interprets everything, and the panel falls back to that with a notice
if no host compiler is found or a build fails. Compiled code leaves the same state as the interpreter
(checked by `stock_survey.py --blocks`, `stock_fuzz.py` and `stock_song.py --blocks`) and is three to
four times faster. A playing project needs it: the interpreter alone runs the generated test song at
about 0.6× real time. See [the performance notes](performance-investigation.md).

The page starts stock with the low-store and low-read options (the `CONDITIONAL BOOT` badge),
because strict mode stops in USB start-up. `--strict` keeps the faults. Inputs are external signals
only; no guest function is hooked. Not verified against a device: which knob is which encoder index,
and the line outputs' left/right (slot 1 is played left, which matches the unit's headphones, HW-61;
the page can swap them). The panel MCU stays silent apart
from its analogue reports (or, with `--no-panel-stream`, what you send), so stock receives no
`A1` version reply. Analog codec behaviour is not modeled.

When the host cannot keep up the speed figure turns red and audio breaks up; the emulation stays
exact and simply runs late. Heavier projects will do this on any current host.

**Other systems.** The page needs only a current browser. The emulator itself needs Python 3.10+
and a C++20 compiler: `g++` or `clang++` on the path, or `CXX`. Linux with GCC is the developed
and tested configuration. `core_build.py` selects macOS and Windows (MinGW-w64) linker flags and
drops warnings-as-errors there, but those builds have not been run. Decoding new code pages needs
the patched `tic6x-elf-objdump` under `tools/tic6x/bin`; a `decode-cache` directory copied from a
machine that has it lets a machine without it run the same firmware and media.

`python3 -B emulator/tests/stock_forward.py --conditional` compares a fast-forwarded run of the
WAV-preview scenario with one that executes every cycle. `tests/test_stock_ui.py` checks the
server's input encoding, stream and pacing against a recording stand-in, and runs the page's
script in a DOM harness when Node is available.

## Validation

```sh
python3 -B emulator/tests/verify.py                # every check, side by side
python3 -B emulator/tests/verify.py --tier fast    # while working on a change
python3 -B -m unittest discover -s emulator/tests -p "test_*.py"
```

Requirements: Linux, Python 3.10 or newer and host `g++` with C++20 support. The unit tests that
assemble or compile guest code need the DSP binutils/GCC under `tools/tic6x/bin` (build them with
`tools/toolchain/build_tic6x_*.sh`) and skip themselves without them; the stock checks need the
stock update under `firmware/` and skip themselves without it. Node is optional and used only to run
the stock panel's script in a DOM harness.

`verify.py` runs everything described in this README as separate processes at once: each unit test
file, every stock check on the interpreter and with compiled blocks, the compiled-C comparison per
compiler and level, and the reference simulator's own comparison and tests under `analysis`
(the count follows the test files present). Each has its own output folder under `work/emulator/verify/`, and the caches they
share (the core, the preset cards, the project tools) are built before any of them starts. On the
16-core host used here the full set takes about 8 minutes; run one after another it took about
110. Two full passes gave the same results as the serial run. `--tier fast` (the unit files,
`stock_boot` and one compiled level per compiler; about 2 minutes) is for use while editing; `--only`, `--skip`
and `--list` select steps by name. Speeds printed by individual checks are lower under this load
and are not compared; measure speed with the check on its own.

Generated files (the core build, block caches, cards, reports) go to the ignored `work/emulator/`;
most scripts take `--work` to use another folder.

## Language boundary

Python loads images, drives sessions, builds cards and serves the stock panel; JavaScript draws the
panel and sends inputs. The **C++** CPU backend (try `python3 -B emulator/core_run.py`; see
[the core documentation](core/README.md) for supported instructions, binary execution and timing
checks) has a narrow C interface and runs bounded slices without Python in the execution loop.
The Python `c6sim` under `analysis/` remains a semantic reference and differential oracle; its
synthetic throughput was about 190000 packets/second, far too slow for interactive firmware or audio.
Production CPU stepping, peripheral events and audio processing stay in the compiled core.

## Panel MCU stream (2026-11-17; on in the panel, opt-in elsewhere)

On the unit the panel MCU sends its analogue channels all the time, touched or not: 4,192 to 4,196
`Bn lo hi` messages a second, 262 a second on one channel (M1 bench D1, D2). `--panel-stream`
(`stock.py`, `stock_ui.py`; `Stock(panel_stream=True)`; `c6_panel_stream` in the core) adds that
peer to UART1. It is timed in guest cycles inside the board model, so a run with it is as
repeatable as one without, and compiled blocks give the interpreter's result
(`tests/stock_pad.py --blocks`). Levels are set with `Stock.panel_level(channel, value)`; while
the stream is on, bytes cannot also be injected into UART1.

Measured (M1, and M2 on 2026-11-18): the total rate; 262 to 263 messages a second on each of 16
channels, with pads held or not; the fixed channel order `0 4 3 7 B D A E F 2 1 5 9 6 8 C`, which
the model now sends (it sent 0 to 15); nothing but `Bn` messages in a second of idle traffic. Not
as the unit: messages are evenly spaced here, where the unit sends them in bursts (64.9 to
1,455.7 µs apart, 238.5 µs on average); characters are spaced at the rate the firmware programs
into UART1 (21.4 to 22.0 µs on the unit); an untouched pad reads 0 here and 0 to 4 on the unit;
the battery channel starts at 12000 until set (on the AC adapter the unit read 0 to 6; batteries
were not measured). The MCU's other messages (`A1`) are still not sent.

What it changes, on 3.2.174:

- **Pads work.** With a DRUM track and the Rock kit, raising channel 0 to 9000 for 150 ms plays
  the drum (output RMS 0.060). Without the stream, the one report with the level and one with 0
  that the checks and the panel send play nothing. `tests/stock_pad.py` pins both.
- **Interrupt load.** The firmware takes about nine times as many interrupts at the idle
  sequencer (148,740 against 15,880 in the first 10.6 guest seconds).
- **Speed, on this host, idle sequencer:** interpreter 0.69× real time without the stream, 0.49×
  with it; compiled blocks 2.16× and 1.27×. With the stream off the board does no extra work, and
  the saved results of every other check are unchanged. It therefore stays off by default in
  `stock.py` and the checks.
- **Playing, with compiled blocks:** the six-track project plays at 1.14× with the stream (1.80×
  without; `stock_multitrack`'s playback step run by hand). The panel process itself, paced at
  `--speed 4` with no browser attached, plays the generated FUNK song at a median 1.18× with the
  stream (1.84× without); in the first second of playback, while that code is still being
  compiled, it dipped to 0.96×. The audio differs slightly from a run without the stream
  (interrupt timing), with no underruns.
- **With a browser on the page and its audio on** (headless Chromium, 2026-11-17): unpaced, the
  same song plays at a median 1.11× with the stream. At the normal pace the page shows 1.00×
  and counts no audio underrun during playback, with the stream or without; its buffer fell to
  215 ms once in the seconds after PLAY. The only underruns are in the first 15 to 25 seconds
  after start, before the compiled code is ready, and those happen without the stream too.
- **Random input:** `tests/stock_fuzz.py --panel-stream` gives the same final state on the
  interpreter and with compiled blocks.

The panel turns the stream on by default since it holds real time on this host and pads need it;
`--no-panel-stream` turns it off. The margin is small: on a slower host, or without compiled
blocks, the panel's speed figure will show it falling behind, and that switch is the remedy.

Where the cost is (measured 2026-11-17, compiled blocks, idle sequencer, four guest seconds): the
firmware takes 50,000 more interrupts and executes 67 million more guest cycles (its UART handler
and the message handling behind it), in 14 million entries into host code instead of 8 million.
That is work the unit's CPU also does. Two attempts to make it cheaper were measured against the
unchanged core and dropped because neither helped; they are described in
[the performance notes](performance-investigation.md).

## MIDI and SYNC (2026-11-20)

MIDI DIN is UART0 and the SYNC jacks are GP7[8] (in) and GP7[9] (out)
(`docs/04-hardware-access.md`). The board model has a peer for each, all timed in guest cycles
inside the core, so a run is identical whatever the slice size, with fast-forward or without.
From Python (`cpu.py`):

| Call | What it does |
|---|---|
| `midi_in(data)` | Queue bytes from a sender on MIDI IN. They arrive back to back, one per character time of the divisor and format the guest programmed (119,040 cycles: 31,250 baud 8N1), the first starting now on an idle line. |
| `uart_receive(0, data)` | The unpaced path, unchanged: every byte at once, for deliberate overruns. |
| `midi_loopback(on)` | A cable from MIDI OUT to MIDI IN: each byte UART0 transmits is received at the cycle it finishes. `midi_in` is refused meanwhile. |
| `midi_state()` | `queued`, `delivered`, `ignored` (receiver held in reset), `looped`, `fifo` (bytes waiting in the receive FIFO), `overruns` (bytes lost to a full FIFO, cumulative), `line_errors` (what LSR would report now; reading this does not clear it), `character_cycles`, `next_cycle`. |
| `uart_sent(index, since, cycles=True)` | `(bytes, total, cycles)`: each transmitted byte with the cycle its last stop bit ended at. Without `cycles` it returns `(bytes, total)` as before. |
| `gpio_schedule(bank, pin, high, cycle)` | An external pin level applied at a guest cycle; `gpio_schedule_clear(bank, pin)` drops the ones not yet applied, `gpio_scheduled()` counts them. |
| `sync_in(bpm, pulses, start=None, per_quarter=2, width_ms=15, active_high=True)` | A pulse train on SYNC IN. Returns the cycle the next pulse would start at: pass it as `start` to carry on at another tempo; schedule nothing more for a clock that stops, or call `sync_in_stop()` to stop one mid-train. |
| `gpio_trace(since)` | `(rows, total)`: level changes of watched output pins as `bank`, `pin`, `high`, `cycles`. GP7[9] is watched from the start; `gpio_watch(bank, pin)` adds a pin. A pin's first row is the level it drives on becoming an output. |

`Stock.midi_in` is `midi_in` with the input recorded in the run report. The traces keep the latest
4,096 bytes or changes; read them with `since` often enough.

What the model does and does not claim:

- The MIDI IN sender takes its bit rate from the guest's own divisor and format. A real sender keeps
  31,250 baud whatever the guest programmed, and a wrong divisor shows as framing errors on the
  unit; here it shows only as `character_cycles` differing from 119,040. No framing, parity or
  break error is ever produced, so `line_errors` can only show an overrun.
- The loopback has no opto-isolator or cable delay: a byte is received in the cycle its
  transmission ends.
- SYNC OUT is recorded when GP7[9] is an output and PINMUX17 puts it on its pin (nibble 0 = 8), so
  firmware that forgets the pin mux shows no pulses. Other watched pins are recorded from the GPIO
  registers alone. Jack wiring, levels and any buffer between pin and jack are not modelled; if the
  board inverts SYNC IN, pass `active_high=False`.
- USB MIDI goes through the USB host below, not through these calls.

**Against the stock firmware.** `tests/stock_midi.py --conditional` runs 3.2.174 with the generated
drum project and sets CLOCK OUT, OUT/THRU, COMMAND and the clock SOURCE through the firmware's own
menus. Results at 104 BPM, all in emulation (nothing here was measured on a unit):

- *MIDI IN.* A note on channel 1 (track 1's channel) plays the drum track (rms 0.057) and on a
  channel no track uses nothing sounds. (Channel 16, the AUTO channel, also played it in a run by
  hand; the check does not cover that.) A 300-byte SysEx dump
  followed by a note is received with no overrun and the note plays; the same 300 bytes through
  `uart_receive` lose 284 to the 16-byte FIFO.
- *MIDI OUT.* Nothing is sent with the factory settings. With CLOCK OUT on, `0xF8` goes out 24 times
  per quarter note (9 or 10 audio blocks apart, 2.67 ms each, never further than one block from the
  nominal spacing), running or stopped; with COMMAND = RX/TX, PLAY sends `0xFA` 8 ms after the key
  and STOP sends `0xFC`. With OUT/THRU = THRU the jack repeats MIDI IN (a byte's retransmission starts about
  1 µs after it arrived) and the unit's own clock is not sent.
- *SYNC OUT.* GP7[9] is driven low at set-up and pulses high twice per quarter note, running or
  stopped, on audio block boundaries, for 14.3 to 14.9 ms: the firmware ends a pulse on the
  fifteenth 1 ms tick after it starts. Twelve MIDI clocks go out per pulse, and the clock of a
  pulse's position is written 3.4 µs before the pin rises.
- *SYNC IN.* With SOURCE = SYNC the firmware enables the bank 7 interrupt (BINTEN bit 7), and its
  handler acknowledges every scheduled edge. Sixteen pulses at 140 BPM and then sixteen at 90: the
  firmware's external-clock tempo (`0xC1501FE8` + 40) reads 139.8 half a second in and 140.0 after
  two seconds, 89.9 to 90.0 from 0.7 s after the change, and keeps its last reading when the pulses
  stop.
- One thing to check on a unit: with POLARITY IN at its default, which the CLOCK page shows as
  RISE, the firmware arms the *falling* edge of GP7[8] (FAL_TRIG67 bit 24; setting value 0). Either
  the board inverts SYNC IN between jack and pin or the label is the other way round from the pin.
  The tempo results above do not depend on it.

These agree with the static findings HW-11, HW-27, HW-31 and HW-41; they do not raise any of them
to `observed-device`.

## USB device and scripted host (2026-11-20)

USB0 is modelled as SPRUH79C chapter 33 describes it: the TI wrapper at `0x01E00000`, the MUSB core
in peripheral mode at `0x01E00400`, and the PHY status in CFGCHIP2. On the cable is a scripted
USB 2.0 host, at full or high speed as the bus reset settled it (High speed, below), timed in guest cycles inside the core like the MIDI and SYNC peers, so a run is
identical with fast-forward or without. From Python (`cpu.py`):

| Call | What it does |
|---|---|
| `usb_attach()` | Plug the cable in: VBUS now (DEVCTL `0x99`, CFGCHIP2 USB0VBUSSENSE). When the device's pull-up shows (SOFTCONN with PSC1 module 1 on and the PHY clock good) the host debounces for 100 ms, resets the bus for 10 ms and enables the port; the first transfer starts 10 ms later. |
| `usb_detach()` | Unplug: the session ends (INTRUSB DISCON), a transfer under way ends as `"disconnected"`. |
| `usb_reset()` | Reset an enabled port again. |
| `usb_sof(on)` | The 1 ms start-of-frame (372,000 cycles; at high speed every 125 µs microframe, 46,500 cycles), on by default from the end of reset. Off, an idle bus suspends the device 3 ms after the last packet and the next packet resumes it. |
| `usb_control(setup, data_or_length)` | SETUP, data stage, status stage. `setup` is the 8 bytes, or `(bmRequestType, bRequest, wValue, wIndex)` with wLength taken from the data or length. Returns a result (below); a STALL in any stage gives `status == "stall"`. |
| `usb_out(ep, data)`, `usb_in(ep, max_length)` | Bulk or interrupt transfers in packets of the endpoint's size (64 at most at full speed, 1,024 at high speed), retried while the device answers NAK. `usb_in` ends at `max_length` bytes or a short packet. |
| `usb_enumerate(address=1)` | Waits for the port, then: 8 bytes of the device descriptor, SET_ADDRESS, the device descriptor, the configuration descriptor (9 bytes, then all of it), SET_CONFIGURATION. Returns the descriptors, vendor, product, the endpoints found and each step's result; raises `UsbError` if a step fails. Later transfers use the packet sizes it read. At high speed it also reads the device qualifier and the other-speed configuration (a stall is accepted) and the result adds `speed`, `qualifier`, `other_speed_configuration` and each endpoint's `interval`. |
| `usb_set_interface(interface, alternate)` | SET_INTERFACE, as a host does to open (1) or close (0) an audio streaming interface. Any other request goes through `usb_control`. |
| `usb_iso_stream_out(ep, packets)` | Queue payloads for an isochronous OUT endpoint, one packet per frame (at high speed per service interval). See "Isochronous streams" below. |
| `usb_iso_stream_in(ep, frames)`, `usb_iso_collect(ep)` | Ask an isochronous IN endpoint for a packet in each of the next frames (service intervals at high speed); returns them with their frame numbers (and microframes at high speed). |
| `usb_iso_state(ep)`, `usb_iso_stop(ep)` | One stream's counts; drop what is queued. |
| `usb_state()` | `port` (`detached`, `powered`, `debounce`, `reset`, `enabled`), `address` and `configuration` (the host's), `device_address` (what the controller answers to), `naks`, `stalls`, `errors`, `toggle_errors`, `bus_resets`, `sofs`, `frame`, `suspended`, `interrupt_mode`, `fifo_overflows`, `fifo_underflows`, and for each of endpoints 1 to 4 its packet sizes, FIFO placement, waiting packets and stall state. |

Every transfer call takes `timeout_ms` (default 1000, in guest time) and `wait`. With `wait=True`
the call runs the guest until the transfer has finished and returns
`dict(status, data, sent, naks, submitted, completed)`: `status` is `ok`, `stall`, `timeout`,
`disconnected` or `error` (no answer, or a packet that broke the protocol); `submitted` and
`completed` are guest cycles. With `wait=False` it returns an id at once; the host works through
queued transfers one at a time while the guest runs, `usb_result(id)` reads one and `usb_wait(id)`
runs until it is done. The guest stops within 1,024 cycles of a transfer finishing.

**Timing.** One bit is 31 cycles (372 MHz / 12 Mbit/s). A transaction takes effect at the cycle its
handshake would end: 161 bit times for a SETUP, 97 + 8 per byte for an OUT, 58 for an IN that is
NAKed or stalled and 97 + 8 per byte more for one that returns data; 4 bit times separate
transactions. Bit stuffing is not counted. A NAKed transaction is retried back to back (every 62
bit times for an IN); the retries between a NAK and the firmware's next access to USB0 are counted,
not run, so NAK counts and completion cycles are exact while an idle wait costs nothing. After
SET_ADDRESS the host waits 2 ms. These figures are full speed's; high speed's follow.

**High speed (2026-11-26).** When the bus reset settled on high speed (HSENAB set, POWER.HSMODE
reads 1) the host runs the connection by high-speed rules (USB 2.0 5.5-5.8, 8.4.3.1):

- *Timing.* 480 Mbit/s: a bit is 31/40 cycle, a packet's cycles rounded up. Packets are 64 bit times
  of overhead (token 64, handshake 48, data 64 + 8 per byte) and 32 bit times separate them, so a
  512-byte bulk OUT takes 4,336 bit times (3,361 cycles, 9 µs). No bit stuffing, PING or NYET: a busy
  bulk OUT endpoint NAKs the data packet and the host retries it.
- *Microframes.* A SOF every 125 µs (46,500 cycles), each an INTRUSB SOF interrupt when enabled
  (SPRUH79C 33.2.7.1.4: one per frame or microframe). FRAME holds the 1 ms frame number and changes
  every eighth microframe; `usb_state()["sofs"]` counts microframes. ISOUPDATE holds a loaded packet
  until the next microframe's SOF.
- *Packet sizes.* Control 1 to 64 bytes; bulk and interrupt 1 to 1,024 (`usb_enumerate` takes the
  descriptors' sizes, 512 for high-speed bulk); isochronous 0 to 1,024. A packet above the size is
  babble, as at full speed.
- *Isochronous.* A stream is served every `interval` microframes, 2^(bInterval-1) from
  `usb_enumerate` (or the `interval` argument), one transaction a microframe: no high-bandwidth
  endpoints. `usb_iso_collect` rows add `microframe` (0 to 7).

At full speed nothing changes: the timings above, 1 ms frames, the 64 / 1,023 limits, and the same
results from `usb_enumerate`, `usb_iso_collect` and `usb_state` (whose `profile` names the speed).

**What the controller model covers** (register behaviour from SPRUH79C 33.2.6, 33.2.7.1 and 33.4):

- Endpoint 0 and endpoints 1 to 4 through INDEX (`0x410`) and directly (`0x500` + 16 per endpoint),
  a byte, half-word or word at a time; the FIFO registers at `0x420` + 4 per endpoint, where an
  access loads or unloads as many bytes as it is wide.
- The 4 KiB FIFO RAM with TXFIFOSZ/RXFIFOSZ/TXFIFOADDR/RXFIFOADDR. Packets are stored in that RAM at
  the programmed place, so overlapping FIFOs corrupt each other as they would; endpoint 0 has 64
  bytes at address 0. Double packet buffering holds two packets (FIFOFULL shows two received).
  A TX endpoint interrupts only when TXPKTRDY goes from 1 to 0 (33.2.7.1.2.1.2, TXCSR bit 0):
  single-buffered, when its packet leaves; double-buffered, at the load if the other half is free,
  or when a packet leaves a full FIFO. The last packet leaving a double-buffered FIFO only clears
  FIFONOTEMPTY, with no interrupt; a driver that waits for one stalls, as Enaga's bulk IN did on the
  unit (session 6, 2026-11-23). Loading past a FIFO's packet size or unloading an empty one is
  counted in `usb_state()` and otherwise ignored.
- Endpoint 0's handshake: RXPKTRDY and COUNT0 for SETUP and OUT data, SERV_RXPKTRDY, TXPKTRDY,
  DATAEND, SENDSTALL and SENTSTALL, SETUPEND and SERV_SETUPEND, FLUSHFIFO. A status stage is NAKed
  until DATAEND is set; a token the stage does not expect is answered with STALL, as in 33.2.7.1.1.5.
- On endpoints 1 to 4: TXPKTRDY, FIFONOTEMPTY, RXPKTRDY, FIFOFULL, RXCOUNT, SENDSTALL/SENTSTALL,
  FLUSHFIFO, CLRDATATOG, AUTOSET and AUTOCLEAR. Both ends keep the DATA0/DATA1 toggle: a packet
  with the wrong one is acknowledged and dropped as a repeat and counted in `toggle_errors`, which
  is how a missing CLRDATATOG after SET_CONFIGURATION shows. The host restarts its toggles after
  SET_CONFIGURATION, CLEAR_FEATURE(ENDPOINT_HALT) and, for endpoints `usb_enumerate` found,
  SET_INTERFACE.
- FADDR: the controller answers to the new address from the end of the status stage of the control
  transfer during which it was written; written between transfers, at once. Both orders in use
  (write on decoding SET_ADDRESS, or after the status-stage interrupt as SPRUH79C says) work.
- POWER (SOFTCONN; RESET reads 1 during bus reset, SUSPENDM while suspended; HSENAB decides the
  speed at each bus reset and HSMODE shows it; ISOUPDATE), DEVCTL, FRAME (the last SOF's number), INTRTX/INTRRX/INTRUSB with their enables.
  Bus reset clears FADDR, INDEX, the FIFOs and the CSRs and keeps packet sizes and FIFO placement.
- The wrapper: CTRLR (RESET, UINT), INTSRCR, INTSETR, INTCLRR, INTMSKR and its set and clear
  registers, INTMASKEDR, EOIR, and event 19.
- CFGCHIP2: USB0PHYCLKGD 64 cycles after the PLL is switched on (a functional delay, not a measured
  lock time) and USB0VBUSSENSE while the cable is in.

**Isochronous streams (2026-11-21).** An endpoint direction whose ISO bit is set (TXCSR or RXCSR
bit 14) is served by streams instead of transfers. Each 1 ms frame, right after the SOF, the host
goes through endpoints 1 to 4 in order: one OUT packet if the endpoint has payloads queued, then one
IN token if frames were asked for. There are no handshakes, no retries and no data toggles, so
nothing here adds to `naks` or `toggle_errors`.

- `usb_iso_stream_out(ep, packets, wait=False)` queues one payload per frame (0 to 1023 bytes each;
  an empty one is a zero-length packet) behind any still queued. A frame with nothing queued carries
  no packet. It returns `usb_iso_state(ep)`.
- `usb_iso_stream_in(ep, frames, wait=True, max_packet=None, short_below=0)` sends an IN token in
  each of the next `frames` frames and returns one row per token: `frame` (the SOF's frame number,
  as FRAME reads it), `cycles` (when the transaction ended), `data` and `status`: `data`, `empty` (a
  zero-length packet) or `error`. With `wait=False`, fetch the rows later with `usb_iso_collect(ep)`.
- `usb_iso_state(ep)` (address with bit 7 for IN) gives `queued`, `sent`, `packets`, `bytes`,
  `missed`, `short`, `errors`, `waiting` and `dropped`. For OUT, `missed` are packets lost because
  the FIFO was full and `errors` packets the device could not take at all (not listening, the
  endpoint not isochronous, or the packet above RXMAXP or the FIFO). For IN, `missed` are
  zero-length answers, `short` data packets under `short_below` bytes, and `errors` tokens with no
  answer (not listening, or the endpoint not isochronous) or with a packet above `max_packet`.
- `usb_state()` adds `iso_errors` and `iso_missed` (the streams' sums), `iso_underruns` and
  `iso_overruns` (how often the device set UNDERRUN or OVERRUN), `iso_double_sends` (always 0 now, see
  "Two packets loaded" below), and `tx_underrun` / `rx_overrun` per endpoint. A zero-length packet the firmware loaded on purpose counts as `missed` at the host
  but is no underrun.
- `usb_sof(False)`, a bus reset or unplugging stops the streams; the last two also empty them.
  `usb_out` and `usb_in` refuse an isochronous endpoint.

What the device does, from SPRUH79C 33.2.7.1.4:

- *OUT.* With room in the FIFO the packet is stored, RXPKTRDY is set and the endpoint interrupt is
  raised, as for bulk. With no room the packet is lost and OVERRUN (RXCSR bit 2) is set until
  software writes it 0. Double packet buffering holds two.
- *IN.* A loaded packet is sent at the end of its data packet, with the interrupt rule above (so a
  double-buffered endpoint loaded one packet a frame gets its interrupt at the load, not when the
  packet leaves). With nothing loaded the device sends a zero-length packet and sets UNDERRUN (TXCSR
  bit 2). SENDSTALL has no effect.
- *Two packets loaded.* The core sends one packet per IN token, the older first, even when both halves
  of a double-buffered FIFO are loaded and released. This is a reading of the unit (Enaga on a SmplTrek,
  Windows 11, high speed, 2026-11-28), not of the manual: in unit step 28 the SOF found both halves
  full in 7,547 to 8,051 of about 8,045 microframes per 1 s stream and 100 of 100 18-channel
  recordings started clean, one 216-byte packet every microframe; in step 29 the firmware kept the
  FIFO full by loading on the endpoint's TX interrupt (both halves full at 95-99% of SOFs) and 70 of
  70 starts were clean. A packet loaded after the SOF with ISOUPDATE set is still held until the next
  SOF. History: from session 6 (2026-11-23), where Enaga kept both halves loaded and Windows reported
  97.7% of IN packets as babble while the packet ring emptied about twice as fast as one a frame, the
  emulator until 2026-11-29 sent both packets in one data packet and counted the token in
  `usb_state()["iso_double_sends"]`. Enaga later traced that babble to its SOF-time load overlapping
  the host's IN token; loading just after the token cured it at both speeds. The emulator does not
  model that overlap, and `iso_double_sends` now always reads 0.
- *POWER.ISOUPDATE.* A packet loaded into an isochronous IN FIFO is held back until the next SOF;
  an IN token before that gets a zero-length packet, with no UNDERRUN.
- *SOF.* INTRUSB SOF is latched every millisecond from the end of bus reset, configured or not, and
  FRAME holds that SOF's number, so a handler can pace its packets on it.

Timing: an OUT packet of n bytes ends 78 + 8n bit times after the SOF (or after the transaction
before it in the frame); an IN token ends 39 bit times after, and its data packet 39 + 8n more. For
48 kHz stereo at 192 bytes that puts the OUT packet in the FIFO 0.13 ms into the frame.

Three things the manual leaves open, and how the model reads them: UNDERRUN and OVERRUN raise no
interrupt of their own (firmware must not wait for one); DATAERROR and PID_ERROR are never set
because the cable has no bit errors; and when a double-buffered RX endpoint already holds a second
packet as software clears RXPKTRDY on the first, RXPKTRDY is set again with a new interrupt. For
that last point 33.2.7.1.2.2.2 says only that an interrupt comes when a packet is received, TI's
usblib (StarterWare and the PDK) unloads one packet per interrupt without saying, and the stock
firmware's bulk FIFOs are single-buffered (its double-buffered isochronous OUT FIFO is unloaded on
its own schedule), so nothing here settles it; firmware that also checks RXPKTRDY after clearing
it works either way. The streams are not scheduled around a control or bulk transfer
that is under way at the SOF; both happen at their own cycles.

**Which interrupt registers to read (CTRLR.UINT).** SPRUH79C says this much:

- UINT = 0 ("PDR interrupt handler enabled", the reset state): status is in INTSRCR, or INTMASKEDR
  for the enabled part; a source is cleared by writing its bit to INTCLRR; the interrupt is
  acknowledged by writing 0 to EOIR, and "while EOIR is not written, the interrupt from the USB
  controller remains asserted" (33.2.8.13.1). INTSRCR bits 0 to 4 are endpoint 0 and TX endpoints
  1 to 4, bits 9 to 12 RX endpoints 1 to 4, bits 16 to 23 INTRUSB, bit 24 DRVVBUS (33.4.9). The
  core registers must not be read: "Performing a read clears the pending interrupt" (33.4.23,
  33.4.24, 33.4.27).
- UINT = 1: "you need to use the interrupt status/flag from the core register space" (33.4.9 to
  33.4.15), that is INTRTX, INTRRX and INTRUSB, each cleared by reading it.
- The example initialisation (33.3.1) uses UINT = 0 and programs both layers: INTRTXE = `0x1F`,
  INTRRXE = `0x1E`, INTRUSBE = `0xFF` and INTMSKSETR = `0x01FF1E1F`.

It does not say how events get from the core into INTSRCR, whether the core's enable registers gate
that, or what EOIR does with UINT = 1. The model fills those in as follows, and this part is a
reading, not a documented or measured fact:

- The core always latches events in INTRTX/INTRRX/INTRUSB.
- UINT = 0: an event enabled in INTRTXE/INTRRXE/INTRUSBE moves at once from the core register to
  INTSRCR. An event that is not enabled there stays in the core register and never reaches INTSRCR
  (it does when the enable is set later). Event 19 is raised once when INTSRCR & INTMSKR becomes
  non-zero and again on a write to EOIR while it still is, so a handler reads INTSRCR (or
  INTMASKEDR), writes that to INTCLRR, serves it and writes EOIR; anything that arrived meanwhile
  raises the event again. A core register read returns and discards only events that were not
  enabled.
- UINT = 1: INTSRCR gets nothing from the core. Event 19 is raised when the enabled, latched core
  events go from none to some, so a handler must read all three registers until all read 0: an
  event that arrives while another is unread raises nothing new. A write to EOIR raises the event
  again if something is still latched. Bits set through INTSETR still interrupt through the mask.

For Enaga this means: use UINT = 0 as the stock does, enable every endpoint and bus event you
want in both the core enables and INTMSKSETR, read INTSRCR, clear with INTCLRR, end with EOIR = 0,
and leave INTRTX/INTRRX/INTRUSB alone. That sequence is the one with evidence behind it: it is the
manual's example and what the stock firmware does on the unit. The model is deliberately the
stricter one where the manual is silent (no core enable, no interrupt), so firmware that passes
here does not depend on the open points. One difference from the manual to be aware of: after a
controller reset the model's INTRTXE, INTRRXE and INTRUSBE read `0x0001`, 0 and 0 (kept from the
earlier model), where SPRUH79C gives `0x1F`, `0x1E` and `0x06`; program them rather than rely on
either.

**Limits.**

- The speed. POWER resets with HSENAB (`0x20`) set, as on the C6748, and each bus reset settles the
  speed from it: set, the core chirps and POWER.HSMODE reads 1 until the port goes down; clear, the
  connection is full speed. A firmware that only ORs SOFTCONN in therefore runs at high speed, as the
  unit ran Enaga in session 6. `usb_state()` reports `speed` and counts `high_speed_resets`. High
  speed has no PING/NYET, no high-bandwidth isochronous endpoints and no chirp timing (the reset
  takes the same 10 ms either way).
- DMAEN faults: CPPI DMA has set-up registers only, so the stock card-reader mode
  (mass storage over DMA) cannot run.
- An isochronous stream carries exactly what the test queued, one packet a frame. The host does
  not adapt its rate, and its clock is the guest's, so host and device cannot drift apart: rate
  matching (an asynchronous IN endpoint's varying packet sizes, the stock PLL trim) is not exercised.
- The host is one device on a root port: no hub, one transfer at a time in the order queued, no
  frame scheduling around the SOF, no bit errors, no retries after a missing handshake (the transfer
  ends as `error`). Its timings (100 ms debounce, 10 ms reset, 10 ms recovery) are fixed.
- UNDERRUN is never set on a bulk endpoint, FLUSHFIFO raises no interrupt and FRCDATATOG is held
  without effect: the manual does not settle them. Resume signalling from the device (POWER.RESUME)
  faults.
- The two reserved words the StarterWare driver reads (`0x01E0080C`, `0x01E0084C`) still read 0 with
  a cable in; that was measured on the unit only with no host.

**Against the stock firmware.** `tests/stock_usb.py --conditional` runs 3.2.174 with the generated
drum project, plugs the host in once the sequencer is up and drives the firmware through its own
menus. Results, all in emulation (nothing here was measured on a unit):

- *Enumeration.* All six steps succeed with no STALL, error or toggle error: vendor `0x2fd7`,
  product `0x0004`, bcdUSB 1.10, 64-byte endpoint 0, and a 234-byte configuration descriptor equal
  byte for byte to the one `analysis/usb_desc_map.py` rebuilds statically (HW-12, HW-18): audio
  control, two audio streaming interfaces (isochronous `0x01` and `0x82`, 196 bytes), MIDI streaming
  on bulk `0x03` and `0x83` at 64 bytes. The firmware answers most requests before the host's
  first IN (no NAK) and NAKs a few times while it prepares the configuration descriptor. It runs with
  UINT = 0 and takes the SOF interrupt every millisecond.
- *After SET_CONFIGURATION* it programs endpoint 3 for 64-byte packets with single-packet FIFOs at
  RAM addresses 832 (IN) and 896 (OUT), and 256-byte FIFOs for the audio endpoints (OUT `0x01`
  double-buffered at 64, IN `0x82` at 576) whose packet sizes stay 0 until an alternate setting is
  chosen.
- *Control.* A GET_DESCRIPTOR for a type it does not have is answered with STALL, and the next
  request (GET_STATUS) succeeds. A second bus reset is followed by a second, identical enumeration.
- *Bulk OUT.* The USB MIDI event `09 90 24 6E` (note-on, channel 1) on endpoint `0x03` plays the
  drum track at the same level as the note on MIDI IN (rms 0.057); on a channel no track uses
  nothing sounds. Neither packet is NAKed.
- *Bulk IN.* With CLOCK OUT on and COMMAND = RX/TX, PLAY puts `0F FA 00 00` on endpoint `0x83` 5 ms
  after the key and then `0F F8 00 00` 24 times per quarter note (62 in 1.5 s at 104 BPM), and STOP
  puts `0F FC 00 00`. Stopped, the firmware sends no clock over USB and loads nothing into the FIFO,
  where its DIN jack keeps sending `0xF8` ([MIDI and SYNC](#midi-and-sync-2026-11-20)); with the
  factory settings endpoint `0x83` stays silent.

`tests/stock_usb_audio.py --conditional` then opens the two audio streaming interfaces and streams
both ways (emulation only, like the rest):

- *Interfaces.* GET_INTERFACE answers 0; SET_INTERFACE 1 succeeds on interfaces 1 and 2 and
  GET_INTERFACE then answers 1. The firmware makes endpoint 1 an isochronous OUT endpoint and
  endpoint 2 an isochronous IN endpoint of 196 bytes, each when its own interface is opened, and
  uses FIFO access (no DMA).
- *OUT.* 13,600 packets of 192 bytes (a 1 kHz tone, 48 kHz 16-bit stereo), one per frame: all
  stored, no OVERRUN. The tone is silent until the USB AUDIO track is switched on with its pad
  (panel channel 12 on the home screen) and then reaches the line output at unity (amplitude 0.3661
  for 12000 / 32768). With the track on and no more packets, the output keeps repeating the last
  128-frame block, as HW-40 describes. A second pad press switches it off.
- *IN.* The firmware answers every frame with a 192-byte packet, after one zero-length packet that
  it loads itself when the interface opens; there is no UNDERRUN. The packets carry the mix: the
  tone comes back at the same level.
- *Trim.* While a streaming interface is open TIMER64P1 runs as a 64-bit counter (TGCR `0x13`,
  both periods all ones) at exactly 24,000,000 counts a second, and stops when both interfaces are
  back at 0. In 12 s of streaming the firmware does not write the codec at all: with the emulator's
  one exact clock there is nothing to correct, so the trim arithmetic itself is not exercised.
- *After closing.* Endpoint 2 stays isochronous at alternate setting 0: further IN tokens get one
  left-over packet, then zero-length packets with UNDERRUN (recorded, not judged).

These agree with the static findings HW-12, HW-18 and HW-40; they do not raise any of them to
`observed-device`.

## Hardware watchdog (2026-11-30)

TIMER64P1 (`0x01C21000`) in its 64-bit watchdog mode, from SPRUH79C 29.1.6 and Figure 29-10. Nothing in the stock
firmware uses it; Enaga arms it at start-up. Only TIMER64P1 has the mode here (it is the timer wired to the chip's
reset); `TIMMODE` 2 on another timer still stops with "not implemented".

| State | Entered by | What happens there |
|---|---|---|
| initial | `TGCR` low nibble `0xB` (`TIMMODE` 2, both halves out of reset) | registers are written freely; the counter stands still |
| pre-active | `WDTCR` key `A5C6` with `WDEN` set | `TIM12`, `TIM34`, `PRD12`, `PRD34` and `WDTCR` below the key take no writes; another key than `A5C6` or `DA7E` goes back to initial |
| active | key `DA7E` | the counter and `WDFLAG` are cleared; `TIM34:TIM12` counts the 24 MHz clock towards `PRD34:PRD12`; `TGCR` and `TCR` take no writes either |
| service | key `A5C6` while active | still counting; `DA7E` clears the counter and returns to active (a kick) |
| timeout | the counter reaches the period, or a key other than `A5C6` or `DA7E` is written while active or in service | `WDFLAG` set, `WDEN` cleared, and the chip resets |

`DA7E` alone while active, and `A5C6` again while in service, are allowed and do nothing.

**The reset.** It is not survived. A chip reset makes every GPIO an input, GP4[11] among them, which is the power
hold on this board, so the unit switches off. `run()` returns with status `"watchdog_reset"` at the cycle of the
reset, and every later `run()` returns the same at once, also after `reset()`, until `enable_board()` (a new
power-on). It is a status, not a `CoreFault`: a caller that treats any status but `"budget"` as a stop sees it.
A wrong key written from the host (`write()`) ends the same way.

`watchdog_state()` gives `state` (`off`, `initial`, `pre-active`, `active`, `service`, `timeout`), `services` (kicks),
`last_service` (the cycle of the last kick, or of becoming active), `counter` and `period` (ticks of 24 MHz),
`ignored_writes` (dropped by the write protection) and `reset`: `None`, or `{"cycle", "cause"}` with cause
`"timeout"` or `"key"`. The timing is exact in guest cycles and the same with eager polling or any slice size.

Not as the manual says, or beyond it:

- The manual protects `TIM12`, `TIM34`, `PRD12`, `PRD34` and `WDTCR`. That `TGCR` and `TCR` take no writes once
  active is this model's reading of "it can be disabled only by a watchdog timeout event or by a hardware reset".
- The manual does not say whether the counter runs before the active state, or whether it needs `TCR.ENAMODE12`.
  Here it stands still until active and needs `ENAMODE12` non-zero, as the general-purpose modes do.
- The manual says `WDFLAG` is cleared by a device reset, so the flag would not tell a restarted program why it
  restarted. Here it stays readable from the host after the reset; no guest code runs to see it.
- That the SmplTrek switches off at a chip reset is an inference from the power hold being a GPIO; it was not
  seen on a unit. (On an ELZ_1, a different board with the same chip, Hako measured exactly that.)
- `WDTINT` is not raised: the reset comes first.

Tests: `tests/test_board.py`, the four `test_watchdog_*` (states and the reset cycle in three polling modes, the
kick sequence, write protection, wrong keys from the host and from guest code).

## Running the bootloader (2026-12-02)

`bootloader.py` runs the unit's own bootloader, BOOT 1.0.17, from where the boot ROM's AIS stream ends, and can
restart it later through a DSP local reset. The bootloader and the flash contents come from a dump of a unit
(`work/a4`, not in the repository; `docs/05-bootloader.md` "Reproduce"). Without the dump the tool and its tests
(`tests/test_bootloader.py`) do nothing.

```
python3 -B emulator/bootloader.py                         # boots the SYSTEM in the dump
python3 -B emulator/bootloader.py --system UPDATE.bin     # another update file's SYSTEM in its place
python3 -B emulator/bootloader.py --erase-system          # no SYSTEM at all
python3 -B emulator/bootloader.py --system UPDATE.bin --card card.img --reenter 0xC0400800 --after-ms 4000
```

**What a power-on is taken to be** (board profile 2, `enable_board(profile=2)`). Nothing here is observed; the
boot ROM is not run:

| State | Value | From |
|---|---|---|
| The bootloader's 11 sections in DDR, PC at 0xC70A1160, CPU registers at reset | | the AIS stream (`analysis/ais_extract.py`) |
| DDR2 (PSC1 6) and SPI0 (PSC0 4) on, everything else at the TRM's default | | AIS function 3; the ROM read the flash through SPI0 |
| L2CFG 0, L1PCFG 7, L1DCFG 7, no MAR bit set | | SPRUFK5A reset values (it gives L1PCFG and L1DCFG as "0h or 7h" by device; 7 assumed. The bootloader sets all three itself) |
| KICK0R, KICK1R locked; pin multiplexing at reset | 0 | SPRUH79C reset values (the ROM's own SPI0 pin set-up is not modelled; the bootloader sets the pins again) |
| Every GPIO an input, so GP4[11] (the power hold) is not driven | | SPRUH79C reset values |
| All other DDR, and the on-chip RAM | 0 | assumed. The bootloader reads some of it before writing it (below) |
| POWER (GP3[0]) | held low | the person's finger |
| The boot ROM's own time (PLL lock, DDR set-up, 224 KiB read from flash) | not counted | times below start at the bootloader's entry |

**The power-on, run** (emulated; SYSTEM is stock 3.2.174 from the dump, or Enaga 0.4.0 where marked):

| Time from the bootloader's entry | What |
|---|---|
| 7.6 ms | its start-up is done (cache, MAR, pin multiplexing, PSC, timer tick). GP4[11] becomes an output, low. `power_on_check` starts |
| 7.6 to 507.6 ms | `power_on_check` (0xC708F92C): ten times, sleep 50 ms and look at POWER. Not held: returns 0 at once and nothing more happens (no logo, no power hold) |
| 507.6 ms | it returns 1 and drives GP4[11] high |
| 557.6 to 564.6 ms | display power-up: sleeps of 50, 2 and 5 ms |
| 564.7 ms | two things start together: the logo's frame goes to the display by DMA on SPI1, and SYSTEM's header is read from flash |
| 571.7 ms | the logo's frame is complete |
| 987 ms (stock, 45 flash reads), 617 ms (Enaga, 6) | the jump to SYSTEM's entry |

Every wait with a timeout on the way is a 1000-tick (1 s) wait for a DMA completion, at 0xC70A46B0: one for the
logo's frame (caller 0xC7096A60, 7 ms) and one per flash read of up to 65,535 bytes (caller 0xC7086AA4, 14 ms
each). The tick is TIMER64P0 at 1 ms on CPU interrupt 14; DMA completions are EDMA3 CC0 event 8 on interrupt 5.
Nothing is sent to the panel MCU: UART1's power module is never switched on (one read and one write of its
PWREMU_MGMT with the module off is all that touches it).

Checked against the unit: at the jump the run leaves L2CFG 0, L1PCFG 4, L1DCFG 3 and MAR 17, 128, 192-195 and 199
set, which is what a test image read on the unit (bench M1, HW-52). The rest of what it leaves is simulated only:
PSC0 modules 0, 1 (EDMA3) and 4 (SPI0) and PSC1 modules 3 (GPIO), 6 (DDR2) and 10 (SPI1) on beside the defaults;
UART1 off; KICK unlocked; SUSPSRC all ones.

With no SYSTEM in flash (`--erase-system`) the bootloader draws its logo, sets its flag at 0xC707444A and idles
with the power hold on. That is the state session D0 saw on the unit with a SYSTEM that never ran (HW-24).

**The local reset** (`Bootloader.hold()`, `teardown()`, `release()`; `cpu.local_reset(entry)` underneath).
`hold()` clears LRST in PSC0 MDCTL15, which holds the CPU ([The PRUs](#the-prus-2026-12-03) has the mechanism: a PRU
program's writes do the same); board time goes on. `release(entry)` unlocks SYSCFG,
writes HOST1CFG, sets LRST and restarts the CPU at `entry` with its registers at reset. Everything else stays as
it was: memory, the cache and interrupt controllers' registers, every peripheral. That the megamodule keeps its
state through a local reset is SPRUH79C 8.2.2.2 ("only resets the DSP CPU core, not the rest of DSP subsystem"),
and Enaga's unit sessions 7 and 8 agree (the cache stayed as Enaga had set it). `teardown()` is the sequence of Enaga's PRU experiment STEP 9.
For it, a PSC module that enters SwRstDisable or SyncReset (module reset asserted, SPRUH79C 8.2.2) now puts its peripheral's model back to its reset
values (EDMA3 CC0, SPI0, SPI1, MMC/SD0, McASP0 and the UARTs; **not USB0**, whose model also holds the host's
side). HOST1CFG holds bits 31-10 of the start address (SPRUH79C 10.5.6) and the bootloader's entry is not 1 KiB-aligned, so `release()` with no
address goes through a three-instruction stub in shared RAM.

**Re-entering the bootloader** (emulated, 2026-12-02). Three things were tried: the bootloader restarted at its
own entry while it idles with no SYSTEM, and Enaga's STEP 9 and STEP 10 (Enaga 0.4.0 of its branch
`pru-experiment`, commit `2e04ab7`, booted by the bootloader from flash, its PRU app running, the DSP restarted
at the app's `boot_target` with POWER held).

- **The bootloader does not start from scratch.** Its start-up leaves memory outside its loaded sections as it
  finds it, and some of its state lives there. `power_on_check` keeps a byte at 0xC7074448 (its object at
  0xC707442C, +28) that it sets when the check passes. Found set, it returns 2 at once, and its caller
  (0xC7089F44) then sleeps 50 ms and **1000 ms** before going on. The power-manager set-up, the GPIO direction and
  pin-multiplexing block and the display's power-up are skipped the second time as well. So the pins, the GPIO
  outputs and the display are used as the previous program left them, and GP4[11] is never driven low.
- **After the teardown (STEP 9) the rest runs as at a power-on**, 1 s later: logo's frame and SYSTEM's header at
  1057.7 ms, the frame complete at 1062.6 ms, the jump to Enaga at 1109.3 ms, and Enaga comes up. The same waits,
  all signalled within 14 ms.
- **Without the teardown (STEP 10) the DMA completions are never seen.** The logo's frame still reaches the
  display at about 1.06 s (the data moves). Its wait and the first two flash waits each run their full 1000 ticks
  and time out; at about 3.06 s the reader gives up, the flag at 0xC707444A is set and the bootloader idles with
  the power hold on. EDMA3 is as Enaga left it: IER still has Enaga's audio channel, a completion of it is
  pending, the bootloader's EDMA set-up clears neither and its handler does not serve it. A completion interrupt
  is pulsed only on the change from no enabled interrupt pending to at least one (SPRUH79C 16.2.9.1.2), so none
  comes again.
- **In no run did the bootloader let go of GP4[11]** once it was high: not with a missing SYSTEM, not with every
  wait timing out.

The unit does something else in STEP 9 (Enaga unit session 13): the logo 7.9 s after the release, no Enaga, and
the power hold released 10.3 s after the logo. The emulator's 1.06 s to the logo leaves about 6.8 s before it, and
the release of the power hold, unexplained. What the run does not model and could matter: the cache (there is no
cache model at all: stale L1P lines, the speed of code in an uncacheable region); the PLLs and clocks; the panel
MCU; USB0's reset; the real duration of PSC transitions; DMA in flight when the DSP is held; and DDR contents
after an hour of Enaga, where this run had 4 s.

**I2C0's interrupt is not one of them (simulated, 2026-12-02).** The teardown leaves I2C0 on with ICIMR 0x30,
ICSTR 0x430 (ICXRDY and SCD both set and enabled) and ICMDR 0x220, and the bootloader routes event 36 to
interrupt 4 and enables it 7.5 ms after the release. The model raises event 36 when an enabled ICSTR flag
becomes set, when ICIMR enables a flag that is already set, and again after an ICIVR read that leaves another
enabled flag (SPRUH79C 21.2.12). None of those happens in STEP 9: the bootloader never touches I2C0, so no event
36 arrives and interrupt 4 is never taken (interrupts taken up to the jump: 14, 1101 times, and 5, 7 times). With
event 36 forced from the host at the moment interrupt 4 is enabled, the handler (dispatcher to `0xC7087B04`)
runs 259 instructions and returns: it looks at two driver slots, `0xC7054140` and `0xC705C15C` (0x801C bytes
apart), finds both null and does nothing, without reading ICIVR or writing any I2C0 register, and the boot goes
on to the same jump at 1.11 s. The bootloader zeroes both slots itself before it enables the interrupt, on a
re-entry too (checked by poisoning them at the release), so what Enaga leaves in that memory does not matter.
Only a non-null slot leads on to ICIVR (codes 4, 5 and 6 are handled; read from the disassembly, not run), and
nothing in a power-on opens one. Whether the real request is a level that could set the interrupt flag when the
selector switches to it is not something the manual says; either way the handler's answer is the same.

Tests: `tests/test_bootloader.py` (the power-on, POWER not held, no SYSTEM, both re-entries from the idle state;
skipped without the dump) and `tests/test_board.py` (`local_reset`, HOST1CFG, the module reset, profile 2; no
firmware needed). The Enaga runs need Enaga's build and are not part of the suite.

## The PRUs (2026-12-03)

The C6748's two PRU cores, their memories and control registers, as a program in them needs: they run PRUv1 code
the DSP (or the host) loads, reach every register, shared RAM and DDR over the system bus, and can hold the DSP
in local reset and restart it. Written for Enaga's PRU experiment (its `tests/apps/pru`), and written from SPRUH79C chapter 12
and checked against what that app's unit sessions reported. `core/pru.h` has the model; `tests/test_pru.py` the tests.

| Block | Address | |
|---|---|---|
| data RAM 0, data RAM 1 | 0x01C30000, 0x01C32000 | 512 bytes each |
| PRU0 control, PRU1 control | 0x01C37000, 0x01C37800 | CONTROL, +4 STATUS, +8 WAKEUP, +0xC CYCLECNT, +0x20 to +0x2C the constants table's fields |
| instruction RAM 0, 1 | 0x01C38000, 0x01C3C000 | 4 KiB each |

- **Power:** PSC0 module 13. Off: the cores get no clock and do not run. The DSP's own accesses to the range are
  carried out and recorded as PSC violations, as for the UARTs (and at no cost in time, which is what a unit
  does: a read of UART2's LCR took 57 to 62 cycles from the DSP and 60 to 62 from a PRU with its module enabled,
  gated or in SwRstDisable; Enaga's unit session 17). A module reset (SwRstDisable or SyncReset) stops
  both cores and resets their control registers; the RAMs keep their contents (assumed).
- **Gaps:** anything between or past the blocks reads 0 and takes no write, counted in
  `pru_state()["dsp_strays"]`. The unit read 0 at data RAM 0 + 0x200. The PRU interrupt controller (+0x4000) is
  not modelled and is one of these gaps.
- **The control block** (SPRUH79C 12.8.1.3). CONTROL: bit 0 SOFTRESET (writing 0 resets the core, its program
  counter taking PCRESETVAL, bits 31-16; reads 1), bit 1 ENABLE, bit 3 COUNTENABLE, bit 8 SINGLESTEP, bit 15
  RUNSTATE. HALT clears ENABLE and RUNSTATE and leaves the program counter on the HALT; ENABLE set again goes on
  from there. STATUS is the program counter in words. SLEEPING and WAKEUP are stored and do nothing; STALLCNT
  reads 0. +0x400 shows R0-R31 and +0x480 the constants table (the TRM's debug registers; read-only here).
- **CYCLECNT** counts every cycle with ENABLE and COUNTENABLE set. At 0xFFFFFFFF it stops and clears
  COUNTENABLE (the TRM; the unit read 23091 ms at 186 MHz after 32 s). A write clears it, and only while the
  counter or the core is disabled.
- **A core's own addresses** (SPRUH79C Table 12-31): 0x0000 its data RAM, 0x2000 the other core's, 0x7000
  PRU0's control block, 0x7800 PRU1's. The rest below 0x10000 reads 0 and takes no write, counted in
  `pru_state()["strays"]`. From 0x10000 up it is the system bus at that address: the TRM's table calls that
  range reserved, but the unit's PRU reads and writes SYSCFG, the PSCs, GPIO, shared RAM and DDR there.
- **Instructions** (SPRUH79C 12.5, 12.6): the sixteen arithmetic and logic operations on registers and their
  byte and word parts, LDI, LMBD, JMP, JAL, the QBxx and QBBS/QBBC branches, HALT, and LBBO, SBBO, LBCO and SBCO
  with a fixed length up to 124 bytes or one taken from R0. The constants table is the TRM's Table 12-1, with
  CONTABBLKIDX0 and CONTABPROPTR0/1 for entries 24 to 31. Not modelled, and a fault that names the core and the
  word if met: SCAN, SLP, and anything of the later cores. R31 reads 0 and writes to it do nothing (no pins, no
  system events).
- **Time:** an instruction is one PRU cycle, two CPU cycles (186 MHz; the unit's 1 s delay loop took 1000 ms). A
  load or store adds a latency by address:

  | Address | Added cycles | From |
  |---|---|---|
  | shared RAM | 12 | the unit: a five-instruction polling loop ran at 91 ns a turn, 17 cycles |
  | PSC, and every register not below | 17 | the unit, a PSC register: 118 ns, 22 cycles |
  | GPIO | 19 | the unit, IN_DATA: 127 ns, 24 cycles |
  | DDR | 27 | the unit: 171 ns, 31.8 cycles (so the model's DDR polling is 0.6% slow) |
  | the core's own memories and control registers | 2 | assumed |

  Stores are given the load's latency (assumed), and a burst one more cycle per further word (assumed).
- **Scheduling:** the PRUs run in steps of 64 CPU cycles, at multiples of 64. So a PRU's write reaches the board,
  and the DSP's reaches a PRU, up to 0.17 us late, never early, and identically in every run and polling mode.
  Between the two cores the order is exact.
- **The system bus:** registers through the board model, with the PC 0xFFFFFFF1 (PRU0) or 0xFFFFFFF2 (PRU1) in
  `mmio_trace()`, captures and `psc_violations()`; anything else through the mapped RAM. An access the model
  cannot carry out stops the run with a fault naming the core and the address.
- **A register of a module that is off:** what the chip does is not known. The model does what it does for the
  DSP: the access is a PSC violation, and where the device model refuses (EDMA3, SPI, GPIO, MMC/SD and others
  raise) the run stops, e.g. `PRU0: load from 0x01c01068: EDMA CC0 module is not enabled in PSC0`.
  `cpu.pru_tolerant()` lets these through instead: the load reads 0, the store is dropped, and
  `pru_state()["off_module_accesses"]` counts them.
- **The DSP's local reset:** PSC0 MDCTL15 bit 8 (LRST), whoever writes it: a PRU, the DSP or the host. Cleared,
  the CPU is held at once (no PTCMD): it executes nothing and takes no interrupt, while time, the board and the
  PRUs go on; `state()["pc"]` shows HOST1CFG's address. Set again, the CPU restarts at HOST1CFG's address (bits
  31-10) with its registers at reset. Nothing else changes (SPRUH79C 8.2.2.2). MDCTL15 reads 00000103 and
  MDSTAT15 00001D03 as on the unit, and MDSTAT15's LRST bit follows. `pru_state()["dsp_held"]` tells.
- **MDSTAT, other modules:** bit 8 now reads 0 (the unit read MDSTAT4 00000A00 in SwRstDisable; the TRM's figure
  says 1).

`cpu.pru_state(core)` gives a core's state, counters and registers. The memories are read and written at their
addresses with `cpu.read` and `cpu.write`, a word at a time.

**Checked against the unit** (Enaga 0.4.0 `2e04ab7` and its PRU app, booted by the bootloader in the emulator):

| Step | Unit | Emulator |
|---|---|---|
| STEP 1 | `PRU1 1000MS 1`, `H1CFG 00700001`, `S15 00001D03`, `PRU WRITE OK`, `PRU OPS OK` | the same but `PRU1 1002MS 1` |
| STEP 8 | `DRY 32010 SEEN 000`, `T 712 5325 23091`, `MD4 00000A00 00000A00`, `BT 00000000 00000000`, `MK 00000000 G3 S1` | the same but `DRY 32165` |
| STEP 2 | the stub lights two LEDs and switches off 3 s later | the LED bytes on UART1, GP4[11] low 3.0 s after the release |
| STEP 4 | STEP 4, 5, 6 LEDs, then off 2 s later | the same bytes, the modules off, GP4[11] low 2.0 s after |

STEP 9 runs whole with `pru_tolerant()`: the teardown, the release at `boot_target`, PRU1's keeper and PRU0's
watch, the bootloader, Enaga again and its report (`LAST 9`, `SAW 1 7`, `SAW 2 7`, `SAW 3 1064`, `SAW 4 1057`,
`SAW 5 0`, in ms). Without `pru_tolerant()` it stops 2.3 ms after the release: the watch reads EDMA3's IPR while
the teardown has EDMA3 CC0 in SwRstDisable, until the bootloader switches it on again 7.6 ms in.

## External exceptions (2026-11-30)

A system event routed to the CPU's exception input EXCEP through the interrupt controller's exception combiner,
from SPRUFE8B chapter 6 and SPRUFK5A 7.2.4. The stock firmware masks every event there; Enaga routes a timer
event this way to catch a hang with interrupts off.

- **The combiner.** EXCEP is high while any of events 4 to 127 has its flag set in `EVTFLAG0-3` and its bit clear
  in `EXPMASK0-3` (what `MEXPFLAG0-3` read). A masked event only sets its flag; unmasking it with the flag set
  raises the line at once. Writing `EVTCLR` or setting the mask bit lowers it.
- **The edge.** The CPU sees only the line's 0 to 1 transition (SPRUFK5A 7.2.4, SPRUFE8B 6.3.1), which sets
  `EFR.EXF` (bit 30; bit 1 is `IXF`, the internal-exception flag, which nothing here sets). A second unmasked event while the line is high raises nothing new. A handler that clears `EXF` but
  leaves an unmasked flag set gets no further exception until the line has fallen. `EXF` stays set until `ECR`
  clears it, and a handler that returns with it set is entered again at once.
- **When it is taken.** In any cycle with `EFR.EXF`, `IER.NMIE`, `TSR.GEE` and `TSR.XEN` all set. `GIE` and the
  rest of `IER` do not matter. While one of the enables is clear (in a handler, or in an interrupt handler before
  it sets `XEN` again) the flag waits in `EFR`.
- **Not only at interruptible points.** Nothing architectural holds an exception back (SPRUFE8B 6.1.1.2: "branch
  delay slots will not prevent the recognition"; 6.2: "exceptions can be taken at noninterruptible points"). Taken
  in a branch's delay slots, `NTSR.IB` is set and the branch is lost; taken while the loop buffer runs or drains,
  `NTSR.SPLX` is set and the loop is discarded. Either means the handler must not return with `B NRP` (6.2.4).
  `state()["exception_blocked_count"]` counts them.
- **Entry** (Tables 6-2 and 6-3). `NRP` is the first packet not executed, `NTSR` is `TSR` plus `IB`, `SPLX` and
  `HWE` (bit 16). In `TSR`, `GIE`, `SGIE`, `XEN`, `CXM`, `INT` and `SPLX` are cleared and `EXC` is set; `CSR.GIE`
  and `IER.NMIE` are cleared. The handler at `ISTP + 0x20` starts 9 cycles later. `B NRP` restores `TSR` from
  `NTSR` and sets `NMIE`.
- **Counts.** `state()["exception_count"]` is the number taken; they are not in `interrupt_count`.

Interrupt entry clears `TSR.XEN` (SPRUFE8B Table 5-3), and `XEN` is writable in supervisor mode (Table 2-23), so
a handler that wants the exception live while it runs sets it again itself.

Not modelled, and an error if reached: an exception recognised while `TSR.EXC` is still set (the chip goes to the
reset vector, 6.3.4), and one during a loop buffer reload. Not as the manual: `EXF` is set in the cycle of the
edge, not two cycles later, and the handler starts 9 cycles after the cycle the exception is taken (the manual's
latency is 13 cycles from the edge); the NMI input is not modelled; `SWE` entry still leaves `XEN` and `INT` as
they were, where Table 6-3 clears them. Whether the chip latches an edge in `EFR.EXF` while `XEN` or `NMIE` is
clear is this model's reading of 6.3.2, which lists the flag and the enables as separate conditions.

Tests: `tests/test_board.py`, the three `test_external_exception_*` (entry and return in three polling modes, the
enables, the edge, a point that is not interruptible).

## Register capture (2026-11-24)

For comparing a firmware's drivers with the stock's, write by write. The calls (`cpu.py`):

| Call | Returns |
|---|---|
| `capture_start(ranges, writes_only=False, limit=1 << 22)` | Captures every guest MMIO access to the address ranges `[(start, end), ...]` (end exclusive, 1 to 64 ranges). Reads are kept unless `writes_only`. Identical reads in a row (same PC, address, size and value: a poll) fold into one row with a `repeat` count. Starting again clears the earlier capture. |
| `capture_take(stop=False)` | The rows so far, oldest first: `cycles`, `pc` (0xFFFFFFF0 for an EDMA transfer), `address`, `value`, `size`, `write`, `repeat`. Taken rows are removed, so a long run can be drained in pieces with nothing lost. At most `limit` rows wait; past that, new rows are dropped and the call raises. While the capture is on, a trailing read row is held back, because it may still fold more reads; `stop=True` ends the capture and returns it. |
| `codec_log(since=0)` | `(rows, next_since)`: the codec's I2C register writes and reads in order (`sequence`, `cycles`, `page`, `register`, `value`, `read`). The model keeps the latest 65,536 rows, and the call raises if rows from `since` on were already dropped. `codec_state()["trace"]` still lists the writes only. |
| `sd_log(since=0)` | `(rows, next_since)`: the SD card's commands in order (`sequence`, `cycles`, `command` such as "CMD55" or "ACMD41", `index`, `argument`, `response` (the first response word), `state` (the card state after it), `answered`, `long`). The latest 65,536 are kept. `sd_state()["trace"]` keeps its latest 128. |

Host-side `cpu.read` and `cpu.write` are not captured: only the guest's own accesses (and EDMA's) are.

`mmio_trace()` is unchanged: it holds the latest 1,024 accesses of every kind.

`stock_register_capture.py --conditional` runs the stock 3.2.174 through the phases in its docstring:
- boot;
- the cable attached, bus reset and enumeration;
- the first bulk OUT and IN transfers;
- SET_INTERFACE on and off;
- suspend and resume, then detach;
- REC SRC through each input group;
- power-off;
- in a second run, card-reader mode as far as the emulator goes.

It writes `work/register-capture/raw.json`. With `--common smpltrek|lofi12|cydrums` it runs a product-neutral scenario instead, and `stock_register_diff.py` compares the three products' tables ([common/](../docs/stock-register-writes/common/README.md)). `stock_register_tables.py` turns that into
[docs/stock-register-writes/](../docs/stock-register-writes/README.md). Register names, widths, reset values and
fields come from `register_map.json`, which `register_map_build.py` rebuilds from SPRUH79C and SLAS509G.

**Reset values against SPRUH79C** (`register_reset_audit.py`). The script reads a fresh board register by register, each at its own width, and compares only the bits the TRM gives.

Since 2026-11-24 the model takes these from the TRM (all were 0 or other values before):

| Register | Reset | Note |
|---|---|---|
| USB0 INTRTXE, INTRRXE, INTRUSBE | 0x1F, 0x1E, 0x06 | at power-on and after each CTRLR reset |
| McASP0 ACLKRCTL, ACLKXCTL | 0x20, 0x60 | |
| McASP0 AHCLKRCTL, AHCLKXCTL | 0x8000 | |
| I2C0 ICSAR | 0x3FF | |
| SYSCFG0 CFGCHIP2 | 0xEF00 | PHY and OTG powered down, USB0OTGMODE 3 |
| SYSCFG0 SUSPSRC | 0xFFFFFFFF | |
| SYSCFG0 MSTPRI0-2 | 0x44442222, 0x44440000, 0x54604404 | |
| SYSCFG0 CFGCHIP3, CFGCHIP4 | 0xFF00 | |
| PSC0/PSC1 PDCTL0/1 | 0x001FF101 | |
| EDMA3CC QWMTHRA | 0x1010 | |
| MMCSD0 MMCST1 | 0x2 | FIFOEMP and DXEMP read 0 until MMCFIFOCTL is written or data moves; after that they follow the FIFO |

The stock and Enaga write all of these before relying on them. The remaining differences are deliberate or not worth modelling:

| Register | TRM figure | Emulator | Why |
|---|---|---|---|
| SYSCFG0 KICK0R, KICK1R | 0 | the unlock keys | the bootloader's assumed hand-off (unlocked); not traced |
| PSC0 modules 11, 12, 15; PSC1 modules 24-31 (MDCTL/MDSTAT) | SwRstDisable | Enable | the register figure gives the generic reset; SPRUH79C Tables 8-1 and 8-2 list these modules as Enable by default |
| PSC1 module 6 (DDR2) | SwRstDisable | Enable | the bootloader's assumed hand-off (the app runs from DDR) |
| PSC0/PSC1 PDSTAT0/1 | 0 | 1 (on) | the always-on domain is on whenever the chip runs |
| I2C0 ICDMAC | 0x3 | 0 | I2C DMA events are not modelled; a 3 here would promise events that never come |
| MMCSD0 SDIOST0 | 0x1 | 0 | DAT1 level; SDIO is not modelled |
| McASP0 XSLOT | 0x17F | 0 | the current transmit slot counter, a live value |
| USB0 REVID | 0x4EA1 | 0x4EA10800 | a parsing artefact: SPRUH79C's register table gives 0x4EA10800, as the model does |

**PSC module checks (2026-11-24).** Every guest or EDMA access to a peripheral whose PSC module is not in the Enable state is recorded:
- `psc_violations(since=0)` returns `(rows, next_since)`. Each row has `cycles`, `pc`, `address`, `write`, `psc`, `module` and `state` (`SwRstDisable`, `SyncReset` or `Disable`).
- The module map is SPRUH79C Tables 8-1 and 8-2:
  - PSC0: 0-2 EDMA3 CC/TC0/TC1, 4 SPI0, 5 MMC/SD0, 9 UART0;
  - PSC1: 1 USB0, 3 GPIO, 6 DDR2, 7 McASP0, 10 SPI1, 11 I2C1, 12 UART1, 13 UART2.
- I2C0, the timers, SYSCFG and the PSCs have no module and are never flagged.
- Recording never stops the guest. `psc_strict(True)` makes the first violation fault instead.
- `psc_modules()` lists every module's MDCTL and MDSTAT state. Its `assumed` flag marks states the board starts with as an assumed bootloader hand-off (DDR, and GPIO with the hand-off) rather than SPRUH79C's default; what BOOT 1.0.17 really leaves is not traced.
- Before this, only EDMA, GPIO and SPI accesses with their module off faulted, and they still do.

The stock 3.2.174, through every phase of `stock_register_capture.py`, makes two kinds:
- At boot, `fn_C1662C38` reads and writes UART1's PWREMU_MGMT (0x01D0C030) while PSC1 module 12 is still SwRstDisable, before its own PSC enable. Either the chip tolerates it or the bootloader leaves UART1 on; neither is known. (2026-12-02: BOOT 1.0.17 run here makes the same access with the module off and leaves it off at the jump, and the unit boots through both, so the chip tolerates it. Inference from a simulated run.)
- In card-reader mode only, a DEVCTL read (0x01E00460, PC 0xC15E2000) while it cycles PSC1 module 1 through Disable to reset USB0.

No USB0 access happens with the module off in any other phase.

## UART receiver time-out, and stopping at an event (2026-12-04)

**Receiver time-out.** UART0, UART1 and UART2 now raise the 16550's character time-out, from SPRUH79C
30.2.5.3.1 and Tables 30-4 and 30-11. Nothing here was measured on a unit.

- It occurs in the FIFO mode when the receiver FIFO holds at least one character and four character times
  have passed since the latest character went in or was read out. A character time is the word length plus
  three bit times whatever the parity and stop bit settings (Table 30-4): 44 bit times for 8-bit words.
- With ERBI set and the FIFO under its trigger level, IIR reads `0xC` and the UART's event is raised once.
- A read of RBR, a new character, clearing the receiver FIFO or URRST = 0 clears it and restarts the timer.
- At or above the trigger level IIR goes on reading data-ready (`4`), and the event is raised again each
  time the timer runs out: Table 30-11 says the data-ready interrupt "is asserted again".
- Who it changes: a firmware with a trigger level above 1, at the tail of a burst. Stock and Enaga use a
  level of 1 and drain the FIFO in their handlers, so their runs are unchanged (the full suite passes).

**EDMA events (2026-12-04).** From SPRUH79C 30.2.9 and the data sheet's event table (SPRS590G Table 6-12:
UART0 8 and 9, UART1 12 and 13, UART2 30 and 31), in the FIFO mode with FCR's DMAMODE1 set:

- **Receive:** an event when the receiver FIFO's level reaches the trigger level, and when the receiver times
  out. It does not depend on IER.
- **Transmit:** an event when the last byte leaves the transmitter FIFO for the shift register, and when UTRST
  takes the transmitter out of reset.
- A PaRAM set whose source stays at RBR (SRCBIDX 0) drains the FIFO a byte an event at trigger level 1.
  `tests/test_board.py` receives the panel MCU's stream that way into a ring of two linked sets, with the
  UART's interrupt off, and loses nothing.
- Not modelled: the manual's "not asserted if the data at the top of the receiver FIFO is erroneous" (the model
  has no per-character errors).

**Stopping at an event.** `cpu.run_until(cycles, interrupt=n)` runs to the next entry to CPU interrupt *n*,
and `cpu.run_until(cycles, edma=c)` to the next completion of EDMA3_0 channel *c* (a transfer that takes the
channel's CCNT to 0, the moment a completion interrupt is posted if TCINTEN is set). `count=k` asks for the
*k*-th. The state returned has status `stopped`, or `budget` if the event did not come in `cycles`.

- An interrupt entry stops one cycle after the interrupt is taken, 8 cycles before the first instruction at
  its vector, so an input injected there is seen by that handler.
- It needs no address from the firmware, unlike a breakpoint at the handler.
- The recurrence fast-forward is off during such a run, so the stop is at the event's own cycle. A run with
  stops reaches the same state as one without (`tests/test_board.py`).

## Data cache model (2026-12-04)

The emulator's memory is coherent and a cache miss costs nothing, so a buffer layout that thrashes the unit's
cache looks free here. `cpu.cache_model()` adds the megamodule's data caches as an **observer**: it counts the
hits and misses of the CPU's loads and stores and changes nothing else. No cycle is charged, and a run with
it reaches the same state as one without.

```python
cpu.cache_model()                 # from here on; empty caches, empty counts
cpu.run(600_000_000)
stats = cpu.cache_model_stats()   # rows by fetch packet address, and their total
import cache_report
table = cache_report.symbols("app.elf", "tools/tic6x/bin/tic6x-elf-nm")
print(cache_report.text(stats, table, per=frames, unit="frame"))
```

What is modelled, from SPRUFK5A chapters 3 and 4 (`core/cache.h`):

- **L1D:** two ways, 64-byte lines, read-allocate only. A store that misses goes on to L2 and allocates nothing
  in L1D. A written line replaced in L1D is written back to L2.
- **L2:** four ways, 128-byte lines, allocates on a load or a store miss. Replacing a written line is counted
  as a writeback.
- Both replace the least recently used line of the set.
- The sizes are the guest's own L1DCFG and L2CFG, and what is cacheable its MAR bits. A mode change empties
  that cache.
- The guest's block and global invalidate and writeback operations are followed. One on L2 acts on L1D too.
- **L1P** (added 2026-12-07, after unit session 24): direct-mapped, 32-byte lines, its size from L1PCFG. Each
  packet issued outside a loop buffer reads the lines it spans; a miss goes to L2, which allocates the line as for
  a data read. Each row counts `l1p_misses`, `l1p_l2_misses`, and `l1p_branch_misses`: the misses on neither the
  line after the one fetched before nor the line after the last miss, which a sequential fetch-ahead wouldn't
  have covered; `l1p_l2_branch_misses` splits `l1p_l2_misses` the same way. L1PINV, L1PIBAR and the L2
  invalidates empty it.

What is not: any cost in cycles (`cache_report.estimate` adds them afterwards), the freeze modes, the write
buffer's merging, and lines made stale by a DMA or host write. Compiled blocks and the recurrence fast-forward are off
while it runs, so it is slower.

**Checked against a known case (simulated, 2026-12-04).** STRATA's HALL reverb cost about 40 points of load on
a unit against 4-5 here, because its eight delay rings were 64 KiB apart and their write heads shared one L2 set
(STRATA `docs/BUDGET.md`). The real app (STRATA `9a430e9`, Enaga `5adbf62`, cl6x) was run in its `ambient`
scenario with the model on for 600 M cycles (77,419 frames), once as it is and once with the rings 64 KiB apart
again:

| L2 misses a frame | rings 64 KiB apart | STRATA's fix (each ring 1,056 frames further on) |
|---|---|---|
| `strata_hall_passes` | **8.62** (8.28 of them stores) | **0.78** |
| the whole firmware and app | 10.13 | 2.49 |
| L2 writebacks, whole | 9.11 | 1.31 |

STRATA's own figures for that function are 8.48 and 0.53 (its replay of the one effect) and 8.61 and 0.76 (its
host engine under cachegrind). The next functions here are its long delay (0.47) and classic reverb (0.43).
The peak audio load was the same in both runs (144,062 and 144,064 cycles), as it must be with no cost charged.

### Counts by interrupt, and an estimate of the unit's load (2026-12-04)

Each row of `cache_model_stats()` now carries `interrupt`: the CPU interrupt the accesses ran in (the outermost
if they nest), or 0 outside any. `cache_report.by_function(rows, table, interrupt=n)`, `totals(rows, interrupt=n)`
and `text(..., interrupt=n)` keep to one of them, so the misses of an audio callback can be told from the
main loop's. A handler that never returns with `B IRP` is not seen to end; nothing here depends on that for
Enaga or stock.

`cache_report.estimate(counts, costs)` turns counts into the cycles they would add on the chip; the emulator
itself still charges none. `cache_report.UNIT_COSTS` are **measured on a SmplTrek** (Enaga's unit sessions 17, 20
to 26, 2026-12-05 to 10: timed loops in cacheable DDR, TSCL; each cost is the unit's figure less the same loop's
cycles here, where no miss is charged). Corrected 2026-12-10 after session 26: sessions 19 to 25 ran with the unit's USB
audio open, which raised their DDR and program-cache figures (below).

| Access | Cycles on the unit | Charged by `estimate` |
|---|---|---|
| a load that hits L1D | 5.0 to 5.1 | nothing: the emulator's own cost |
| a load that misses L1D, served by L2 | 18.0 dependent (s17, s21); 8.1 eight in flight (s21) | 13 (the dependent figure) |
| a load that misses L2, served by DDR | 143.1 (s17), 143.4 (s26) dependent; 143.0 independent (s26) | 138 |
| the same, replacing a written L2 line | 200.8 (s17), 200.6 (s26) | 138, and 58 for the writeback |
| a store that misses L1D and hits L2 | 6.3 a word store (s21; 1.0 here) | 5.3 |
| a store missing both, replacing a clean line | 160.9, 161.1 (s20, s21) | 129 (31 too little) |
| stores missing both, three in four replacing a written line | 187.1 (s17) | 129, and 58 for the writeback |
| code that misses L1P, in sequence | nothing measurable (s23, s24) | nothing |
| a call into code L1P doesn't hold, out of sequence | 16.2 to 17.6 a call (s26) | 17 a `l1p_branch_misses` |
| the same, missing L2 too | 297 more (s26) | 297 more a `l1p_l2_branch_misses` |
| code that misses L2, in sequence | not measured | nothing |
| two accesses of a packet in one L1D bank | 1 (s26, and SPRUFK5A 3.3.6.1) | 1 a `bank_conflicts` |

L2 hits overlap when loads don't depend on each other; L2 misses don't overlap at all. The store miss is kept at 129
plus 58 rather than 160 plus 58 because the rings app (below), whose store misses replace written lines, comes out
3.8 points above the unit with the latter and within 0.6 with the former.

**Checked against a unit (Enaga's `tests/apps/rings`, session 17 build `4f060a6`, simulated here).** The app does
the same work on eight 64 KiB rings in two layouts, one with every write head in one L2 set:

| | Emulator's own cost | Misses a frame, in the audio interrupt | Estimate | Unit (profiler samples) |
|---|---|---|---|---|
| `rings_together` | about 2.3% of the CPU | 8.00 L2 load, 8.00 L2 store, 7.99 writebacks | **35.9%** | **36.2%** |
| `rings_apart` | about 2.3% | 0.20, 0.25, 0.24 | **3.3%** | **2.8%** |
| the whole audio load | 4.7% (peak) | | **39.3%** | **40.1%** (average) |

The emulator's own cost per function is half its 4.7% audio load each; the PC sampler did not resolve the two
functions.

The STRATA runs above, in Enaga's audio interrupt (CPU interrupt 8) alone:

| A frame, in the audio interrupt | rings 64 KiB apart | STRATA's fix |
|---|---|---|
| L2 load misses | 1.12 | 1.29 |
| L2 store misses | 8.82 | 1.00 |
| L2 writebacks | 9.00 | 1.21 |
| L1D load misses served by L2 | 8.22 | 8.01 |
| L1D store misses served by L2 (charged nothing) | 57.2 | 64.9 |
| Estimated cycles added, at the unit's costs | 1,921 (24.8 points) | 481 (6.2 points) |
| The emulator's own peak load | 29.0 points | 29.0 points |

- The estimate for HALL's fix is 18.6 points, where the one unit report said "about 40" (one reading of the
  load, with pads playing). The rings app, which isolates the same clash, agrees with its unit figures to within
  a point, so the costs are trusted and the rest of HALL's gap is not explained.
- With the fix the estimate puts the unit at about 35 points where the emulator says 29.
- 60 or so stores a frame miss L1D and hit L2. They are charged nothing because that case was not measured; if
  the write buffer makes them cost anything, both columns rise together.
- The main loop's misses (interrupt 0) would add 0.7 points and are not part of an audio load.

**Unit session 20, and the stores that miss L1D (2026-12-07).** Enaga's `tests/apps/memcost` measured on a unit: a load
that misses L2 at 152.5 cycles (147 more than a hit, against session 17's 138), a written line replaced at 58 more
(the same), and a store to a line in neither cache at 160.9. Session 17's store figure, read again, had a written line
replaced on three stores in four, so its own miss is about 144. Enaga's CAPACITY workload, run here at the unit's
seven sizes with the model on (simulated), costs 1.31 to 1.34 times the emulator's cycles on the unit, and session
17's costs explain only 35 to 55% of that gap:

| Size | Here | Unit | Gap | Session 17 costs' estimate | Left | Stores missing L1D |
|---|---|---|---|---|---|---|
| 4 x 4 | 113,572 | 152,247 | 38,675 | 13,444 | 25,231 | 2,923 |
| 10 x 0 | 98,505 | 129,958 | 31,453 | 7,402 | 24,051 | 3,369 |
| 10 x 2 | 139,510 | 187,293 | 47,783 | 16,914 | 30,869 | 3,636 |
| 10 x 4 | 179,558 | 239,005 | 59,447 | 24,780 | 34,667 | 3,805 |
| 10 x 8 | 260,166 | 345,000 | 84,834 | 41,994 | 42,840 | 4,042 |
| 16 x 4 | 245,518 | 327,167 | 81,649 | 36,615 | 45,034 | 4,594 |
| 10 x 12 | 340,710 | 446,945 | 106,235 | 58,531 | 47,704 | 4,198 |

What was left fitted 5.5 cycles a store that misses L1D and hits L2 plus 0.5 cycles a store.

**Unit session 21 (2026-12-07) measured that store: 6.3 cycles a word store to lines L2 holds and L1D doesn't**,
against 1.0 for the same loop here, so 5.3 more; it is now in `UNIT_COSTS`. Session 21 also put the dependent L1D
miss at 18.0 again, overlapped L1D misses at 8.1 (1.4 here), and independent L2 misses at 153.0, no faster than
dependent ones. With the updated `UNIT_COSTS`, CAPACITY comes out 4.7 to 6.2% below the unit at every size:

| Size | Here plus `UNIT_COSTS` estimate | Here plus `FITTED_COSTS` estimate | Unit |
|---|---|---|---|
| 4 x 4 | 142,847 (−6.2%) | 150,590 (−1.1%) | 152,247 |
| 10 x 0 | 123,807 (−4.7%) | 131,026 (+0.8%) | 129,958 |
| 10 x 2 | 176,157 (−5.9%) | 186,497 (−0.4%) | 187,293 |
| 10 x 4 | 225,312 (−5.7%) | 238,761 (−0.1%) | 239,005 |
| 10 x 8 | 325,204 (−5.7%) | 344,810 (−0.1%) | 345,000 |
| 16 x 4 | 307,817 (−5.9%) | 326,971 (−0.1%) | 327,167 |
| 10 x 12 | 423,946 (−5.1%) | 449,780 (+0.6%) | 446,945 |

The 4.7 to 6.2% left fits a cost a load, a cost a store or a share of the core's cycles equally well, so its source
isn't known (the program cache isn't modelled, for one). `cache_report.FITTED_COSTS` carries it as 0.5 cycles a store
(fitted, not measured). CAPACITY's reverb, whose delay-line writes make 1,127 stores a block that miss L1D and hit
L2, comes to 15,691 cycles with `UNIT_COSTS` and 17,332 with `FITTED_COSTS` (unit 18,451; 6,238 here; 9,654 with
session 17's costs). The rings app comes to 36.8% (unit 36.2%) and 3.9% (unit 2.8%): its eight scattered stores a
frame cost less than the measured burst of word stores, which session 22's bursts of 16, 256 and 1,024 lines should
explain.

**Unit session 22 (2026-12-07): the store cost depends on the burst.** Stores a line to lines L2 holds and L1D
doesn't cost 2.2 cycles more than here over a burst of 16, 4.5 over 256 and 4.6 over 1,024 (stores that hit L1D: 0.2
more). The DDR figures repeated (an L2 load miss 147.0, a writeback 66.7 this time). The cache model now simulates
a write buffer as an estimate: stores that miss L1D and hit L2 take an entry, an entry drains every 6 cycles, and a
store finding all 7 taken waits (`write_buffer_stalls` in each row; `cpu.cache_write_buffer(depth, drain,
read_waits)` changes it). Depth 7 and 6 cycles fit the three bursts, and give 5.0 a word store in a long run against
session 21's 5.3, which the fit didn't use. **But it doesn't fit real code:** charged instead of the flat 5.3
(`cache_report.BUFFER_COSTS`), CAPACITY comes out 7.7 to 12.9% below the unit, against 5.2 to 6.5% with the flat
cost. The buffered stores there wait 2.2 to 2.8 cycles each, and the biquads' 589 stores a block, spread among
their arithmetic, wait none, while the unit's figures say they cost about as much as a burst. Making a load that
misses L1D wait for the buffer to empty (`read_waits`) changes the result by less than 0.4 points. Only the rings
app's scattered layout comes out better with the buffer (3.3% against the unit's 2.8%; 3.9% with the flat cost).
`UNIT_COSTS` keeps the flat 5.3.

**Unit session 23 (2026-12-07): the program cache costs sequential code nothing.** Enaga's `code_large`, 4,096
dependent multiply-adds as 48 KiB of straight-line code (L1P is 32 KiB), reads 5.0 cycles a step on the unit, as
here. The same steps as a loop (`code_compact`; GCC unrolled it to 32 steps a pass, 128 passes, 166 cycles a pass
here) read 5.9 on the unit against 5.1 here: about 2,900 cycles more in all (24,200 against 21,248), either once
or about 23 a pass. It isn't a
cost on every taken branch: CAPACITY lands 9,400 to 22,300 branches a block (counted with a trial counter, not
kept), and what `UNIT_COSTS` leaves unexplained comes to about one cycle a branch and fits branches worse than
loads, stores or cycles. The 5 to 6% left in CAPACITY is still unexplained. The writeback read 60 this time (58,
58.5, 66.7 before); it stays at 58.

**Unit session 24 (2026-12-07): branching into code L1P doesn't hold costs about 23 cycles.** `code_compact` read
5.1 this time, as here, so session 23's 5.9 belonged to that session; a warm call and a 1,024-step call read the same.
Two new readings call 64 small functions (4 fetch packets each) 512 times through a table, after `code_large` has
filled L1P: packed into 8 KiB they read 7.5 cycles a step, as here; each aligned to 1 KiB, so that every call
misses L1P, they read 10.4. That is 11,900 cycles a run. The cache model, now with L1P, counts 2,048 misses a run
in the spread functions and 256 in the packed ones, and the packed ones cost nothing: misses that follow on from
the line before are covered by the fetch. Counting only misses out of sequence, the spread run has 506 to 519 more
than the packed one, so **23 cycles each**, now `l1p_branch_miss` in `UNIT_COSTS`. It fits every program-cache
reading: `code_large` and a cold `code_compact` have about one such miss a call.

**It isn't CAPACITY's missing 5%.** CAPACITY's audio interrupt (counted again here on Enaga `9c97b7e`) makes about
520 L1P misses a block at every size, 55 of them out of sequence, so 1,250 cycles: 0.4 to 0.8 points. The code
now also competes with data for L2, which adds a few L2 misses a block. With `UNIT_COSTS` CAPACITY now comes out
4.2 to 4.9% below the unit; `FITTED_COSTS` carries the rest as 0.4 cycles a store (was 0.5), within 0.5% at every
size:

| Size | Here | Here plus `UNIT_COSTS` estimate | Here plus `FITTED_COSTS` estimate | Unit |
|---|---|---|---|---|
| 4 x 4 | 113,572 | 145,371 (−4.5%) | 151,564 (−0.4%) | 152,247 |
| 10 x 0 | 98,505 | 124,549 (−4.2%) | 130,319 (+0.3%) | 129,958 |
| 10 x 2 | 139,524 | 178,096 (−4.9%) | 186,362 (−0.5%) | 187,293 |
| 10 x 4 | 179,586 | 228,593 (−4.4%) | 239,350 (+0.1%) | 239,005 |
| 10 x 8 | 260,218 | 328,583 (−4.8%) | 344,267 (−0.2%) | 345,000 |
| 16 x 4 | 245,542 | 311,018 (−4.9%) | 326,338 (−0.3%) | 327,167 |
| 10 x 12 | 340,771 | 428,223 (−4.2%) | 449,010 (+0.5%) | 446,945 |

A code fetch that misses L2 too (from 4 to 28 a block here) hasn't been timed and is charged nothing; at an L2 load
miss's 147 it would close up to another 0.9 points.

**Unit session 25 (2026-12-07): a cost a call, and a code fetch that misses L2.** Functions of 2, 4 and 8 fetch
packets, spread so that every call misses L1P, cost 16.4, 23.2 and 23.2 cycles a call above here (17.2 above their
packed version at 8 packets). A cost a packet would have read 12, 23 and 46, so the charge stays one 23 a miss out
of sequence. 16 run-time copies of one function in a single L2 set, so that every call misses L2 as well, cost
310.8 a call more than the same 16 in different sets: the model counts one `l1p_l2_branch_misses` a call there and
none in the other, so **311 more**, about twice a data L2 miss. Only the misses out of sequence are charged; a code
fetch in sequence that misses L2 hasn't been timed. `call_packed8` (8-packet functions packed into 16 KiB) reads
6.0 a call above here, where the model sees only misses in sequence, as in `branch_packed`, which reads as here:
not explained.

With the code L2 cost CAPACITY comes out 3.7 to 4.7% below the unit with `UNIT_COSTS`; the program cache now makes
0.7 to 1.0 points of the estimate. `FITTED_COSTS` carries the rest as 0.36 a store:

| Size | Here | L1P misses out of sequence | L2 too | Here plus `UNIT_COSTS` | Here plus `FITTED_COSTS` | Unit |
|---|---|---|---|---|---|---|
| 4 x 4 | 113,572 | 54 | 0.9 | 145,657 (−4.3%) | 151,231 (−0.7%) | 152,247 |
| 10 x 0 | 98,505 | 44 | 0.5 | 124,703 (−4.0%) | 129,897 (0.0%) | 129,958 |
| 10 x 2 | 139,524 | 54 | 1.2 | 178,464 (−4.7%) | 185,905 (−0.7%) | 187,293 |
| 10 x 4 | 179,586 | 55 | 1.7 | 229,111 (−4.1%) | 238,792 (−0.1%) | 239,005 |
| 10 x 8 | 260,218 | 54 | 4.3 | 329,919 (−4.4%) | 344,035 (−0.3%) | 345,000 |
| 16 x 4 | 245,542 | 55 | 3.1 | 311,978 (−4.6%) | 325,767 (−0.4%) | 327,167 |
| 10 x 12 | 340,771 | 55 | 7.0 | 430,409 (−3.7%) | 449,118 (+0.5%) | 446,945 |

`cpu.cache_model()` called while the model is already on now empties the caches and counts as documented; before, it
kept them, so a second measurement in one emulation summed with the first.

**Unit session 26 (2026-12-10): USB audio was in the older figures, and L1D bank conflicts.** This corrects the costs
and the conclusions above that rest on them.

*USB audio.* `memcost`'s runs of more than about 43,000 cycles all came out about 2,850 cycles shorter than in session 25
(`branch_spread` 2,867, `call_packed8` 2,816, `call_spread8` 2,867, the runs of 30,720 cycles or less unchanged), and
the long DDR figures 7 to 8% lower. Windows had the unit's USB audio open in session 25 and not in 26: the unit's status
counted 16 USB interrupts a millisecond (two every 125 us) against none. A run longer than the gap between two pairs
can't avoid them, so the least of several runs still has one. Session 17, also without USB audio, read a DDR load at
143.1, where session 26 reads 143.4 and sessions 20 to 25 151 to 155. That `memcost`'s 2,850 is more than the 1,900 cycles
the unit counts inside the two handlers would be the entry and exit code missing the caches the test has just filled;
this part is inferred. The corrected costs: an L2 load miss 138 (was 147), a call into code L1P lacks 17 (23), one L2 lacks
too 297 more (311). Functions of 2, 4 and 8 packets now cost 16.2, 17.6 and 17.1 a call, and `call_packed8`'s
unexplained 6.0 a call is 0.5.

*Bank conflicts.* L1D has eight 32-bit banks, and two accesses of one execute packet that need the same one cost a cycle
(SPRUFK5A 3.3.6.1, with the exceptions listed there). The model counts them as `bank_conflicts`. Charged one cycle each
in a trial, they take the figures of Enaga's BENCH (cl6x) within 4 cycles or 0.3% of the unit from 47 of 89 to 61, most
of the new ones exactly: `saturator` 4,091 here, 194 conflicts, 4,285 on the unit; `compressor_stereo` 3,833, 4,026, 4,026;
`ramp_stereo_add` 288, 416, 416. The largest left are stores that miss L1D: `flanger` (4,145 here) is 4,405 with
its conflicts, 5,014 with 5.3 a store miss too, and 5,217 on the unit. `tan_pi_buffer`, `sqrt_buffer` and
the sample players stay 5 to 12% below the unit and aren't explained.

*CAPACITY's missing 4 to 5% is USB audio's share.* With the corrected costs and the conflicts (1,170 to 1,370 a block, most
in the reverb) the estimate is still below the unit, by the share in the last column. Session 20 had USB audio
open, its handlers may interrupt the audio callback, and the unit's own counters put them at 3.1 to 4.0% of the time. So
nothing fitted is needed, and `FITTED_COSTS` (0.36 a store) is gone. A CAPACITY run with the unit's USB audio closed should
read the estimate column; that hasn't been done.

| Size | Here | Estimate | Unit (USB audio open) | Unit's share left over |
|---|---|---|---|---|
| 4 x 4 | 113,595 | 147,094 | 152,247 | 3.4% |
| 10 x 0 | 98,528 | 126,975 | 129,958 | 2.3% |
| 10 x 2 | 139,533 | 180,326 | 187,293 | 3.7% |
| 10 x 4 | 179,580 | 230,060 | 239,005 | 3.7% |
| 10 x 8 | 260,194 | 331,239 | 345,000 | 4.0% |
| 16 x 4 | 245,540 | 313,217 | 327,167 | 4.3% |
| 10 x 12 | 340,737 | 431,302 | 446,945 | 3.5% |

**Ceremony's BENCH, and L1P misses in sequence (2026-12-11).** Ceremony (an Enaga app, 508 KiB, v0.2.0) played its three
BENCH cases on a unit at 1.59 to 1.68 times the emulator's mean load (1.38 to 1.50 with the unit's USB audio closed). Its audio path doesn't fit L1P: about 2,000 L1P
misses a block, 1,800 of them in sequence, against CAPACITY's 520.

- The model now counts `l1p_sequence_stalls`: for a miss on the line after the one fetched before, 6 cycles less
  those since that line was first issued. That is SPRUFK5A 2.7.2 and Table 2-13 (L2 cache): nothing at one instruction
  a cycle, as sessions 23 and 24 timed, and 5 cycles for a fetch packet that is one execute packet.
- **Timed on a unit, session 28 (2026-12-11, USB audio closed):** straight-line code of 1, 2, 4 and 8 instructions a
  cycle takes 8.0, 6.0, 6.0 and 6.0 cycles a fetch packet with L2 holding it (8.0, 4.0, 2.0, 1.1 from L1P), the
  model's figures exactly. The stalls are in `UNIT_COSTS` at one cycle each.
- With L2 lacking the code too, the same code takes 40.8 cycles a packet at every density: 163 a 128-byte line.
  `UNIT_COSTS` charges 135 for a code fetch in sequence that misses L2 (`l1p_l2_sequence_miss`), on top of the
  stalls: 131 fits code of one instruction a cycle, 139 denser code.
- The release package on Enaga `7fe647e`, simulated here over 6,000 blocks a case, against the unit in session 28
  (load in percent of the block):

| Case | Here, mean | Plus `UNIT_COSTS`: mean, p99, peak | Unit: mean, p99, peak |
|---|---|---|---|
| DEFLT | 14.0 | 19.1, 22.8, 23.5 | 19.3, 23.6, 28.1 |
| FX | 14.9 | 20.9, 25.4, 26.4 | 21.1, 25.7, 26.7 |
| STRES | 20.4 | 30.1, 34.9, 36.5 | 30.6, 36.4, 43.1 |

- The mean is 1 to 2% under the unit's and the 99th percentile 1 to 4%. The unit's peak is up to 19% over.
- The first unit run read 22.1, 24.5 and 34.3: 2.8 to 3.7 points more. A computer had the unit's USB audio open
  then. Here an open stereo input adds only 0.6 to 0.8 points, so the emulator's USB audio is cheaper than the
  unit's by about 2 to 3 points of a block.
- The unit's PC sampler at 1,500 us (9/8 of a block) looks at 8 fixed places in the block, 3 of them in the
  callback, so its shares by function are three probes and not where the time goes. `memset` had 9.0% of the
  samples; here it is 0.4% of the block, all in the block's first 4,000 cycles, where one probe lands.

**Unit session 29 (2026-12-13): every block, the cache controller's block operations, bursts of stores.** The unit
counted every block's cycles in steps of 2,048 through ceremony's BENCH (Enaga `6cceeaa`, USB audio closed). The
same build and package here, 6,000 blocks a case:

| Case | Plus `UNIT_COSTS`: mean, p99, peak | Unit: mean, p99, peak | The block after a screen frame: here, unit |
|---|---|---|---|
| DEFLT | 19.5, 23.5, 24.5 | 19.5, 23.9, 26.4 | 23.4, 24.0 |
| FX | 21.3, 25.7, 26.9 | 21.4, 26.2, 27.3 | 25.6, 27.0 |
| STRES | 30.4, 36.1, 39.9 | 30.5, 36.6, 40.8 | 35.3, 36.4 |

- **The peaks are the block after each screen frame.** Both histograms have a second hump of one block in 37.5 (the
  screen's 20 frames a second), 4 to 5 points over the rest. Here that block has about 1,000 more L1D store misses
  and 50 more code lines to fetch from memory: the frame's drawing put them out of the caches. Nothing else is
  needed to explain it; the CPU's slower memory accesses while EDMA copies are still not modelled. The unit's column
  is its highest 1 block in 37.5, which in FX includes single slow blocks at the case's end.
- **The cache controller's block operations take time on the chip and none here.** `dmacost` on the unit: an
  invalidate (L2IWC) 214 cycles a KiB at 128 KiB and 1 MiB, cached or not; a writeback of written data (L2WIWC)
  1,449 a KiB. The model counts `block_op_words` (the words of each L2 block operation's range) and
  `block_op_writebacks` (the 128-byte blocks it wrote back), and `UNIT_COSTS` charges 0.84 and 154. Enaga's audio
  interrupt invalidates 512 bytes and writes back 512 each block: 0.2 points. A cost for each operation (132 and
  600 cycles more at 1 KiB) is not charged, nor the global operations or L1D's own, which were not timed.
- **A burst of stores fits the write buffer, not the flat cost.** `memcpy` and `memset` of 512 bytes to lines L2
  holds and L1D doesn't, in cycles: unit 422, 494, 3,100 and 414 (aligned to 8, to 4, misaligned, `memset`); here
  with `BUFFER_COSTS` 409, 481, 3,087 and 402; with the flat 5.3 a store 532, 645, 3,793 and 462. The unit's stores
  take 6.0 to 7.0 cycles each whatever the loop's own pace, which is the buffer draining. Ceremony is the other
  way round: `BUFFER_COSTS` gives 18.5, 20.1 and 29.0 against the unit's 19.5, 21.4 and 30.5, 5% low. So the flat
  cost stays the default, and overestimates code that writes long runs to memory L1D doesn't hold.
- A harness reset (`cpu.reset`) starts the cycle count again; the write buffer's times were left from the old count
  and made the next stores wait. It is emptied now.

### What reaches memory (2026-12-05)

The emulator's memory is always coherent, so a guest that forgets to write a cache back, or invalidates what
it has written, still reads the right data here and fails only on a unit. With the model on:

- `cpu.cache_model_lost()` lists written lines the guest dropped with an invalidate that writes nothing back
  (L1DINV, L2INV, L1DIBAR, L2IBAR): `lines`, `bytes` and the first 256 `addresses`. On the chip that data is gone.
- `cpu.cache_model_dirty(begin, end)` lists lines that still hold written data not yet in memory. Anything
  that reads that memory behind the cache (a DMA, another core, or the CPU after an invalidate) would not see it.

## On-chip memory taken by a cache (2026-12-05)

L2 (256 KiB at `0x00800000` and `0x11800000`), L1P and L1D (32 KiB each at `0x00E00000`, `0x00F00000` and their
`0x11` addresses) are RAM only as far as their cache leaves them: a cache takes its memory from the top down
(SPRUFK5A 3.3 for L1D, likewise L1P and L2). **A CPU load or store to the part a cache has taken now stops the
run.** What the chip does with such an access is not documented. The host's `read()` and `write()`, the DMA and
the PRUs are not checked.

- Why: Lofi-12 XT 1.5.205, started by Enaga with L1D all cache, crashed on a unit and ran here. Its start-up
  writes initialised data to L1D RAM at `0x11F00000` (record 5 of its `.cinit`, up to `0x11F03004`) before it sets
  its own cache sizes, so it relies on the bootloader's L1DCFG = 3 (16 KiB of cache, 16 KiB of RAM; measured,
  M1 bench B1). Every one of the thirteen updates has such a record.
- The stock checks start from the bootloader's cache state and are unchanged.

## The card controller's EDMA events (2026-12-10)

Enaga's card driver by EDMA worked here and not on a unit: with build `d0f12bf` no transfer completed (commands stuck
with MMCST0 DRRDY and TRNDNE and no DATDNE). `4219aff` clears the channel's bit in ER before each transfer and works
(unit session 26: 1.4 million sectors read, 750,000 written). The model was wrong in these ways, now changed:

- **The FIFO raises its EDMA event at each level whether or not the command set DMATRIG**: SPRUH79C 25.2.6.1 and 25.2.7.1
  name no condition. Table 16-43 has ER latch an event "even when events are disabled", as the EDMA model already did. So a
  transfer by the CPU leaves the event in ER, and the next DMA read starts a burst early. A write by the CPU raises one
  only once the card has taken data (25.2.7.2's note: none at its start).
- **An EDMA read of an empty receive FIFO returns 0** and is counted in `sd_state()["empty_dma_reads"]`; a driver that clears
  ER keeps it at 0. The CPU's own read of an empty FIFO still stops the run.
- **A full receive FIFO holds the card's clock before a block's CRC too**, so the 64 bytes a burst-ahead transfer leaves
  behind keep DATDNE from coming.
- **A write command is held until its FIFO has data**: a CMD24 that is never fed gets no answer, as on the unit.

With them `d0f12bf` fails here as on the unit (CMD18's read by EDMA ends with an error, DRRDY, TRNDNE, no DATDNE; the driver falls
back to the CPU) and `4219aff` moves everything by EDMA at 46.5 MHz with no empty read. The card still answers at
once: its access and programming times are not modelled.

## EDMA3_0's queues and transfer controllers; TIM34 (2026-12-04)

- **A transfer goes to the controller its queue names.** A channel's queue is its DMAQNUM field, and Q0's
  requests go to TC0 and Q1's to TC1 (SPRUH79C 16.2.11). TC0 is PSC0 module 1 and TC1 module 2. A channel given
  a queue above 1 stops the run: this chip's EDMA3_0 has two.
- **A request for a controller that is not enabled waits.** The event stays pending and the transfer is made
  when the controller's module reaches Enable. The wait is recorded once as a PSC violation with the DMA's PC
  (`0xfffffff0`) at the controller's address (`0x01C08000` or `0x01C08400`); `psc_strict()` makes it a stop.
  Before this, a transfer was made whatever the controllers' state. The manual does not say what the chip does
  here, so this is an assumption (below). Stock and Enaga enable TC0 before they use the EDMA, and their runs
  are unchanged.
- **Transfer durations and the event queues (2026-12-12).** Until now a transfer took no time and the two
  controllers never contended. Enaga's unit session 28 (2026-12-11, `dmacost`) measured what a model needs:
  - DDR to DDR, either controller: 1,626 to 1,631 cycles a KiB (228 to 232 KiB a ms) for transfers of 1 KiB to
    1 MiB, chained or alone. `memcpy` takes 4,140 to 4,250.
  - While TC1 copies, the CPU's own DDR accesses slow down: a load that misses the caches 700 cycles against 143,
    a 128 KiB `memcpy` 14,188 cycles a KiB against 4,222.
  - 1 KiB transfers chained on TC0, the audio's controller, left the audio alone. 4 KiB ones gave one McASP
    transmit underrun and a receive overrun at almost every poll, and the audio stopped until power-off (twice).
    On TC1 no size up to 1 MiB disturbed it.

  What the model does with it:
  - **A transfer between memories holds its controller for 1,626 cycles a KiB.** Its completion (IPR, a chained
    trigger, a link's end) comes at the end. The data is copied when the transfer starts, so the destination is
    whole earlier than on the chip. Only DDR to DDR was timed; other memories are taken to be the same.
  - **A transfer to or from a peripheral (`0x01000000`-`0x01FFFFFF`) still takes no time.** None has been timed. The
    fast verification tier passes unchanged, the Liven boot among its steps.
  - **An event leaves ER for its queue** (16 entries, SPRUH79C 16.2.11) and the queue's controller takes them in
    order, one at a time. An event behind a long transfer waits for it. A second event of a channel whose first is
    still queued is queued too and is not a missed event, as on the unit (`q0_4k_miss 0`).
  - TCSTAT shows PROGBUSY and SRCACTV (bits 0 and 1) while a transfer holds the controller.
  - An empty McASP RBUF reads the word it held last. It used to stop the run; a queued second request reads it so.
  - **Not modelled:** the CPU's slower DDR accesses while a controller copies.
- **`dmacost` here against the unit** (Enaga `6cceeaa`, unit session 29):

| Figure | Here | Unit |
|---|---|---|
| `edma_1k`, `_16k`, `_128k`, `_1m` (cycles a KiB) | 1,709, 1,630, 1,626, 1,626 | 2,856, 1,687, 1,631, 1,626 |
| `q1_*_kbms`, `q0_1k_kbms`, `q0_4k_kbms` | 228 in every case | 228 to 235 |
| `q1_*` and `q0_1k`: missed, underruns, overruns | 0, 0, 0 | 0, 0, 0 |
| `q0_4k_miss` | 0 | 0 |
| `q0_4k_rovr` | 15,631 | 14,870 |
| `q0_4k_xund` | 1 | 1 |
| `q0_4k_gap` (us) | 0: the audio stopped | 0: the audio stopped |

  - A 4 KiB transfer is 6,504 cycles and a McASP slot 3,875, so a word waits past its slot; a 1 KiB one is 1,626.
  - **The transmitter stops at its first underrun (2026-12-13).** The unit's registers after `q0_4k` (session 29):
    XSTAT `0x58` with XDATA clear, the transmit PaRAM set not moving, the receive one moving, ER and EMR clear for
    both, CCERR 0. So after one underrun the McASP asks for no more data until its reset, as SPRUH79C 23.0.21.6.2
    says ("reset the McASP"). Here the transmitter went on asking and underran at every slot; now XUNDRN is set
    once, XDATA is not set again and the word written late stays in XBUF. XSRCLR's reset recovers it. `dmacost`'s
    F1 lines here: XSTAT and RSTAT `0x50`/`0x58`, PaRAM 1 still, PaRAM 0 moving, as the unit.
  - `audio_output()`'s `underruns` counts every slot sent without data, so it keeps rising after the stop.
  - QSTAT0 and QSTAT1 read the head entry's place (the transfer requests so far, modulo 16), the entries now and the
    most there have been. They read 0 before.
  - **A second event is a missed one only on an enabled channel (2026-12-13).** A disabled channel's ER bit just
    stays set. On the unit TIMER64P0's event 10 came every 10 ms with ER bit 10 set and EMR bit 10 clear. Here
    it used to set EMR.
  - `edma_1k` is higher on the unit because its figure includes the poll loop running from an emptied cache.
- **The controllers' own registers (2026-12-11)** read as an idle controller, with the values a unit gave in session
  28 where the manual has none: REVID `0x40008B00`, TCCFG `0x212` (4 FIFO entries, a 64-bit bus, a 128-byte FIFO:
  SPRUH79C Table 16-66), ERRSTAT and ERRDET 0. ERREN and RDRATE are stored, ERRCLR and ERRCMD accepted. The source
  active and destination FIFO sets (from `0x240`) still stop the run.
  - TCSTAT read `0x00000100` on a controller never used, and `0x00001100` and `0x00001900` on used, idle ones. Here
    it is `0x100` with DFSTRTPTR (bits 12-11) stepping at each transfer request. Session 29 confirmed the stepping:
    TC1 read `0x1900`, `0x0100`, `0x0900`, `0x1100`, `0x1900` around four transfers, on the unit and here.
- **QUETCMAP (`0x01C00280`) reads `0x00000010`**, as the unit does: queue 0 to TC0, queue 1 to TC1. SPRUH79C's
  register table leaves the offset out. A write still stops the run.
- **TIM34 counts as a timer of its own (2026-12-09).** In dual 32-bit unchained mode the 3:4 half has its own
  period and event (T64P0 64, T64P1 48, the shared TINTALL on the other two), and Timer64P0's requests EDMA
  channel 11. Before, enabling it stopped the run. Its prescaler (TDDR34, PSC34) still does. The stock firmware
  takes TIM34 out of reset and sets PRD34 without enabling it, so nothing changes for it.
- **Chaining and static sets (2026-12-09).** TCCHEN and ITCCHEN trigger the channel the completion code names, and
  a STATIC set is neither updated nor linked. Only early completion (TCCMODE) and QDMA still stop the run. The
  Liven apps refresh their display this way: TIM34 triggers channel 11, whose sets chain to channels 12-17, 20 and 21.

## McASP0 audio FIFO (2026-12-04)

No stock firmware touches it (`docs/19-unused-chip-features.md`); this is for firmware that wants slack between
the serialisers and its DMA. From SPRUH79C 23.0.21.3.4 and 23.1.44 to 23.1.48, nothing measured on a unit.

- **Registers:** AFIFOREV `0x01D01000` (`0x44311100`), WFIFOCTL `0x1010`, WFIFOSTS `0x1014`, RFIFOCTL `0x1018`,
  RFIFOSTS `0x101C`. The control registers reset to `0x1004`. Each FIFO holds 64 words.
- **Write FIFO enabled (WENA):** words written to the data port (`0x01D02000`) go into the FIFO, and the FIFO
  feeds the transmit serialiser a word each time the McASP asks. A word written to a full FIFO is discarded.
- **Read FIFO enabled (RENA):** each received word goes into the FIFO, and the data port reads from it.
- **Event pacing:** the write FIFO raises the transmit EDMA event when it has room for WNUMEVT words, and again
  only after that many have been written; the read FIFO raises the receive event when it holds RNUMEVT words,
  and again only after that many have been read. So an empty write FIFO asks at once and keeps asking until it
  is full.
- With a FIFO disabled the McASP's own request goes straight to the EDMA, as before. Disabling flushes.
- **Limit:** this board profile has one transmit and one receive serialiser, so WNUMDMA and RNUMDMA must be 1;
  enabling a FIFO with another value stops the run.
- `tests/test_board.py` plays and records 32 words at 8 words an event through both FIFOs and gets the same
  words at the same cycles as with one word an event and no FIFO.

## The card controller's EDMA events (2026-12-10)

Enaga's card driver by EDMA worked here and not on a unit: with build `d0f12bf` no transfer completed (commands stuck
with MMCST0 DRRDY and TRNDNE and no DATDNE). `4219aff` clears the channel's bit in ER before each transfer and works
(unit session 26: 1.4 million sectors read, 750,000 written). The model was wrong in these ways, now changed:

- **The FIFO raises its EDMA event at each level whether or not the command set DMATRIG**: SPRUH79C 25.2.6.1 and 25.2.7.1
  name no condition. Table 16-43 has ER latch an event "even when events are disabled", as the EDMA model already did. So a
  transfer by the CPU leaves the event in ER, and the next DMA read starts a burst early. A write by the CPU raises one
  only once the card has taken data (25.2.7.2's note: none at its start).
- **An EDMA read of an empty receive FIFO returns 0** and is counted in `sd_state()["empty_dma_reads"]`; a driver that clears
  ER keeps it at 0. The CPU's own read of an empty FIFO still stops the run.
- **A full receive FIFO holds the card's clock before a block's CRC too**, so the 64 bytes a burst-ahead transfer leaves
  behind keep DATDNE from coming.
- **A write command is held until its FIFO has data**: a CMD24 that is never fed gets no answer, as on the unit.

With them `d0f12bf` fails here as on the unit (CMD18's read by EDMA ends with an error, DRRDY, TRNDNE, no DATDNE; the driver falls
back to the CPU) and `4219aff` moves everything by EDMA at 46.5 MHz with no empty read. The card still answers at
once: its access and programming times are not modelled.

## Megamodule power-down at IDLE (2026-12-04)

No stock firmware writes PDCCMD (`docs/19-unused-chip-features.md`); this is for firmware that wants the
megamodule's clock gated while it sleeps. Modelled from the manuals, then measured on a SmplTrek (Enaga's unit
session 17, 2026-12-05); the measurements are marked.

- **PDCCMD** at `0x01810000` (SPRUFK5A 9.3): bit 16 is MEGPD, bits 15-0 read 1, the rest 0. Reset value
  `0x0000FFFF`.
- **With MEGPD set, an `IDLE` powers the megamodule down** until an interrupt or exception is taken (9.2.5).
  With it clear, `IDLE` is as before and nothing below applies.
- **TSCL and TSCH do not count while it is powered down.** SPRUFE8B 2.9.14.3 lists "when the CPU is fully
  powered down" as a case where counting is disabled. A plain `IDLE` does not stop the counter here, as before
  (Enaga's time base is TSCL across `IDLE`; that it keeps time on a unit is Enaga's observation, not checked
  here).
- **Measured:** TSCL stops during the sleep and carries on afterwards with no write to it (with the sleep on it
  advanced 25.7 million a second against 372.0 million with it off), and TIMER64P0 runs through the sleep.
- **Waking takes 667 cycles** (measured: the tick's handler ran 61 to 63 counts of the 24 MHz timer after the
  period's end out of a sleep and 18 out of a plain `IDLE`, 43 counts or 1.8 us more). The interrupt that ends
  a sleep is taken that much later; whether TSCL counts during those cycles is not known, and here it does not.
- Everything else runs on: timers, peripherals, DMA.
- **Measured, the timers' input:** TIMER64P0 counts 24.000052 MHz against the codec's audio clock over 60 s, and
  its period is PRD12 + 1 counts.
- `cpu.megamodule_sleep()` gives `asleep`, the number of `sleeps` and the `cycles` spent in them, which is the
  share of time a firmware would have the megamodule off.


## Timing guest functions; stock's audio render under load (2026-12-07)

**`call_timer.CallTimer`** times guest functions by their calls: a breakpoint at each entry opens a frame (B3 is the
return address, B15 the stack pointer) and one at the return address closes it when the stack pointer matches.
Inclusive cycles leave out the cycles spent at a deeper interrupt nesting than the entry's, so a hardware
interrupt taken in the middle is not charged; self cycles leave out the timed functions called inside. Frames are
grouped by call of a root function (one audio block for `audio_render_main`), and `split=` gives a function one row
per argument (a track, an object). Run it on the interpreter.

```python
timer = CallTimer(cpu, {0xc159ac24: "audio_render_main", 0xc15a9e6c: "audio_track_render"}, root=0xc159ac24,
                  split={0xc15a9e6c: lambda registers: f"track {registers['a4'] + 1}"})
timer.run(blocks=200, budget=2_000_000_000)
print(timer.text(cycle_budget=992_000))     # calls, inclusive min / mean / max and self cycles, per block
```

- `cpu.interrupt_depth()` is what it uses: the CPU interrupts under way now and the cycles spent at each depth
  since reset (taken, not yet left by `B IRP`; the same bookkeeping as the cache model's `interrupt`).
- An address that is entered again with the same B3 and stack pointer before its frame closes is a label inside a
  function (a loop head), not an entry; `text()` lists such addresses, and their cycles run to the enclosing
  function's return.
- The figures are the emulator's own cycles: issue, pipeline and branch delays, multicycle NOPs, SPLOOP. No cache
  miss or bus wait is charged; `cache_report.estimate` gives what misses would add.
- `tests/test_board.py`'s `test_call_timer_times_a_function_without_the_interrupts_taken_inside_it` checks that a
  timer interrupt in the middle of a call leaves its count unchanged.

**SmplTrek 3.2.174 under load** (simulated; Enaga's benchmark B7). `stock_capacity.py build` has the firmware build a
ten-track project through its own panel: DRUM x 4 (kits and patterns), INST x 3 (A.Guitar), LOOP x 2 (30 s and 20 s
WAVs, no time stretch), SHOT (a 20 s WAV). `stock_capacity.py heavy` reloads it and turns everything on through MIDI
IN (INSERT FX MetalAmp on track 1, SEND FX Hall, MASTER FX CassetteTape, a non-flat EQ and a send on every track),
sets METRONOME by a store to `g_settings+0x58` (no CC), presses PLAY and sends six note-ons on each voice track's
channel every 100 ms. Over 400 blocks, with no underrun:

| | min | mean | max |
|---|---|---|---|
| `audio_render_main`, cycles a block | 604,073 | **626,857** | **764,431** |
| of the 992,000-cycle block (2.67 ms at 372 MHz) | 60.9% | 63.2% | 77.1% |
| interrupts taken inside a call, left out | 708 | 3,540 | 14,208 |

- The render runs once a block, in one go, in the audio Swi (inside CPU interrupt 5's context); no idle cycles and
  no waits were seen inside it.
- Its parts, a block on average: three INST tracks with six voices each, 61,000 each; the four DRUM tracks
  40,000 together (their patterns and notes); SHOT 4,500; each LOOP track 9,800 (its stream read included); EQ and
  the per-track glue 4,100 a voice or SHOT track, 7,600 a LOOP track, 3,500 a GLOBAL track; summing the tracks
  (`audio_mix_tracks`'s own) 33,400; USB AUDIO and EXT SRC mixers 5,700 and 10,900; MetalAmp 110,800 on track 1's
  signal (93,000 to 150,000); Hall 50,800; CassetteTape 82,100; meters 2,300; the metronome 326 (3,783 in a block
  with a click); the USB send 23 (no host attached); `audio_render_main`'s own code 17,800.
- A preview from SAMPLE POOL (the file player through the resampler) costs 13,600 a block, 6,900 of it the
  resampler (a 48 kHz file). It was timed with the sequencer stopped: the pool page's preview stopped playback here.
- `stock_capacity.py heavy --cache` runs the cache model too. At the unit's costs (`UNIT_COSTS` after session 26)
  the misses and bank conflicts in interrupt 5 would add about 146,200 cycles a block, so about 773,100 (77.9%) on
  average. 5,590 stores a block miss L1D and hit L2, and 8,120 packets have a bank conflict. Stock's code is much larger
  than CAPACITY's: 1,832 L1P misses a block, 430 of them out of sequence (7,300 cycles), 88 of those missing L2 too
  (26,200), and it displaces data from L2 (271 data L2 load misses a block, 178 before the model had L1P). 104 code
  fetches in sequence miss L2 and are charged nothing. (Session 25's costs: 77.7%; session 24's: 75.0%; before L1P:
  72.1%; session 17's: 69%.)
- `stock_capacity.py effects` selects each of the 36 rack effects alone on the FUNK drum project (60 blocks each).
  The cost of `process`, cycles a block (min / mean / max):

| Insert | | Send | | Master | |
|---|---|---|---|---|---|
| Chorus | 44,915 | StereoDigitalDelay | 9,798 | AnalogRecord | 50,045 |
| Flanger | 20,940 | PingPongDelay | 23,219 | CassetteTape | 82,152 (81,987 / 82,348) |
| Phaser | 49,941 | ReverseDelay | 24,604 | MultiBandCompressor | 58,230 |
| InsertDelay | 12,471 | TapeEcho | 31,928 | EQandLimiter | 46,276 |
| AnalogDelay | 58,078 | Room | 50,776 | Maximizer | 62,241 |
| Vibrate | 23,384 | Plate | 49,112 | | |
| AutoWah | 44,180 | Hall | 50,776 | | |
| Tremolo | 14,177 | Arena | 50,776 | | |
| RingModulator | 23,147 | Tunnel | 49,112 | | |
| SamplerateCrusher | 15,058 | Infinity | 49,112 | | |
| AutoPan | 23,241 | SideChainCompressor | 13,848 | | |
| Isolator | 14,277 | | | | |
| TiltFilter | 15,891 | | | | |
| Compressor | 28,678 | | | | |
| RackComp | 7,935 | | | | |
| CleanAmp | 144,905 | | | | |
| CrunchAmp | 146,621 | | | | |
| RockAmp | 147,650 (145,513 / 148,374) | | | | |
| MetalAmp | 159,216 (146,743 / 162,491) | | | | |
| BassAmp | 146,877 (146,342 / 150,062) | | | | |

  Only the amps and CassetteTape vary by more than 0.2% from block to block; they depend on the signal (MetalAmp
  took 93,000 to 150,000 on the heavy project's track 1). Room, Hall and Arena share one `process`, as do Plate,
  Tunnel and Infinity, CleanAmp and RockAmp, and CrunchAmp and BassAmp.

**Limits seen while loading it** (simulated): an INST track plays at most 8 voices (a ninth note adds no work); an
INST voice costs about 9,900 cycles a block (all voice tracks' renders with notes on one INST track only: 46,700 for one note a burst, 116,000 for 8 or more);
a SHOT track's cost does not change from 1 to 16 notes (one voice). A DRUM track's cost follows its hits, which
are short, so no per-voice figure or limit was settled for it. The word at B14+1172, which the voice allocator `0xC164F040`
compares the tracks' summed voice counts with, is 30 at start-up and 28 from about 2 s on. Past that total, here,
the run goes wrong: 8 note-ons a burst on eight channels stopped with a load from `0xBF4AF018` at `0xC168D36C`, and
24 INST voices with the patterns' drums made three tracks stop rendering. Not traced; it may be the firmware's or
the emulator's.

## Backlog

- **Panel MCU stream cost and detail.** The stream above costs about 40% of speed. What is left
  to try is general host-code overhead, which would help every run: host code is entered about
  every 19 guest cycles, and each entry pays for a table lookup, a code-unchanged check and an
  ordinary tick. The channel order is measured (above); jitter and idle levels are not modelled.
- **Low reads and stores by DMA** were not measured; only the CPU's were (M1 to M3).

- **GP3[8]** has an explicit level in a stock session (`Stock(gp3_8_high=...)`, low by default as
  before). Every product uses the built-in microphone only while the pin reads high. With it low
  SmplTrek 3.2.174 draws a speaker in the title bar and with it high headphones (x 93), so the pin
  reads as headphone detection; the unit was not measured, and the panel has no control for it yet.
- **Held pads in the other products.** With the pad stream on and a level held, CyDrums 1.1.84 (on
  the product's card contents) runs its pad-pressure path once per report: in one second of hold
  the pad handler (`0xC24CD4A0`) was entered 261 times, and for channels 0, 8 and 14 so were the
  hand-over to the pads' internal MIDI stream (`0xC2578014`), `on_midi_channel_pressure`
  (`0xC24E29F8`) and its per-track function (`0xC24E2970`); for channels 1 and 5 only the handler
  ran, as it should for a pad with no track. With nothing held none of them ran. The messages stay
  inside the firmware, so nothing is expected on MIDI out (UART0), and nothing was sent there.
  Not tried: the same in 2.0.97, and Lofi-12 XT's pressure baseline.

### What the model assumes without stopping

As of 2026-11-19. Where something is not implemented the core stops with a message. These are the places where it
carries on with a value or a timing that was not measured, or that the unit is known to do
differently. Each needs the unit to settle.

| Assumption | What is known | Who is affected |
|---|---|---|
| Held load data of side B is 0 until the first side B load | side A's was 0 at the image's first two reads (M2 L9) | a low read into a side B register before any side B load; no firmware seen does it |
| Held load data starts at 0 when an image starts | the boot loader's last loads would really be there | the first low read of an image, if before its own loads |
| A watchdog reset switches the unit off; the watchdog counts only once active and with `ENAMODE12` set; `TGCR` and `TCR` are write-protected while it is active | SPRUH79C 29.1.6 is silent on the last three; the power hold is GP4[11], an input after a chip reset ([Hardware watchdog](#hardware-watchdog-2026-11-30)) | firmware that arms TIMER64P1's watchdog (Enaga) |
| An EXCEP edge is latched in `EFR.EXF` while `XEN` or `NMIE` is clear, and taken when they are set | SPRUFE8B 6.3.2 lists the flag and the enables as separate conditions; not stated outright ([External exceptions](#external-exceptions-2026-11-30)) | firmware that routes an event to EXCEP (Enaga) |
| At or above the trigger level a UART's receiver time-out raises its event again, and IIR reads data-ready | SPRUH79C Table 30-11: "the interrupt is asserted again"; how that reaches the interrupt controller is not stated ([UART receiver time-out](#uart-receiver-time-out-and-stopping-at-an-event-2026-12-04)) | a firmware that leaves the FIFO at its trigger level for four character times; none seen |
| TSCL does not count during the 667 cycles a megamodule takes to wake | the wake-up time is measured (unit session 17); what TSCL does in it is not ([Megamodule power-down](#megamodule-power-down-at-idle-2026-12-04)) | a firmware that sets MEGPD and times with TSCL across a sleep, by under 2 us a sleep |
| A UART raises EDMA events only with FCR's DMAMODE1 set, and a receive event only when the FIFO's level rises to the trigger level (not again while it stays at or above it) | SPRUH79C 30.2.9 says "every time the trigger level is reached" and 30.3.5 says always to write DMAMODE1 = 1; what the chip does with it clear is not stated. Stock writes it 0 and uses interrupts | a firmware that takes UART data by EDMA with DMAMODE1 clear, or whose transfer leaves bytes in the FIFO |
| An EDMA read of the card controller's empty receive FIFO returns 0, and a full FIFO holds back a block's CRC and DATDNE | the unit carried on and showed DRRDY and TRNDNE with no DATDNE (one reading, unit session 26); the value read is not known ([The card controller's EDMA events](#the-card-controllers-edma-events-2026-12-10)) | a driver that starts a DMA read with an old event in ER; stock's doesn't |
| An EDMA transfer request for a transfer controller whose PSC module is not enabled waits until it is, and is recorded as a PSC violation | SPRUH79C 16.2.11 gives the queue-to-controller mapping; what happens with the controller's clock off is not stated ([EDMA3_0's queues](#edma3_0s-queues-and-transfer-controllers-tim34-2026-12-04)) | a firmware that moves a channel to Q1 without enabling TC1, or uses EDMA with TC0 off; none seen |
| A period written to a running timer applies at once | the unit kept its period through 4,096 writes (M3 N4); when it takes one up is not known | none of the stock images in the stock checks; the diagnostic image's N4 |
| The delay from an interrupt's request to its handler follows the core's own rule | on the unit it varies with the loop position by up to five cycles in another pattern (M3 N3: a repeat of six where the core gives five); period and loop length agree | code that depends on the exact cycle of an interrupt |
| `EVTFLAG0`-`3` hold only events the models raise | the unit showed `0000011B`, `21000010`, `00000000`, `94000001` under the diagnostic image, here `0`, `00000010`, `0`, `0`; which are left by the boot loader is not known | code that polls event flags |
| Combined events 0 to 3 are never raised, and `EVTMASK` resets to all ones | the unit's `EVTFLAG0` had bits 0, 1 and 3 set with flags in groups 0, 1 and 3; TI's library masks every event before using the combiner | firmware that routes a combined event; no stock image in the checks does |
| NOR status register protection bits read 0 | the unit's device 0 reads `0C` (M1) | code that checks block protection |
| A pad's level is whatever the caller sets, in one step | on the unit an untouched pad reads 0 or 1; a soft hit peaked on its second sample (`02D3`) and was back at 0 after 15; a firm press was still rising after 24 (`0C55`) (M3 P3, 262 samples a second). Replayed into stock 3.2.174 here, the firm trace plays the drum and the soft one plays nothing; whether that soft tap sounds on the unit is not known | velocity taken from the shape of a hit |

Unexplained on the unit, and not modelled: one read-back of 4 in M1 (I6); the change of N4's
pattern after its first 32 interrupts (M3).
| An EDMA read of the card controller's empty receive FIFO returns 0, and a full FIFO holds back a block's CRC and DATDNE | the unit carried on and showed DRRDY and TRNDNE with no DATDNE (one reading, unit session 26); the value read is not known ([The card controller's EDMA events](#the-card-controllers-edma-events-2026-12-10)) | a driver that starts a DMA read with an old event in ER; stock's doesn't |

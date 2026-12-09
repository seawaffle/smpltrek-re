# Donor Liven apps on a Liven Bass&Beats panel (key map)

Which Bass&Beats key or button does what when a donor Liven app runs on a Bass&Beats unit (same board). Donors:
XFM 3.0.46, 8bit warps 2.0.67, Lofi-12 2.1.65, Mega Synthesis 1.1.37, Ambient Ø 1.5.45. Reference: Bass&Beats 1.1.27.
Static reading plus the six English manuals (2026-12-07, Liven palette-swap plan task T8). Device check not run.
Helper scripts mentioned below (`bits.py`) were scratch work and are not in the repository.

**How this was derived (confidence high for the hardware layer, medium-high for the function table).**

- **Scan layer: identical in all six (read).** Each image has `KeyboardScan` and `ControlSwitchScan`, both derived
  from `Foundation::DynamicScan` (RTTI recovered with `analysis/rtti_recover.py`; `DynamicLightingScan` only in XFM,
  8bit and Lofi). The relevant slots, Bass&Beats addresses (all images have the same code):

  | | Row select (vtable slot 2) | Column read (slot 1) | Static object, constructor |
  |---|---|---|---|
  | KeyboardScan | `0xC1424100`: clear GP0 mask 3, then set `1 << row` (GP0[0], GP0[1]) | `0xC1424140`: `gpio_read_bank16(4)` -> `this+16` | `0xC136C7F4`, ctor `0xC1418520`: GP0[0]/GP0[1] pin numbers at `B14+8/+12`, rows = 2 (`+4`), columns = 16 (`+8`) |
  | ControlSwitchScan | `0xC14241C0`: clear GP0 mask 12, then set `4 << row` (GP0[2], GP0[3]) | `0xC1424200`: `gpio_read_bank16(5)` -> `this+16` | `0xC136C7B8`, ctor `0xC1418420`: GP0[2]/GP0[3] at `B14+0/+4`, 2 rows, 16 columns |

  Slot 0 (`0xC141EFC0` / `0xC141F240`) enables PSC1 module 3, writes PINMUX1/10/9 (or 1/12/11) and the SYSCFG1
  PUPD bits 17-18 (keyboard) / 19-20 (switches), then sets the row pins as outputs. The same immediates (bank 4 /
  bank 5, masks 3 / 12, `1 <<` / `4 <<`) are in every donor: XFM `0xC1074640`-`0xC1074700`, 8bit
  `0xC0563520`-`0xC0563660`, Lofi `0xC1F68D80`-`0xC1F68E80`, Mega `0xC203ED00`-`0xC203EE40`, Ambient
  `0xC16BD460`-`0xC16BD520`. So both matrices are **2 x 16**, rows driven on GP0[0..3], columns read as all of
  GPIO bank 4 (keys) and bank 5 (switches). GPIO bank 6 is muxed too (LEDs, not traced here).
- **Scan index to bit: linear, no table (read).** `ControlSwitch::process` (Bass&Beats `0xC13FCEEC`; the
  ControlSwitch object is `0xC136C3B8`, state word at `+44` = `0xC136C3E4`) computes
  `state = (state & ~(0xFFFF << 16*row)) | (columns << 16*row)`, so **switch bit = 16 x row + GPIO bank-5 pin**.
  The MusicalKeyboard process (`0xC14049F0`, object `0xC136C2A0`) does the same for keys (**key bit = 16 x row +
  bank-4 pin**). Both functions (and the keyboard helper `0xC14048B8`) are instruction-for-instruction identical in
  all six images (normalised diff, 0 differences): XFM `0xC104904C`/`0xC10509B0`, 8bit `0xC053C6AC`/`0xC0544870`,
  Lofi `0xC1F46D4C`/`0xC1F4C510`, Mega `0xC2018D0C`/`0xC20205F0`, Ambient `0xC169A7EC`/`0xC16A1A50`.
  A switch event is passed on as a `SwitchObject` `{mask = 1 << bit, state}` (1 = pressed), see
  `FactoryResetHandler::stateChanged` below; pages switch on the mask.
- **Keyboard: 27 keys, same table everywhere (read).** The key-bit -> semitone table (Bass&Beats `0xC14AC368`, read
  by `0xC141860C`; TestMode's key handler `0xC13F43E4` loops bits 0-26 and adds 53 = F3) is
  `0,2,4,6,7,9,11,12,14,16,18,19,21,23,24,26, 1,3,5,8,10,13,15,17,20,22,25`: bits 0-15 are the 16 white keys
  F..A (two octaves and a third, lowest key F), bits 16-26 the 11 black keys. The table is byte-identical in all six
  (XFM `0xC10CBFE8`, 8bit `0xC056AFD0`, Lofi `0xC1FA0828`, Mega `0xC204D9C8`, Ambient `0xC173AFC8`). **The keyboard
  needs no translation.**
- **Switch bits to panel positions.** The 32 switch bits are 16 step buttons and 16 function buttons:
  - Bits 0-15 = step buttons 1-16. TestMode's switch handler (`0xC13F41F8`, via thunk `0xC13F43C4`) only looks at
    bits 0-15 and passes the bit number to `0xC1404454` with 9 or 0, which reads like "step LED n on/off" (bit
    range read, LED meaning inferred).
  - Bits 16-31 = function buttons at positions 1-16, left to right: **bit = 15 + position** (inferred from the
    linear scan, then checked against code at four positions in every product, below).
- **Checks of "bit = 15 + position" in each product's own code against its own manual (read):**

  | Check | Bass&Beats | XFM | 8bit | Lofi-12 | Mega | Ambient |
  |---|---|---|---|---|---|---|
  | Factory reset key at power-on, app boot code tests `state == 1<<20` (position 5) | `0xC13C3390` -> `0xC1406FA8` (FactoryResetHandler); manual: DRUM + POWER, DRUM is position 5 | `0xC1021D18`; manual TRACK 3 (pos 5) | `0xC050BE42`; manual LOOPER (pos 5) | `0xC1F12D98`; manual "3" = TRACK 3 (pos 5) | `0xC1FE70A0`; manual "4" = PSG 1 (pos 5) | `0xC1668184`; manual "3" = layer 3 (pos 5) |
  | Factory-reset confirm/cancel: `FactoryResetHandler::stateChanged` compares the mask with two bits; manual says OK confirms, CLR cancels | 26, 25 (`0xC1406DF4`) -> OK pos 11, CLR pos 10 | 26, 25 (`0xC1056A70`) -> pos 11, 10 | **24, 23** (`0xC05497D0`) -> OK pos 9, CLR/CANCEL pos 8 | 26, 25 (`0xC1F4DD74`) | **25, 24** (`0xC2024670`) -> OK pos 10, CLR pos 9 | 26, 25 (`0xC16A6790`) |
  | Most-tested held modifier (single-bit tests of the state word, `extu x,31-n,31`) | bit 16 x29 (shift), bit 17 x11 (func) | 17 x18 (func), 16 x12 (shift) | 17 x21, 16 x7 | 17 x16, 16 x4 | **16 x30 (func; Mega has no shift)** | 17 x14, 16 x8 |

  The 8bit and Mega rows are the decisive ones: their OK/CLR bits are 2 and 1 lower than Bass&Beats', exactly as
  their manuals put OK/CLR 2 and 1 places further left. (Counts from a scan of every direct load of the state
  word; Bass&Beats state `0xC136C3E4`, XFM `0xC0FCAD7C`, 8bit `0xC04E2E6C`, Lofi `0xC1ED30A4`, Mega `0xC1F96AFC`,
  Ambient `0xC163C280`; `bits.py` in the scratch folder.)
- **Labels** come from each manual's "Names of parts" (Bass&Beats r1 p.6; 8bit warps r2 p.5; XFM r2 p.5; Lofi-12
  v2.1 p.10; Mega r3 p.8; Ambient Ø r3 p.8-9). PLAY and REC were placed by position only: no handler that starts
  the sequencer was read in any image. That is the main gap (see "Not settled").

## The 16 function buttons (row above the step LEDs)

Press the Bass&Beats button in the left column to get the donor function in that row. Lower-case text after a
slash is the printed shifted function (with shift, or func on Mega).

| Pos | Bit | Bass&Beats (physical) | XFM | 8bit warps | Lofi-12 | Mega Synthesis | Ambient Ø |
|---|---|---|---|---|---|---|---|
| 1 | 16 | shift | shift | shift | shift | **func** (no shift button) | shift |
| 2 | 17 | func | func | func | func | FM 1 / mute | func |
| 3 | 18 | PTN / save | TRACK 1 / mute | OCT < / sweep | TRACK 1 / mute | FM 2 / mute | layer 1 |
| 4 | 19 | BASS / glide | TRACK 2 / mute | OCT > | TRACK 2 / mute | FM 3 / mute | layer 2 |
| 5 | 20 | DRUM / kit | TRACK 3 / mute | LOOPER | TRACK 3 / mute | PSG 1 / mute | layer 3 |
| 6 | 21 | PRM LOCK / prm rec | TRACK 4 / mute | MEM / save | TRACK 4 / mute | PSG 2 / mute | layer 4 |
| 7 | 22 | FX / fx type | PRM LOCK / prm rec | PTN / save | PRM LOCK / prm rec | PCM / mute | PRM LOCK / prm rec |
| 8 | 23 | OCTAVE < / pad | OCTAVE-BANK < / sweep | **CLR/CANCEL** | OCTAVE-BANK < / sweep | PRM LOCK / prm rec | OCTAVE DOWN / voice mode |
| 9 | 24 | OCTAVE-STEP > / sweep select | CURSOR > | **OK** | > | **CLR** | OCTAVE UP / voice adj |
| 10 | 25 | CLR | CLR | PRM LOCK / prm rec | CLR | **OK** | CLR |
| 11 | 26 | OK | OK | **▶ PLAY** | OK | **▶ PLAY** | OK / hold |
| 12 | 27 | ▶ PLAY | ▶ PLAY | **● REC** | ▶ PLAY | **● REC** / sampling | ▶ PLAY |
| 13 | 28 | ● REC | ● REC | 1/5 | ● REC / sampling | PTN / save | ● REC / overwrite |
| 14 | 29 | RANDOM / stutter | PTN / save | 2/6 / overwrite | PTN / save | PAGE | PTN / ptn save |
| 15 | 30 | 1/3 / tie | 1/3 / tie | 3/7 / tie | 1/3 / tie | 1/3 (5/7) | 1/3 / tie |
| 16 | 31 | 2/4 / mute | 2/4 / latch | 4/8 / auto step | 2/4 / latch | 2/4 (6/8) | 2/4 / latch |

XFM, Lofi-12 and Ambient Ø keep shift, func, CLR, OK, ▶ and ● where Bass&Beats has them; only positions 3-9 and
13-16 change meaning. 8bit warps and Mega Synthesis are the awkward ones.

Most useful translations (press on the Bass&Beats):

| Donor action | XFM / Lofi-12 / Ambient Ø | 8bit warps | Mega Synthesis |
|---|---|---|---|
| shift | shift | shift | (none; Mega's modifier is func) |
| func | func | func | **shift** |
| Play / stop | ▶ | **OK** | **OK** |
| Record | ● | **▶** | **▶** |
| OK / confirm | OK | **OCTAVE-STEP >** | **CLR** |
| CLR / cancel | CLR | **OCTAVE <** | **OCTAVE-STEP >** |
| PTN (save with shift) | RANDOM | FX | ● |
| PRM LOCK | FX (XFM, Lofi, Ambient) | CLR | OCTAVE < |
| Track / layer 1-4 | PTN, BASS, DRUM, PRM LOCK | (n/a) | FM1-3, PSG1-2, PCM = func, PTN, BASS, DRUM, PRM LOCK, FX |

## Keys and step buttons: same place, same role

| Control | Bits | Bass&Beats | Donors |
|---|---|---|---|
| 16 white keyboard keys | key bits 0-15 | keyboard F3 upward; shift + key = MEMORY/EDIT/KIT, COPY, PASTE, UNDO, REDO, BASS/PTN/DRUM, METRO, CLOCK, MIDI CH, MIDI, DATA, SYSTEM, GAIN, speaker mute | same notes (same table); shift + key = each donor's own printed labels (e.g. Ambient: WAVE, NOISE, NOISE REC, PTN, COPY, PASTE, BPM, METRO, METRO SETTING, CLOCK, MIDI CH, MIDI, SYSTEM, LINE IN, GAIN, SPK MUTE) |
| 11 black keys | key bits 16-26 | sharps; pad keys in drum mode | sharps |
| 16 step buttons | switch bits 0-15 | KICK 1 ... EX 6 / steps | steps and each donor's parameter pages (printed under the step buttons) |
| VALUE knob | encoder on GPIO bank 2 (`IOObserver`, doc 15 C.3) | VALUE | VALUE |

## Power-on keys

The app reads the switch word about 1 s after start (Bass&Beats `0xC13C3380`, after a 1000 ms wait) and compares
it with single bits:

| Bit (pos) | Bass&Beats key | Bass&Beats app | XFM | 8bit | Lofi-12 | Mega | Ambient Ø |
|---|---|---|---|---|---|---|---|
| 20 (5) | DRUM | factory reset (manual) | factory reset `0xC1021E24` -> `0xC1056B18` | factory reset (manual; branch `0xC050BF44`) | factory reset | factory reset (`0xC2024718`) | factory reset (`0xC16A6838`) |
| 17 (2) | func | TestMode (`0xC13F45E4`, next to TestMode's vtable code; inferred) | TestMode (`0xC1041184`) | `0xC052F3A4` (no TestMode class in 8bit 2.0.67; not identified) | TestMode (`0xC1F3F164`) | TestMode (`0xC2011064`) | **not 17**: bit 17 -> TestMode `0xC1693564` is tested later in the chain |
| 21 (6) | PRM LOCK | `0xC13DC1A4`: backup mode, EXPT / IMPT (manual p.44-45; the emulator shows `EXPT`) | `0xC10377A4`, not identified | - | `0xC1F12E60`, not identified | `0xC1FEE1B4`, not identified | branch `0xC1668300`, not identified |
| 22, 23 (7, 8) | FX, OCTAVE < | - | - | - | - | - | `0xC1670D94`, not identified |
| 26 (11) | OK | - | - | `0xC050BF0C`, not identified (8bit's ▶) | - | - | - |

Bit 21 in the other products is probably their backup mode too (not read). None of the unidentified ones is in the
Bass&Beats manual; hold only DRUM (factory reset, needs OK to confirm, which is the
donor's OK: see the table above) or nothing.

Manual chords handled outside these app checks (inferred: boot loader): firmware update = position 1 + POWER in
every product (shift, or func on Mega), so **Bass&Beats shift + POWER** whichever app is installed; version display
= position 4 + POWER in Bass&Beats (BASS, manual p.47), XFM, Lofi, Mega, Ambient (8bit: PTN, position 7). Which boot loader is on the unit after a
cross-flash was not checked.

## Knobs (LIV-11: path found, order open)

All six panels have the same knob layout (4 main knobs, a row of 8-9 knobs, PTN/BPM, VOL, VALUE encoder) and the
same `VRReaderDelegate` / `VRMedianFilter` / `VRFluctuationFilter` classes. The analogue
values come from one multiplexed serial ADC on SPI1 (doc 15 C.3). Not looked at: the knob index order (which
multiplexer channel is which knob), and whether VOL is analogue-only. If the knob index is position-based
like the switches, a donor's knob n is the Bass&Beats knob at the same place (inference).

## Not settled

- PLAY and REC (and every row of the function table except positions 1, 2, 5 and the OK/CLR pair) rest on
  "bit = 15 + position" plus the manuals, not on a handler. A handler check per donor would close it: the page
  handlers decode the mask with compiled binary-search switches (Bass&Beats `0xC13BDE44`: shift test bit 16, then
  cases 1<<23, 1<<27, 1<<19, ...), which were not decoded.
- Bits 0-15 = step buttons rests on TestMode's handler and the count (16 + 16 = 32); the LED meaning of
  `0xC1404454` is inferred.
- The unidentified power-on targets above.
- The order of keys within a row assumes the PCB is the same in all products (the user's premise). The bit
  semantics in this map do not depend on it: a donor's bit n is whatever the Bass&Beats panel has at bit n.

## Device check (not run)

Under each donor, without holding anything at power-on:
- Press the Bass&Beats key listed for Play / stop (▶ for XFM/Lofi/Ambient, OK for 8bit and Mega): the pattern should
  start; press again to stop.
- Hold the listed shift key and press a white key: the donor's shift + key function should appear on the display.
- Press a step button: its step LED should respond as on the donor.
If Play does not start, the position rule is wrong for that row.

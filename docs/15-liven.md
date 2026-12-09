# Liven line: static profile (8bit warps, XFM, Bass&Beats, Lofi-12, Mega Synthesis, Ambient Ø)

Static analysis of the ten Liven SysEx updates in `firmware/other/` (2026-11-23). Nothing here was run on a device.
Status words as in `docs/01-platform-map.md`: **simulated** = the routine was executed in `c6sim` and the
values read from the run; **read** = instructions read by hand at the address given; **matched** = `func_match`
paired the code (normalised body, constants hidden), values not compared; **inference** = reasoning beyond what
the code shows, marked as such. "Not found by this method" means a search that can miss things came back empty.

Session scripts named below without a path are in `analysis/other_products/liven/` (single-purpose and unmaintained;
its README lists their inputs); each fact also names the repository tool or the address to re-check it. Repo tools are run from the repo root with `python3 -B`. Addresses built from
MVK/MVKH pairs were computed as `((mvkh>>16)<<16)|(mvk&0xffff)` in code.

Reference releases (latest of each product, read in depth): 8bit warps 3.0.76, XFM 3.0.46, Bass&Beats 1.1.27,
Lofi-12 2.1.65, Mega Synthesis 1.1.37, Ambient Ø 1.5.45. Earlier releases (8bit 1.1.62, 2.0.67; XFM 2.0.43;
Lofi-12 2.0.55 = `LIVEN_LOFI_SYSTEM.syx`) appear as differences (section F). Internal code names, from the
application delegate class: 8bit warps `LizardDelegate` (+ `LizardTest`), XFM `BayfmDelegate`, Bass&Beats
`BumblebeeDelegate`, Lofi-12 / Mega / Ambient `MainDelegate` (+ `TestMode`).

## Summary

- One board design under all six products. Every image addresses the same peripheral set (UART0, I2C0, SPI1,
  McASP0, GPIO, PSC0/1, SYSCFG0/1, EDMA3 CC0, Timer0, INTC, cache; INT-16), and three independent simulations give
  the same values in all ten images: the pin multiplexing, the interrupt map, and the codec start-up (except one
  sample-rate register). The McASP set-up differs only in one clock divider.
- Two platform generations sit side by side: **48 kHz** (8bit warps, XFM, Lofi-12, Mega) and **32 kHz** (Bass&Beats,
  Ambient). The codec divider (register 2: fs(ref)/2 against /3), the McASP high-clock divider (÷8 against ÷12) and
  the DSP's float constants (48000.0f against 32000.0f) all agree (C.1).
- Unlike the SmplTrek family, the DSP is the I2S clock master (ACLKX/AFSX outputs, codec register 8 never written),
  audio uses McASP serialisers 0 (out) and 1 (in), the codec PLL is not used, and there is no USB, SD card, panel
  MCU, OLED or second UART. MIDI is DIN only on UART0 at 31250 baud.
- The app's SysEx handling is a backup/transfer protocol in the same framing as the firmware update:
  `F0 00 48 04 00 00 <product> 60 <cmd> <7-bit packed payload> F7`, commands 1 begin (kind, length), 2 data (≤210
  bytes), 3 end (CRC-32). The app ignores category 0x7F (the update), so updates are received by the bootloader
  only, which ships in no Liven file (E).
- Memory is the same class in all six: no image claims DDR above 64 MiB (A.2), and flash is one SPI NOR device
  addressed with 24 bits, so 16 MiB at most; Bass&Beats and Ambient use it to the end, XFM, Lofi-12 and Mega need more
  than 8 MiB, and only 8bit warps (top `0x771000`) would fit a smaller part (C.6.1).
- Toolchain: TI CGT RTS in its pre-8.3.11 form (8.3.2-8.3.10 identical), SYS/BIOS kernel code byte-identical to
  6.76.03.01 rebuilt with that compiler (A.3). The SmplTrek family uses 8.3.11-8.3.13.

## A. Image

### A.1 Container and sections

`container.py` (unwraps with `tools/sonicware_integrity.py`, prints descriptors and partition tables) and
`analysis/mmtd2elf.py` (section table; logs in `*.elf.log`):

| Release | .syx bytes / messages | cmtd bytes | Images in the container | Entry | Code (`.text`) | Sections |
|---|---|---|---|---|---|---|
| 8bit 1.1.62 | 681499 / 2728 | 572437 | mmtd 1.1.62 | `0xC055E160` | `0xC04E3800`-`0xC0566640` (524 KiB) | 7 |
| 8bit 2.0.67 | 685022 / 2742 | 575397 | mmtd 2.0.67 | `0xC055ED20` | `0xC04E3800`-`0xC05671A0` | 7 |
| 8bit 3.0.76 | 1290867 / 5166 | 1084301 | **pmtd 2.0.7** (PMEM 27388 B, PPTN 435724 B) + mmtd 3.0.76 | `0xC056A0E0` | `0xC04E4800`-`0xC0572C60` (569 KiB) | 7 |
| XFM 2.0.43 | 1184504 / 4740 | 994961 | mmtd 2.0.43 | `0xC106DAE0` | `0xC0FDB800`-`0xC1077320` | 7 |
| XFM 3.0.46 | 1186376 / 4748 | 996529 | mmtd 3.0.46 | `0xC106E740` | `0xC0FDBC00`-`0xC1077DE0` (625 KiB) | 7 |
| Bass&Beats 1.1.27 | 1497830 / 5994 | 1258149 | mmtd 1.1.27 | `0xC141E180` | `0xC137CC00`-`0xC1427E00` (684 KiB) | 7 |
| Lofi-12 2.0.55 | 989463 / 3960 | 831125 | mmtd 2.0.55 | `0xC215F620` | `0xC20D3C00`-`0xC2168F60` | **6** |
| Lofi-12 2.1.65 | 1010637 / 4045 | 848909 | mmtd 2.1.65 | `0xC1F634C0` | `0xC1ED3800`-`0xC1F6CF60` (614 KiB) | **6** |
| Mega 1.1.37 | 838344 / 3356 | 704181 | mmtd 1.1.37 | `0xC2038E20` | `0xC1FA5000`-`0xC20435C0` (634 KiB) | 7 |
| Ambient 1.5.45 | 2073165 / 8295 | 1741433 | **pmtd 2.0.5** (PPT2 620828 B) + mmtd 1.5.45 | `0xC16B8100` | `0xC162CC00`-`0xC16C1140` (594 KiB) | 7 |

- The cmtd family word (header word 4, `+0x10`) equals the SysEx device byte in all ten (2, 3, 4, 7, 11, 13; INT-13).
- Section structure is the SmplTrek one (three small high sections, `.text`, a small section below `.text`,
  constants, data), except Lofi-12, which has no section below `.text` (6 sections). Constants are large in the
  products with built-in sound tables (XFM `0x558D1`, Bass&Beats `0x85D81`, Ambient `0x7B679` bytes) and small in
  8bit warps (`0x5C29`) and Mega (`0xBBE1`); Lofi-12's first section is 194 KiB of initialised data (`0x2F8A0`).
- Partition kinds only (contents not examined): 8bit warps 3.0.76 is the first 8bit release to carry a PRESET
  (`pmtd`) image; Ambient's has one partition `PPT2`. The other files carry the system image only. Every app reads
  a `pmtd` image from its own flash (string `pmtd` referenced by code in all ten; 8bit 3.0.76 reads its header at
  flash offset `0x240000`, `0xC051F114`, section C.6).
- B14 / boot stack (entry code, `b14.py`, `b14.txt`): 8bit 3.0.76 B14 `0xC057E530`, XFM 3.0.46
  `0xC10D1200`, Bass&Beats `0xC14AFE30`, Lofi-12 2.1.65 `0xC1FA4E00`, Mega `0xC2053200`, Ambient `0xC173E528`.
  Bass&Beats and Ambient start with the stack in L1D RAM (`0x11F03F9C`, `0x11F03E8C`); the others in DDR.

### A.2 Run-time memory (copy table)

`analysis/memory_map.py` (`*.memmap.txt`): `__TI_auto_init` uses `rle24` and `copy` handlers in all
ten (Bass&Beats, Lofi-12 2.1.65 and Mega list a third, unrecognised handler). Zero-filled DDR reaches
`0xC3FFFFF8` in 8bit warps (all three releases: `0xC1000000`-`0xC3FFFFF8`, 48 MiB) and `0xC4000000` in Bass&Beats
(`0xC1E00000`-`0xC4000000`), so those images assume at least 64 MiB of DDR; XFM and Lofi-12 claim nothing above
their image (about 17 and 32 MiB used), Ambient up to `0xC3000000`. L1D initialised data: 5.5 KiB (8bit) to 9.6 KiB.

Highest DDR address each image or its copy table claims (re-run 2026-11-30): 8bit `0xC3FFFFF8`, Bass&Beats
`0xC4000000`, Ambient `0xC3000000`, Mega `0xC20542C8`, Lofi-12 `0xC21D06E8` (2.0.55) and `0xC1FD4B18` (2.1.65), XFM
`0xC10D2080`. So every product but XFM claims more than 32 MiB in at least one release, and none claims anything
above 64 MiB: one 64 MiB part fits all six, and nothing suggests a larger one in any model. These are lower bounds
(heaps and other uninitialised sections are invisible to this method), so XFM's 17 MiB does not show a smaller part.
Lofi-12 and Mega link high because a sample pool sits below the image at `0xC0E00000` (C.6.1).

### A.3 Toolchain and SYS/BIOS

- **RTS** (`analysis/lib_match.py` against `rts6740_elf.lib` of CGT 8.3.2, 8.3.9, 8.3.10, 8.3.13, 8.5.0;
  `rtsver.py`): in all ten images 8.3.2 = 8.3.9 = 8.3.10 give the most unique matches (e.g. 8bit 3.0.76:
  107 functions / 14692 bytes; 8.3.13: 102 / 10756; 8.5.0: 86), and the functions that only the older libraries
  match are `powf`, `tanf`, `__TI_readmsg` (all ten) plus `cot`, `cotl`, `cotf`, `__c6xabi_divlli` in some. No
  function matches only 8.3.13. So the Liven RTS is the pre-8.3.11 form; SmplTrek's is 8.3.11-8.3.13
  (the same method as LIB-2). 8.3.3-8.3.8 are not installed, so the lower bound is open.
- **SYS/BIOS**: no version string (only `xdc.runtime.Error.raise: terminating execution` and
  `xdc.runtime.Startup: 'maxPasses' exceeded`). The repo's `analysis/sysbios_match.cfg` built with
  SYS/BIOS 6.76.03.01 and **CGT 8.3.10** (`bios/`) gives 66 unique kernel matches in 8bit (all three), XFM
  (both), Lofi-12 (both) and Mega, and 77 in Bass&Beats and Ambient; the same library gives SmplTrek 3.2.174 only
  62 (69 with the 8.3.13 build, LIB-3). So the kernel is SYS/BIOS 6.76.03.01 code or a release with identical
  code, compiled with the older CGT; other SYS/BIOS releases were not tried.
- All ten are configured for the DA850 device class (INT-17) and need no peripheral the C6742 lacks (INT-16):
  the firmware cannot name the part.

## B. SYS/BIOS static configuration

### B.1 Tasks

`analysis/init_data.py --tasks --b14` (`*.tasks.txt`) and the priority set-up read at each
`task_handler_set` call (`analysis/packets.py --calls`; `task_handler_set`/`task_handler_bind` carried from
SmplTrek by `func_match`, hash and calls passes, `*.carried.txt`). Every task has a 2 KiB stack and the
common `task_handler_entry` fxn, mode 4 (inactive), priority -1 until the app sets it, except one static task at
priority 1 and Idle at 0.

| Handler | Priority | Set at (8bit 3.0.76) | Other products |
|---|---|---|---|
| `HAL::FlashMemoryDriver` | 14 (constant in the callee) | `0xC0525E18` | same in all ten |
| `MIDI::MIDIStreamUART` | 13 | `0xC0537BD4` | same |
| `IOObserver` (object `0xC04E4518`) | 13 | `0xC055D498` | same |
| `AsyncTaskHandler` (object `0xC04E467C`) | 7 | `0xC05687AC` | same |
| `ResourceLoader` | 1 | — (class absent) | Lofi-12 `0xC1F49F02`, Mega `0xC2020FCA`, Bass&Beats `0xC13EF0A0`; Ambient passes a variable (A10, `0xC1698DE0`) |
| static task, bound in `application_run` (`0xC056CE10`, no set call) | 1 | | same pattern |
| Idle | 0 | | |

Task objects: 6 in 8bit and XFM, 7 in Lofi-12, Mega and Ambient. Bass&Beats has 6 static objects although it
starts a ResourceLoader too (its vtable is stored at `0xC13EEF8C`, in the same function as the set call); that
task's handle comes from a call (`0xC140CDD0` / `0xC14147C8`), not read further. There is no panel, USB, graphics or LED task. The four platform tasks have SmplTrek 3.2.174's priorities (14, 13,
13, 7), one above Lofi-12 XT and CyDrums; the static main task runs at 1 here against 3 in the SmplTrek family.

### B.2 Interrupts, Swis, clock

- **Hwi map, simulated** (`hwisim.py`: runs the SYS/BIOS INTMUX writer, e.g. 8bit 3.0.76 `0xC0562778`,
  with the copy table applied): identical in all ten. INTSEL 4 = 36 (I2C0), 5 = 8 (EDMA3 CC0 completion),
  6 = 61 (McASP0), 7 = 75 (GPIO bank 8), 8 = 38 (UART0), 14 = 4 (Timer64P0 TINT12), the rest 0; IER `0x41F3`
  (NMI, interrupts 4-8, 14). Event names per StarterWare `interrupt.h`.
- **Hwi objects** (`hwiobj.py`: module state found by its INTMUX1 value, dispatch table at +44): handlers in
  8bit 3.0.76: int 4 `0xC0549E00`, int 5 `0xC0563F10` (= `edma3_completion_isr`, hash-matched), int 6
  `0xC052BDD0`, int 7 `0xC05552CC`, int 8 `0xC0530F00`, int 14 `0xC056C600`; per-image addresses in the script
  output. The GPIO bank 8 handler (read) tests one pin whose number is a run-time global (B14+28), clears it and
  calls a delegate through the object at `0xC04E4684`; its role is not settled.
- A second INTMUX writer exists inside a large function of the test-mode code (8bit `0xC053C0AC`, in the
  `LizardTest` area); not simulated.
- **Swis**: `Swi_post` (hash-matched) has exactly two call sites in each image: the clock function and the audio
  block ISR (8bit 3.0.76 `0xC056C650`, `0xC052B960`), the same two-Swi design as SmplTrek.
- **Clock**: a timer object with period 1000, periodType 0 (µs), intNum 14 exists in all ten (8bit 3.0.76
  `0xC057B530`, fxn `0xC056C600`), the same shape as SmplTrek's `g_clock_timer_period`: a 1 ms tick (probable,
  field layout as in platform-map "Clock tick").

## C. Hardware use

### C.1 Audio

Board-level set-up, 8bit 3.0.76 `0xC052C300` (read): PSC enables (PSC1 module 7, PSC0 modules 0 and 1),
`EDMA3Init`, `edma3_callback_register`, I2C slave address **0x18** (`0xC054A174(0x01C22000, 24)` at
`0xC052C3B8`), then the codec start-up `0xC052C06C`, McASP set-up `0xC052C0D8`, transfer start `0xC052C24C`.

**Codec, simulated** (`codec_sim.py`: runs the codec start-up with `codec_write` hooked; outputs
`*.codec.txt`, decoded with `analysis/codec_map.decode`). `codec_write` here takes (I2C base, register
B4, value A6) like SmplTrek's and stores the pair before an I2C send (`0xC0549FC8`, read). 42 writes, identical
in all ten except register 2:

- reset (reg 1 = 0x80); reg 9 = 0x30 (I2S, 32-bit words), reg 10 = 0;
- **reg 2 = 0x22** (ADC and DAC at fs(ref)/2) in 8bit, XFM, Lofi-12, Mega; **0x44** (fs(ref)/3) in Bass&Beats and
  Ambient; reg 7 = 0x0A;
- ADC programmable high-pass coefficients (page 1, regs 65-76), reg 107 = 0xC0, reg 12 = 0x50; LINE1L/LINE1R to
  the left/right ADC at 0 dB (regs 19, 22 = 0x04), MIC3 not connected; DACs routed to HPLOUT/HPLCOM/HPRCOM and
  both line outputs at 0 dB (regs 37-93).
- Not written: reg 8 (so BCLK/WCLK are inputs: the codec is a clock slave), regs 3-6 and 11 (PLL off). Every
  register used is in the AIC310x map, and the slave address is 0x18: the same codec family as SmplTrek
  (probable; same identification argument as `symbols` `codec_write`).

**McASP0** (read, StarterWare McASP driver hash-matched; all ten checked at the call sites with
`packets.py --calls`): I2S, two 32-bit slots, DMA port (`McASP{Rx,Tx}FmtI2SSet(32, 32, 0)`); TX frame sync
internal, rising edge (`McASPTxFrameSyncCfg(2, 16, 2)`), RX frame sync external with TX/RX clocks synchronised;
`McASPTxClkCfg(MCASP_TX_CLK_INTERNAL 0x8020, CLKXDIV 0, HCLKXDIV n)` with **n = 7 (÷8)** in 8bit, XFM, Lofi-12,
Mega and **n = 11 (÷12)** in Bass&Beats and Ambient; serialiser 0 transmit, 1 receive; PDIR outputs
`0x14000001` (AXR0, ACLKX, AFSX), inputs `0xA0000002` (AXR1, ACLKR, AFSR). So the DSP generates bit and frame
clock (64 bit clocks per frame). **Corrected 2026-12-09 from the register values the apps write (emulator):** the
divider is in ACLKXCTL (`0xA7` or `0xAB`: CLKXDIV 7 or 11, internal bit clock) and AHCLKXCTL is 0, so the high
clock comes in on the **AHCLKX pin** from outside and is not AUXCLK: fs = AHCLKX / 512 or / 768.

**Sample rate.** Float constants built in code (`consts.py` census, `*.consts.json`): 48000.0f is the
dominant rate constant in 8bit (41 sites in 3.0.76), XFM (26), Lofi-12 (80 in 2.1.65), Mega (14) with 1/48000
(4-12 sites); Bass&Beats and Ambient have 32000.0f (25 and 29 sites) and 1/32000 (9 and 5) instead. The three
independent ratios agree (codec /2 against /3, McASP ÷8 against ÷12, 48000 against 32000): **48 kHz** in the first
group and **32 kHz** in Bass&Beats and Ambient, if AHCLKX and the codec's master clock are both 24.576 MHz (then
fs(ref) = MCLK / (128 × Q) with the reset Q = 2 is 96 kHz). That clock value is an inference: no code names it.

**Block size** (EDMA PaRAM templates, read with `init_data.py`, source/destination `0x01D02000` = McASP0 DMA port):
8bit warps BCNT 128 four-byte words = **64 stereo frames** per block (1.33 ms at 48 kHz), buffers
`0x11F00000`/`0x200`/`0x400`/`0x600` (templates 3.0.76 `0xC0576924`-`0xC057698C`); XFM, Lofi-12, Mega BCNT 256 =
**128 frames** (2.67 ms), Bass&Beats and Ambient 128 frames at 32 kHz (4 ms), buffers `0x11F00000`-`0x11F00C00`.
Link fields differ between the two generations (`0x4800`-`0x4860` against `0x4F80`-`0x4FE0`).

### C.2 Pins (simulated)

`pinmux.py` runs every function that addresses SYSCFG0/1, SPI1 or UART0 in isolation (no arguments) and
logs the register writes; `pmdecode.py` names each 4-bit field from StarterWare's
`hw_syscfg0_C6748.h`. Identical in all ten (`*.pinmux.dec`):

- McASP0: ACLKX0, AFSX0, AHCLKX0, AMUTE0, AXR0_0, AXR0_1
- UART0 RXD/TXD; I2C0 SCL/SDA
- SPI1: CLK, SIMO0, SOMI0, **SCS0 only**, ENA
- GPIO: GP0[0-3], GP1[8, 10-15], GP2[0-1], GP3[8, 10, 15], **GP4, GP5, GP6 all 16 pins**, GP8[8, 9, 15]
- SYSCFG0 KICK0/1 unlock; SYSCFG1 `+0xC` (PUPD_ENA) written 0.

Limit: helpers that take arguments run with zeros, so a branch-dependent write can be missed (one helper with seven
PINMUX12 sites logged one write).

### C.3 Panel input and LEDs

- No panel MCU (INT-14): the scans are DSP code. `KeyboardScan`, `ControlSwitchScan` and `DynamicLightingScan`
  derive from `Foundation::DynamicScan`; the first slots of `KeyboardScan` and `DynamicLightingScan` (8bit 3.0.76
  `0xC056AA00`, `0xC0568A60`, read; `ControlSwitchScan`'s not read) enable PSC1 module 3 (GPIO) and drive GPIO
  through the `gpio_write`/`gpio_read` helpers. With 48 GPIO pins of banks 4-6
  muxed as GPIO (C.2) this is a matrix scan of keys, switches and LEDs (inference from the pin count).
- `IOObserver` (task, priority 13) reads GPIO bank 2 (`gpio_read_bank16(2)`, 8bit `0xC055D634`) (inference:
  the encoder input, `RotaryEncoderDelegate`).
- Pots: `VRReaderDelegate`, `VRMedianFilter`, `VRFluctuationFilter`, `HAL::ADHandlerComponent` and
  `HAL::PowerLevelChecker<int, 3>` (battery, base `ADHandlerComponent`) exist in all ten. **The converter (read in
  Bass&Beats 1.1.27 and run in the emulator, 2026-12-09):** one 8-bit serial ADC on SPI1, read while the flash's chip
  select is high, behind a 16-way multiplexer addressed by GP1[0..3]. `0xC1418628` clocks two bytes and takes
  3 leading bits, 8 data bits, 5 trailing bits; `0xC1402B48` steps the multiplexer through all 16 channels in the
  order `0,1,2,3,5,6,7,4,8..15` (table `0xC14AA2C8`); `0xC1402D44` reads one channel on demand. **Channel 15 is the
  battery**: backup mode (`0xC13E3388`) shows `BT.LO` below 180 of 255. Which knob is on which channel was not traced,
  nor whether the other five products use the same order. How the ADC is selected is not seen in the code (inferred:
  it is enabled by the flash's deselected chip select); the part is unknown.
- `TempoLED` drives an LED from a `Foundation::PWMEvent` (lambda class names, all ten).

### C.4 Display

No display driver class (no OLED, LCD, Graphics class in any image; `*.classes.txt`). The UI strings are
four characters with dots folded in (`BT.LO`, `D.ERR`, `R.DLY`, `P.OFF`, `RX.CH`, `LVN.8`), the vocabulary of a
four-digit segment LED display (inference; the segment font and digit drive were not located). Longer strings
(`SAMPLERATE CRUSHER`, `REVERSE DELAY`) also exist; their consumer was not traced.

**Display and LED drive (Bass&Beats 1.1.27 in the emulator, 2026-12-09).** One LED matrix, 7 rows x 16 columns,
refreshed entirely by DMA: Timer64P0's TIM34 (PRD34 `0x736`, about 77 us) triggers EDMA channel 11, whose 91 linked
sets write the columns to GP6[0..15] (OUT_DATA67, `0x01E2608C`), 7 rows x 13 brightness phases. Completion codes chain
to static channels 12-17 and 20, which select a row by driving one of GP1[8, 10-15] low, and 21, which turns all rows
off. Rows 0-3 hold the characters (one row per character, inferred from how the pattern changes with the text). The
text buffer most screens format into is `0xC14AEB90`. All six products boot far enough to run on the same board model.

### C.5 MIDI

DIN only: `MIDI::MIDIStreamUART` over `HAL::UARTDriver` on UART0 (the only UART addressed, pinmuxed and
interrupt-mapped). The MIDI stream set-up passes 31250 (`mvk 31250,b4`, one site in each image; 8bit 3.0.76
`0xC0537C0C`). Menu strings include `RX.CH`, `TX.CK`, `TX.PC`, `RX.PC`, `TX.CC`, `M.CMD`, `M.OUT`, `THRU`.
No USB: no USB0 address, no USB class, no USB interrupt (all ten).

### C.6 Storage

SPI NOR flash only (no MMC/SD address, no FatFs, no card class). `HAL::FlashMemoryDriver` runs as a task on SPI1.
Traced in 8bit 3.0.76:
- PRESET image: `0xC051F114` reads 44 bytes at flash `0x240000` (a pmtd header plus one partition entry), compares
  the tag `pmtd`, then looks up `PMEM` and `PPTN` (strings referenced at `0xC051F214`-`0xC051F288`).
- Backup data: `BackupHandler::vfunc_0` (`0xC0529BE8`) reads flash `0x640000` into the kind-4 buffer before export.
- The region layout of each product is in C.6.1; the constants an earlier pass listed as untraced (`0x641000`,
  `0x651000`, `0x671000`, Bass&Beats `0xE7F000`) are region bases there. Ambient's `0xD80000` (also in Mega) is not
  a region base and was not traced.
- Settings and data are tagged: `PREF` in all six products, plus four-letter tags (8bit: `ACOE`, `APOF`, `BTYP`,
  `SCHM`, `CSRC`, `MCMD`, `MRCH`, `PTRN`, `LVSQ`, `SEQN`, `SPL8`, `L8PM`, `L8WD`, `WAV8`, ...); layout not decoded.

### C.6.1 Flash layout per product (2026-11-30)

Latest release of each product, read from the disassembly. Method: `HAL::FlashMemoryDriver::put_address` is
hash-matched from SmplTrek 3.2.174 in all six (`func_match`, similarity 1.0); it stores a **24-bit** big-endian
address and has three callers (the erase, program and read workers). `flashdrv.py` lists the driver's entry
points and their callers: three request functions (8bit 3.0.76 `0xC0525B88` program, `0xC0525C60` erase,
`0xC0525D48` read, named by position and argument shape as in SmplTrek), called from one storage area of the app
(8bit `0xC051E9xx`-`0xC051F7xx`) that takes every address from small helper functions returning a base, a
base + index × size, a size or a count. `flashgetters.py` lists the helpers that build a flash-sized constant and
`flashcounts.py` the constant-returning helpers called next to each one's call sites; the pairing of a count with
a region was read at the sites (8bit: loop bound `0xC0515378` against the index passed to `0xC05158F0`,
`0xC051F684`-`0xC051F6C0`) or follows from the regions being contiguous. Contents are named only where a class or
string settles it; "entries" otherwise.

| Product | Regions (helper address) | Highest address used | Smallest standard part |
|---|---|---|---|
| 8bit warps 3.0.76 | `0x640000` 4 KiB (`0xC050B80C`); `0x641000` 64 × 1 KiB (`0xC0546048`); `0x651000` 128 KiB (`0xC04F37E0`, size `0xC04F3854`); `0x671000` **128 × 8 KiB** (`0xC05158F0`, count `0xC0515378`, size `0xC0515DE4`) | `0x771000` | 8 MiB |
| XFM 3.0.46 | `0x640000` 4 KiB (`0xC100EF0C`); `0x641000` 32 × 4 KiB (`0xC100F998`); `0x661000` **128 × 16 KiB** (`0xC10187E8`, count `0xC10181E8`, size `0xC1018B2C`) | `0x861000` | 16 MiB |
| Bass&Beats 1.1.27 | `0xA56000` (`0xC13BC570`, extent not read; `0x5AA000` and `0xA57000` also built, not traced); `0xE57000` 16 KiB entries (`0xC13BD2D8`) and `0xE77000` 4 KiB entries (`0xC13CB110`), 8 each if contiguous (two helpers return 8); `0xE7F000` **128 × 12 KiB** (`0xC13B8724`, count `0xC13B8120`, size `0xC13B8B0C`); `0xFFF000` 4 KiB (`0xC13AF78C`) | `0x1000000` | 16 MiB, used to its last sector |
| Lofi-12 2.1.65 | `0x200000` 4 KiB (`0xC1F02C6C`); `0x201000` **64 × 24 KiB** (`0xC1F0B724`, count `0xC1F0B1B4`, size `0xC1F0BC8C`); `0x381000` + 8 × n (`0xC1ED80E8`), the sample area | about `0xF39000` (inference) | 16 MiB |
| Mega 1.1.37 | `0x280000` 4 KiB (`0xC1FD660C`); `0x281000` 32 × 4 KiB (`0xC1FEEBD8`); `0x2A1000` **128 × 32 KiB** (`0xC1FE4A24`, count `0xC1FE4378`, size `0xC1FE4EB0`); `0x6A1000` + 8 × n (`0xC1FA97A8`), the sample area | about `0xF6B000` (inference) | 16 MiB |
| Ambient Ø 1.5.45 | `0x280000` 4 KiB (`0xC1653E0C`); `0x281000` **128 × 16 KiB** (`0xC165C424`, count `0xC165BB18`, size `0xC165CC78`); `0x481000` (`0xC16A3350`); `0x682000` + n × 512000 bytes (`0xC1669244`-`0xC1669274`), with a helper returning `0x97E000` (`0xC1697B94`) = `0x1000000` - `0x682000` | `0x1000000` | 16 MiB |

- The 128-entry regions (64 in Lofi-12) are consecutive with the region after them in every product, and their
  entry sizes differ (8, 16, 12, 24, 32, 16 KiB): the per-pattern record of each product (inference from the count
  and from `PTRN`; the record was not decoded).
- **One device, 16 MiB at most.** A 24-bit address and the single chip select (C.2) limit every image to 16 MiB;
  no counterpart of SmplTrek's `flash_select_address` / `select_device` (its second flash device) was matched by
  `func_match`. Bass&Beats and Ambient use the part up to `0x1000000`.
- **Lofi-12 and Mega sample areas (inference).** The flash helper is base + 8 × n, and the end is taken from the RAM
  side: the sample pool starts at `0xC0E00000` in both, with a length of `0xBB8000` = 128 × 96000 bytes in Lofi-12
  (`0xC1ED6980`) and `0x8CA000` = 96 × 96000 in Mega (`0xC1FA8160`). A flash transfer of that whole length was not
  traced, so the two "highest address" values assume the flash area is as long as the pool.
- **8bit warps** is the only product whose layout fits an 8 MiB part. All three releases build the same flash
  constants (`consts.py`), so that holds from 1.1.62. Whether the unit carries a smaller part cannot be read from
  the firmware.
- Ambient's backup kinds select among these regions: the BackupHandler field that picks the kind (E) also picks the
  flash base, +24 = 1 → `0x481000`, = 2 → `0x682000`, else `0x280000` (`0xC167BED0`-`0xC167BEF0`).
- Limit: only addresses that reach the driver through these helpers were followed. A region reached by a computed
  address, or one only the bootloader uses, would not appear.

### C.7 Power and battery

`BatteryLevelChecker`, `HAL::PowerLevelChecker<int, 3>`, `PowerManagerDelegate` in all ten; UI strings `BATT`,
`ALKL`, `NIMH`, `LTHM` (battery type), `BT.LO`, `P.OFF` (auto power-off; tag `APOF`). The battery measurement path
is the converter's channel 15 (C.3). The POWER button is read on GP3[8] (Bass&Beats `0xC13F8DE4`).

## D. Application

Class counts (RTTI, `*.classes.txt`): 8bit 146/146/153, XFM 153/151, Bass&Beats 169, Lofi-12 165/167,
Mega 178, Ambient 165. 79 non-library classes are common to all six latest releases (platform: HAL, MIDI,
Sequencer, Menu framework, `BackupHandler`, `DataExport`, `FactoryResetHandler`, base oscillators, voice
assigners, `SoundEffect::OverDrive`, `SamplerateCrusher`). Product-only classes (absent from the other five):

Classes found in that product only (the other five latest releases lack them), then notable classes shared
with some but not all products (`*.classes.txt`):

| Product | Only here | Shared with some others |
|---|---|---|
| 8bit warps | `SoundOSC::OSCGenerator<float, 4, 0..4>` and `OSCObject<float, 4, 0..4, 6>` (five generator kinds), `Envelope::EnvelopeGenerator`/`EnvelopeObject`/`TypeGenerator`, `Modulation::PropertyEditor`, `Looper::LooperEngineDelgate`, `AutoWah`, `Phaser`, `Tempo::BPMSyncSource`, `WaveCapture`, `WaveEdit`, `WaveEditor` (`NormalEditor`, `SimpleEditor`), `WaveCopy`, `WaveSave`, `WaveExport` | `CassetteTape` (Lofi), `Infinity`, `Tunnel` (Lofi, Ambient), `StereoDigialDelay` (XFM, BnB, Mega) |
| XFM | `FMSynthesisGenerator<float, 1/2, 4>`, `FMSingleGenerator`, `FMEditGenerator`, `FMAttackProcess`, `FMMorphProcess`, `FMWarpProcess` (UI `WARP`, `FM`, `MRPH`, `ATK`), `SoundCapture` | `SoundExport` (BnB), `Isolator` |
| Bass&Beats | `OSCDrumInst`, `OSCDrumInstGenerator`, `OSCWaveTableSynthBass`, `DrumKitDelegate`, `WaveTableSynthDelegate`, `Compressor`, `DrumEffect`, `DrumKit*` (Edit, Load, Save, Select, Export, BankSave), `WaveTableBankSave`, `WaveTableSampleSave` | `WaveTableTransfer` (Ambient), `ResourceLoader` |
| Lofi-12 | `AnalogRecord`, `HiGain`, `OSCObject<float, 0, 1/2, 10>`, `VoiceAssignerChopMono`, `EditedSampleSelect` | `SampleEdit`, `BankExport`, `RackComp`, `HoldDelay`, `VoiceAssignerChop` (Mega), `QuickSampling` (Mega, Ambient), `CassetteTape` (8bit) |
| Mega | `SampleBoySynthesisCore/Generator<float, 1/2>`, `VoiceAssigner`, `VoiceAssignerFM`, `VoiceAssignerPCM`, `VoiceAssignerDCSG`, `VoiceAssignerShot`, `FMSound*` (Load, Save, Export), `FMBank*`, `SampleImport`, `ImportedSampleSave` | `SampleEdit`, `BankExport`, `RackComp`, `HoldDelay` (Lofi) |
| Ambient Ø | `SignalGenerator`, `SingleSignalGenerator`, `StreamSignalGenerator`, `RampPlus`/`RampMinus`, `VoiceAssignerUnison`, `HallHi/Mid/Low`, `RoomHi/Mid/Low`, `DriveEffect`, `Chorus`, `WaveTable*` and `Noise*` (Select, Import, Export, Rename), `SoundEngine::TuneAllDelegate`, `SoundOSC::LoadSampleDelegate` | `WaveTableTransfer` (BnB), `QuickSampling`, `TiltFilter` |

Every product has a step sequencer (`Sequencer::SequencerPlayer`, `ArpeggiatorPlayer`, `Metronome`,
`SequencerPrecount`), MIDI sync (`SyncClockGenerator/ReceiverDelegate`, UI `SYNC`, `S.I.PO`, `S.O.PO`), a test mode
(`LizardTest` / `TestMode`, UI `TEST`) and a factory reset (`F.RST`). Menu strings of 8bit 3.0.76 (short UI
strings, `LIVEN_8SYSTEM_3_0_76.ui.txt`) include oscillator shapes (`SINE`, `SAW`, `R.SAW`, `TRI`, `SQAR`,
`LOG`, `R.LOG`, `RAND`), voice modes (`POLY`, `MONO`, `ARP`, `P+M`), filter types (`LPF`, `BPF`, `HPF`), effect
names (`TAPE`, `INF`, `TNNL`, `PLAT`, `ARNA`, `ROOM`, `HALL`, `R.DLY`, `A.WAH`, `R.MOD`, `TRML`, `PHSR`, `DIST`, `CRSH`,
`DLY`, `FLNG`, `CHRS`), sequencer (`QNTZ`, `LEN`, `TRPS`, `MTRO`, `P.CNT`, step lengths `1/32`-`1/1`).

## E. SysEx protocol (backup, transfer) and the update path

Read in 8bit 3.0.76; the transport functions are hash-matched (normalised bodies identical) in all ten images by
`func_match` from 8bit 3.0.76 with my names (`liven8-3.0.76.syms.json`, results `l8-*.fm.json`).
Per-product values (header byte, accepted kind) were read in each image.

**Message framing.** `F0 00 48 04 00 00 <dev> <cat> <cmd> <payload, 7-bit packed> F7`, the update's framing. The
7-byte header template is stored twice in each image (8bit 3.0.76 `0xC0578518` receive, `0xC0578520` send) and its
device byte is the product number: 2 (8bit, all three), 3 (XFM), 4 (Bass&Beats), 7 (Lofi-12), 11 (Mega), 13
(Ambient). Packing (`pack7` `0xC0555360`, `unpack7` `0xC0550720`, read): groups of seven bytes behind one byte that
holds their top bits, bit 6 for the first, as `sonicware_integrity.unpack7`.

**Receive.** `MIDIStreamUART::parse` delivers SysEx to `MIDIInputPortDelegate` slot 7 in chunks with a flag
(0 whole, 1 first, 2 middle, 3 last; platform-map "MIDI receive"). Two delegates forward it:
- `BackupHandler` slot 7 (thunk `0xC052A3B8` → `0xC052A360`, `receiveSystemExclusiveMessage`, name from the lambda
  type name) builds a `std::function` and calls `sysex_rx_feed` `0xC05507E8` on the shared receiver object
  `0xC04E4568`;
- the app delegate's slot (`LizardDelegate::vfunc_31` `0xC0502A00`) calls the same feed with a plain callback
  `0xC0544BEC`.
`sysex_rx_feed` (jump table `0xC057E320` on the flag) compares the first seven bytes with the header template,
keeps byte 7 (category) and byte 8 (command), unpacks the rest into `0xC04E2DD0`, and at the end calls the callback
with (category, command, data, length). **Both callbacks return unless category = 0x60** (`mvk 96`: BackupHandler
lambda target `0xC052A080`, main callback `0xC0544BEC`). (The app-delegate callback was read in 8bit 3.0.76 only; in the other images the BackupHandler and WaveTableTransfer callbacks were checked, `sysexlam.py`.) No third caller of the feed was found (code references to
`0xC04E4568`: `0xC0502A40`, `0xC052A38C`, `0xC0544A54`, the last a reset).

**Commands (category 0x60).**

| cmd | Payload (raw) | Receiver (BackupHandler, `0xC052A080`) | Sender |
|---|---|---|---|
| 1 begin | 8 bytes: u32 kind, u32 total length | stores both (`0xC057B9C8`); kind ≠ expected → `D.ERR` | `0xC054ED10` (8 bytes from the export header) |
| 2 data | up to 210 bytes | copies to the kind's buffer at the running offset (B14+16), shows 100 × offset / total | `0xC054EB88`, driven by `DataExport` slot 0 `0xC054EB98`, chunk = min(210, remaining) |
| 3 end | u32 CRC | recomputes and compares; equal → save, else `D.ERR` | `0xC054EB70` |

- CRC: `crc32_update` `0xC0565DE0` is a bitwise reflected CRC-32 (polynomial `0xEDB88320`, inverted in and out:
  zlib's `crc32`). The sender seeds it with the CRC of a 4-byte per-kind constant (`kind_magic` `0xC0544A6C`,
  kinds 0-4, a switch of 32-bit constants) and continues over the data; the receiver does the same.
- 210 raw bytes pack to 240, so a data message is 250 bytes: the same chunk size as the firmware update.
- Accepted backup kind (begin check) per product: 8bit 4; XFM 3; Lofi-12 1; Mega 3; Bass&Beats 6; Ambient 1, 3 or
  6, chosen from a BackupHandler field (`0xC167BA00`: +24 = 1 → 1, = 2 → 3, else 6). `WaveTableTransfer`
  (Bass&Beats, Ambient) has its own handler with kind 7 (`sysexlam.py`).
- 8bit 3.0.76 kind 4 lives at `0xC04CB848` (`kind_buffer` `0xC0544E14`) and is read from flash `0x640000` before an
  export (C.6).

**Firmware update.** The update uses category 0x7F (INT-13). The app's only SysEx consumers drop every category but
0x60, so **the app does not receive firmware updates** (fully shown for 8bit 3.0.76); that is the bootloader's job, and no Liven file carries a
bootloader image (INT-14). How the unit enters the bootloader (key combination at power-on, say) is not in the app
code read here.

**Checked in the emulator (Bass&Beats 1.1.27, 2026-12-09).** The app's EXPT sends byte for byte what a unit sent for the
same backup. In IMPT a kind-6 begin message gives `RCV` and any other kind `D.ERR`; the mode is at `0xC137C6C0` (0 EXPT,
1 IMPT). `kind_magic` returns -1 for kinds above 6 and the sender then uses a plain CRC-32.

## F. Release history

Function-level match between consecutive releases (`func_match`, `l8a.fm.txt`, `l8-LIVEN_8SYSTEM_2_0_67`,
`xfm.fm.txt`, `lofi.fm.txt`): 8bit 1.1.62 → 2.0.67 94% of functions matched, 2.0.67 → 3.0.76 88%, XFM 2.0.43 →
3.0.46 96%, Lofi-12 2.0.55 → 2.1.65 90%. The platform parts simulated above (codec writes, pinmux, Hwi map,
McASP dividers, PaRAM shapes, task priorities) are identical between releases of each product.

- **8bit 1.1.62 → 2.0.67**: same class set; new menu strings `PC.CH`, `TX.PC`, `MPCH`, `MRPC`, `CNTR`, `ADSR`
  (program-change and MIDI settings).
- **8bit 2.0.67 → 3.0.76**: six effect classes added (`AutoWah`, `OverDrive`, `Phaser`, `ReverseDelay`,
  `RingModulator`, `Tremolo`; UI `A.WAH`, `DIST`, `PHSR`, `R.DLY`, `R.MOD`, `TRML`), `RX.PC`, `CN.LP`, `LOOP`,
  `SCHM`; `ADSR`, `PC.CH`, `TX.CH` dropped; code grew 42 KiB; and the update now carries a PRESET image (PMEM, PPTN).
- **XFM 2.0.43 → 3.0.46**: same class set; strings ` SPK`, `CN.LP`, `LOOP`, `SCHM`, class name `EditedSoundSelect`
  (string only) added.
- **Lofi-12 2.0.55 → 2.1.65**: `SoundEffect::HiGain` added; strings `NGEN`, `NS.GT`, `S.MAX`, `CN.LP`, `LOOP`,
  `SCHM`.
- `CN.LP`, `LOOP` and `SCHM` arrive in the latest release of 8bit, XFM and Lofi-12 and are present in Bass&Beats,
  Mega and Ambient: a shared feature added across the line (meaning not read).

## G. Relation to SmplTrek and between the Liven products

- **Shared with SmplTrek 3.2.174**: 55-68 class names per product (SmplTrek RTTI `work/smpltrek-3.2.174.rtti.json`);
  `func_match` from SmplTrek pairs 479-612 of its functions (5-7%; `*.fm.txt`): TI drivers (StarterWare
  EDMA3, McASP, GPIO, I2C, UART), SYS/BIOS, the task framework (`task_handler_set/bind`,
  `async_task_handler_start`), `MIDIStreamUART`, `MIDIInputPort::handle_channel_message`, `FlashMemoryDriver`
  helpers, and the codec functions (`codec_reset` hash-matched; `codec_write`, `codec_set_audio_interface`,
  `codec_input_init` carried by the calls pass at low similarity and not relied on; `codec_set_sample_rate` is a
  different, fixed-divider body here). Hardware differences from the SmplTrek board: DSP is the I2S master (SmplTrek:
  codec master, PLL from 24.576 MHz MCLK), serialisers 0/1 (SmplTrek AXR13 out / AXR14 in), no UART1, MMC/SD, USB,
  panel MCU or OLED; same codec family at the same I2C address.
- **Between Liven products**: `func_match` from 8bit 3.0.76 pairs 31-37% of its functions in the other five
  (`l8-*.fm.txt`), against 84-88% for its own earlier releases. The six apps are one codebase with a
  product-specific sound engine and data menus (section D).
- **Two platform generations**, by every simulated or read hardware value: (a) 8bit warps, XFM, Lofi-12, Mega:
  48 kHz, boot stack in DDR, SYS/BIOS match 66; (b) Bass&Beats, Ambient: 32 kHz, boot stack in L1D, SYS/BIOS match
  77, code-built Timer64P0 TCR/TGCR accesses (`+0x20`, `+0x24`; also in Mega, which is otherwise group a).
  8bit warps alone uses a 64-frame block.

## H. Palette-swap preparation (2026-12-07)

Static reading for the Liven Bass&Beats palette-swap test plan (Phase 0). Tools: `tools/liven_probes.py`,
`tools/liven_backup.py`, `tools/patches/sterilise_liven.py`, `palette_swap.convert_syx()` (library only: the
`palette_swap.py` command line refuses every Liven file); key map in
[20-liven-key-map](20-liven-key-map.md). "read" = instructions read; "inferred" otherwise.

**Backup (EXPT, kind 6).** The export reads `0x5AA000` bytes from flash `0xA56000` (`0xC13E3474`-`0xC13E3494`,
read request `0xC13DB2E0`) and then takes the kind constant (read), so a backup is flash `0xA56000`-`0x1000000`.
`kind_magic` `0xC13F87CC` (table `0xC14AFC2C`): kinds 0-6 = `D88DE58D`, `C21F0EB2`, `462CC587`, `7A0B05A5`,
`52ACA4D5`, `E70DB8B1`, `6BF095E0`; kind length `0xC13F8BEC` gives `0x5AA000` for kind 6 (read).
**Confirmed on a unit (2026-12-07):** two EXPT captures from a Bass&Beats 1.1.27 over USB MIDI
(`tools/liven_midi.py capture`) are byte-identical: 7,070,513 bytes, 28,284 messages, declared length `0x5AA000`,
end CRC = zlib CRC-32 of the data seeded with the CRC of `6BF095E0` (passes; capture SHA-256 `261e680a...153e`,
data `d0341b49...8cf4`). The data holds no `cmtd`/`mmtd`/`pmtd` tag and no AIS header, as the range implies;
only 9 of its 1,450 4 KiB sectors are erased. 8bit 3.0.76's
kinds 0-4 for comparison: `366F01E3`, `A9D34B2B` (corrected 2026-12-07 from a mis-transcribed `A9D44B2B`; `0xC0544ABC`, and the CRC of
Sonicware's 8bit drum-sound files), `B4A1ED69`, `D41C9992`, `DFAD0BCC` (read, `0xC0544A6C`).

**PRESET (`pmtd`) image (read unless marked).** Every app reads a 44-byte header (tag `pmtd`, +12 bit 0 set =
invalid, +28 partition count, 12-byte entries from +32: tag, offset from the header, length) at a fixed flash offset:

| App | Offset | Partitions | Read where | Missing image |
|---|---|---|---|---|
| Bass&Beats 1.1.27 | `0x1C0000` (`0xC13C5870`) | PNSD, PISD at start-up (`0xC13C5864`); PWTD, PKTD, PPTN in factory reset (`0xC13C61F4`) | start-up (inferred) and F.RST | loader returns -1; its caller ignores it and reads an unfilled buffer |
| XFM 3.0.46 | `0x240000` (`0xC102D9E8`) | PFMD, PPTN | F.RST only (`0xC102D9CC`) | silent, then "  OK" |
| 8bit 2.0.67 | `0x240000` (`0xC051AE74`) | PMEM, PPTN | F.RST only | silent, then "  OK" |
| Lofi-12 2.1.65 | `0x180000` (`0xC1F27EB8`) | PPTN | F.RST only | silent, then "  OK" |
| Mega 1.1.37 | `0x1C0000` (`0xC1FF0178`) | PFMD, PPTN | F.RST only | silent, then "  OK" |
| Ambient 1.5.45 | `0x1C0000` (`0xC166A158`) | PPTN, PPT2 (PNSD loader without a caller) | F.RST only | silent, then "  OK" |

- No app shows an error, retries or hangs on a missing PRESET image; donors read it only in factory reset, so they
  boot without one. Bass&Beats' loader has no checksum.
- Mega and Ambient look at `0x1C0000`, where the Bass&Beats keeps its own PRESET header: a donor factory reset
  (DRUM + POWER under every donor, doc 20) would copy Bass&Beats' PPTN records into the donor's pattern slots
  (inferred). Never run a donor's factory reset unsterilised.
- The Bass&Beats PRESET body's size is not fixed in code. Its header is below every donor region; the body
  overlaps Lofi-12 writes if longer than 256 KiB, Mega/Ambient if longer than 768 KiB, XFM/8bit if longer than
  4.25 MiB. PNSD + PISD buffers are about 528 KiB, so a Lofi-12 overlap is likely (inferred).

**Flash driver in the donors (read in 8bit 2.0.67; the driver code is identical in all five donors after masking
addresses).** Offsets from `put_address` (8bit `0xC051E3B8`, XFM `0xC102E358`, Lofi `0xC1F28578`, Mega
`0xC1FFBED8`, Ambient `0xC1680098`): erase worker +0x14, program worker +0x1A8, task loop +0x47C, program request
+0x6D0, erase request +0x7A8, read request +0x890, write_register +0x970. 8bit 3.0.76's `0xC0525B88` / `C0525C60`
/ `C0525D48` are 2.0.67's `0xC051EA88` / `C051EB60` / `C051EC48`.
- Requests post a mailbox message. Synchronous ones (id -1) poll a flag at driver+28 that the task clears;
  asynchronous ones return at once, and the task later calls the listener (driver+16, vtable slot 3), which clears
  the id bit in a flags word and resumes the engine paused for the save when it reaches 0.
- Lofi-12, Mega and Ambient spin in `while (busy())` after an asynchronous save (Lofi `0xC1F27988`, Mega
  `0xC1FEFB74`, Ambient `0xC16693E8`). So a stub of the request functions (the plan's first idea) would hang them;
  `sterilise_liven.py` instead sends both workers down their own zero-length exit, and the task completes each job
  as usual.
- Start-up flash protection: function register bit 1 (0x48 read, 0x42 write) and status register
  `(SR & 0xCF) | 0x0C` (WRSR), written through write_register only when they differ. Bass&Beats sets the same values
  (`0xC1409E28`, `0xC1409F48`-`0xC1409F50`), so a donor on a Bass&Beats writes nothing there (inferred).
- SPI1 (`0x01F0E000`) is built once per image, by the SPI open getter; no other flash command path was found.

**P4 splash string.** `L.BNB` (`0xC14ACFA8`) has one code reference (`0xC13C2674`), passed to the show-text routine
`0xC1404304` at the top of a start-up function: the power-on splash (inferred, by analogy with 8bit's `LVN.8`).

### H.1 Cross-flash feasibility: flash paths and blank storage (2026-12-07)

Two questions for a general host/donor tool that relocates a donor's flash addresses into a per-host window
(erased at first boot) and serves reads outside it as erased flash.

**Is `FlashMemoryDriver` the only path to the flash? Yes, in all six (read).**
- SPI1's base `0x01F0E000` is built at one site per image (a getter); SPI0 and MMC/SD bases are never built.
- The SPI open requests EDMA channels 18/19 (SPI1 RX/TX) and their callbacks (XFM `0xC103D1F0`-`0xC103D256`), so
  bytes move by DMA, but command and address bytes come from the flash driver's command buffer.
- The SPI1 device object has exactly three code references, all in one start-up routine: construct (then passed to
  the flash driver constructor), clock rate (16 or 32 MHz), open (instance 1).

| App | SPI1 object | References | Flash driver constructor (caller) |
|---|---|---|---|
| XFM 3.0.46 | `0xC0FDB894` | `0xC10555B0`, `0xC1055650`, `0xC1055838` | `0xC102E9B4` (`0xC10555F8`) |
| 8bit 3.0.76 | `0xC04E45D4` | `0xC05535F0`, `0xC0553690`, `0xC0553878` | `0xC0525B14` (`0xC0553638`) |
| Lofi-12 2.1.65 | `0xC1ED360C` | `0xC1F50C90`, `0xC1F50D30`, `0xC1F50F18` | `0xC1F28BD4` (`0xC1F50CD8`) |
| Mega 1.1.37 | `0xC1FA4F30` | `0xC2023730`, `0xC20237D0`, `0xC20239B8` | `0xC1FFC534` (`0xC2023778`) |
| Ambient 1.5.45 | `0xC162C894` | `0xC16A5DD0`, `0xC16A5E70`, `0xC16A6058` | `0xC16806F4` (`0xC16A5E18`) |
| Bass&Beats 1.1.27 | `0xC137C994` | `0xC1409D30`, `0xC1409DD0`, `0xC1409FB8` | `0xC13DB068` (`0xC1409D78`) |

- The driver task loop (XFM `0xC102E7D4`, Bass&Beats `0xC13DAEC4`) has four message kinds: 1 read, 2 erase,
  3 program, 4 exit. Each worker calls `put_address` per chunk (Bass&Beats workers `0xC13DA9E0`, `0xC13DAB80`,
  `0xC13DACEC`; `put_address` `0xC13DA9CC`). No chip erase or other addressless write. The only other flash commands
  are the status/function register reads and writes (XFM `0xC102E20C`, write_register).
- The erase worker (XFM `0xC102E36C`-`0xC102E4E8`) picks per step the largest erase that fits the alignment and the
  remaining length: `0xD8` 64 KiB, `0x52` 32 KiB, `0x20` 4 KiB. A relocation window therefore needs 64 KiB-aligned
  ends, and a guard must test the erased sector/block, not the requested address (Lofi-12 erases from `0x381040`).
- Not excluded: code reaching the SPI object through the driver's fields from outside the driver (none seen); the
  bootloader (in no file).
- Bass&Beats request entry points: program `0xC13DB100`, erase `0xC13DB1E0`, read `0xC13DB2E0` (offsets from
  `put_address` differ from the donors').

**What the apps do with erased or foreign storage (read by a delegated pass; XFM `PREF` exit and the Lofi-12 boot
write spot-checked).**
- Boot shape (all six): one load-all routine issues asynchronous reads of whole regions into fixed RAM buffers
  (one id bit each), the boot code spins until the flags word is 0, then parses from RAM. The completion callback
  only invalidates the cache and clears the bit. XFM: boot `0xC102124C`, load-all `0xC102D340` (`0x640000` 4 KiB,
  `0x641000` 32 × 4 KiB, `0x661000` 128 × 16 KiB); Bass&Beats load-all `0xC13C5200` (`0xFFF000`, `0xE57000`,
  `0xA56000`, `0xE77000`, `0xE7F000`).
- `PREF` (all six; XFM `0xC100DACC`): tag at +4, then count at +8 must be > 0 (signed, so `0xFFFFFFFF` is "none",
  `0xC100DB50`); 8-byte entries (tag, value) are stored raw through setters, no clamp, no checksum, no version.
  Mismatch → return (`0xC100DB48` → `0xC100EEE4`), start-up defaults kept.
- Tagged records: a failed tag builds a default record in RAM and nothing is written. XFM `FMBC` (old `FMBK`
  converted) voices, `LMTR` patterns; 8bit `L8WD`, `L8PM`, `LVSQ`; Lofi-12 / Mega / Ambient `LMTR` (Mega also
  `FMBC`); Bass&Beats `LBBS` patterns, `WTBC`, `DKBC`. Slot accessors re-check the tag on first use.
- **Lofi-12 and Mega write flash at boot** when their sample header is erased (any name byte ≥ 0x80 is invalid):
  default names are written back, 64 bytes at `0x381000` / `0x6A1000` (Lofi-12 `0xC1F13134` → `0xC1F27C98`: erase
  `0xC1F28D20`, program `0xC1F28C48`, synchronous), then the descriptors are reset or clamped (lengths ≤ 48000 /
  ≤ 96000) and the 6144-byte block rewritten (Lofi-12 `0xC1F278D4`, then a busy spin at `0xC1F27988`; Mega
  `0xC1FE7410` / `0xC1FE7434`).
- Sample flash and RAM addresses are computed from the slot index, never from stored fields (Lofi-12, Ambient).
- **Foreign data is not safe.** Tags are shared: `PREF` (all six), `LMTR` (XFM, Lofi-12, Mega, Ambient), `FMBC`
  (XFM, Mega); after the tag passes, counts and sub-record lengths are trusted.
- **Bass&Beats as donor:** the start-up PNSD/PISD loader's return is ignored (`0xC13EF238`), so without a `pmtd` at
  its `0x1C0000` it parses heap buffers the loader never filled (`0xC13EF29C`, `0xC13EF350`).
- Verdict: an erased window boots XFM, 8bit, Ambient and Bass&Beats on defaults with no write; Lofi-12 and Mega
  boot after writing their sample header into their own (relocated) region. With writes refused, the guard must
  still complete the job (as `sterilise_liven.py` does), or the busy spin hangs; the repair then repeats in RAM on
  each boot. Reads outside the window must return erased flash, never host data.
- Not determined: Ambient's boot use of `0x481000` (getter `0xC16A33C4`) and the sample table at `0x682008`;
  callees of 8bit `0xC04F3B84`; Bass&Beats' `0xA56000` name table; whether name rendering copes with `0xFF` bytes.
- 8bit 2.0.67 (the 8bit donor release, since 3.0.76 bundles a PRESET image) was disassembled for this check
  (`work/other/liven/LIVEN_8SYSTEM_2_0_67.dis`, `.fm.json`): same driver layout as 3.0.76 (`put_address`
  `0xC051E3B8`, constructor `0xC051EA14` called from `0xC0548618`), SPI1 object `0xC04E3354` with three start-up
  references (`0xC05485D0`, `0xC0548670`, `0xC0548858`), SPI1 base built once (`0xC0555834`). 3.0.76 has one more
  driver entry (`0xC0525F80`, called from `0xC04EF0B4`, `0xC04F0048`) that 2.0.67 lacks; not read.

### H.2 Full-backup coverage and host/donor pairs (2026-12-07, read)

Each app's export of its "whole store" backup kind reads one contiguous flash range: a fixed base, and a length
from the kind-length function (a jump table; the constant is set in the branch delay slots). Other kinds have
computed lengths (single-item exports) and were not followed.

| App | Export read (kind) | Kind-length function | Range | Size |
|---|---|---|---|---|
| 8bit 2.0.67 | `0xC0521348` (4) | `0xC05395C0` (table `0xC0571D74`) | `0x640000`-`0x771000` | `0x131000` |
| XFM 3.0.46 | `0xC1035C68` (3) | `0xC1046970` (table `0xC10D0DAC`) | `0x640000`-`0x861000` | `0x221000` |
| Bass&Beats 1.1.27 | `0xC13E3494` (6) | `0xC13F8BEC` (table `0xC14AFC10`) | `0xA56000`-`0x1000000` | `0x5AA000` |
| Lofi-12 2.1.65 | `0xC1F2DDCC` (1; base built by `set` bit 21) | `0xC1F3EC74` (table `0xC1FA4AA0`) | `0x200000`-`0x1000000` | `0xE00000` |
| Mega 1.1.37 | `0xC2001EAC` (3) | `0xC200BB74` (table `0xC2052D7C`) | `0x280000`-`0x1000000` | `0xD80000` |
| Ambient 1.5.45 | `0xC167BF00` (kind from `0xC167BA00`) | `0xC1697AE8` (table `0xC173E368`, kinds 1-6) | `0x280000`-`0x1000000` (kind 6) | `0xD80000` |

- Ambient's base follows BackupHandler +24 (1 → `0x481000`, 2 → `0x682000`, else `0x280000`); lengths are kind 1
  `0x201000`, kind 3 `0x97E000`, kind 6 `0xD80000`, kind 5 computed, kinds 2 and 4 zero. Kind 3 is the NOISE
  sample area `0x682000`-`0x1000000`: Sonicware's published NOISE backup is kind 3, `0x97E000` bytes, plain CRC-32
  (H.3). Pairing kind 1 with `0x280000` (settings + patterns, to `0x481000`) is inferred from the size.
- In every app the full-backup range equals the app's storage footprint in C.6.1 (base to highest address used),
  so one number serves as both what a host can restore and what a donor needs. Everything below the base
  (system image, bootloader, PRESET slot and body) is restored by no backup.

**Pairs.** A donor can save on a host when its footprint, rounded up to 64 KiB, fits in the host's restorable
range trimmed to 64 KiB boundaries, with the translation a multiple of 64 KiB (so erase blocks map to erase
blocks). Capacities: 8bit `0x130000`, XFM `0x220000`, Bass&Beats `0x5A0000` (from `0xA60000`), Lofi-12
`0xE00000`, Mega and Ambient `0xD80000`. Donor needs: 8bit `0x140000`, XFM `0x230000`, Bass&Beats `0x5B0000`,
Lofi-12 `0xE00000`, Mega and Ambient `0xD80000`.

| Host ↓ / donor → | 8bit | XFM | Bass&Beats | Lofi-12 | Mega | Ambient |
|---|---|---|---|---|---|---|
| 8bit | - | read-only | read-only | read-only | read-only | read-only |
| XFM | writable | - | read-only | read-only | read-only | read-only |
| Bass&Beats | writable | writable | - | read-only | read-only | read-only |
| Lofi-12 | writable | writable | writable* | - | writable | writable |
| Mega | writable | writable | writable* | read-only | - | writable |
| Ambient | writable | writable | writable* | read-only | writable | - |

\* Bass&Beats as donor also needs its start-up PRESET load fixed (H.1): its `0x1C0000` lies outside its footprint,
so under the guard it reads as erased.

- **The window holds host data until something erases it.** Since tags are shared (H.1), the donor must not see
  it: the patch has to serve the window as erased until the window has been erased once (for example a marker
  sector checked at start-up, and an erase of the whole window before the first write). Erasing 13-14 MiB in
  64 KiB blocks is a few hundred block erases; the time was not measured.
- Read-only pairs still boot: reads are served as erased and writes complete without touching flash.

### H.2.1 Code space for a relocation patch (2026-12-07, read)

On a foreign host the *host's* bootloader loads the donor image, and no Liven bootloader is in any file; only a
Bass&Beats is at hand to test one. A patch that appends a section (as `patch_builder.py` does on the SmplTrek) or
grows one therefore depends on how every host's bootloader treats an extra section. A patch that changes bytes
inside the existing sections needs nothing beyond what any cross-flash already needs.
- **No dead code.** Splitting each `.text` at its padding gaps and taking every direct branch/call/`addkpc`
  target, every `mvk`/`mvkh` constant and every aligned word of every loaded section as a reference leaves no
  unreferenced block in XFM, 8bit 2.0.67, Lofi-12 or Mega, and one 64-byte block in Ambient (`0xC16BDCE0`) and
  Bass&Beats (`0xC1424880`).
- **Padding is fragmented:** XFM has 14,816 bytes of inter-function padding in 785 holes of at most 32 bytes.
- **Candidate: the donor's PRESET restore routine.** It is reached only from factory reset (one caller each) and
  is the routine that must not run on a foreign host anyway (H). Keeping an immediate return at its entry frees
  its body:

| Donor | Routine | Usable (to the next function's entry) | Caller |
|---|---|---|---|
| XFM 3.0.46 | `0xC102D9CC` | 1800 bytes (to `0xC102E0D4`) | `0xC1070B88` |
| 8bit 2.0.67 | `0xC051AE6C` | 1812 bytes (to `0xC051B580`) | `0xC0560668` |
| Lofi-12 2.1.65 | `0xC1F27EA0` | 1108 bytes (to `0xC1F282F4`) | `0xC1F65308` |
| Mega 1.1.37 | `0xC1FF0160` | 1780 bytes (to `0xC1FF0854`) | `0xC203AFE8` |
| Ambient 1.5.45 | `0xC166A14C` | 692 bytes (to `0xC166A400`) | `0xC16B9D48` |
| Bass&Beats 1.1.27 | `0xC13C61F4` | 1532 bytes (to `0xC13C67F0`) | `0xC1420368` |

- **Where to hook: the three request functions, not `put_address`.** `put_address` runs per chunk inside a
  worker and cannot make it skip. Every worker instead exits cleanly on a zero length (XFM erase `0xC102E36C` →
  `0xC102E374`, program `0xC102E504` → `0xC102E518`, read `0xC102E688` → `0xC102E698`), the exit
  `sterilise_liven.py` already uses, after which the task completes the job and calls the listener as usual. So a
  shared routine entered from the program, erase and read requests can translate the offset into the window, and
  for an access outside the window (or before the window has been erased once) fill a read buffer with `0xFF`
  and pass length 0. Asynchronous callers then see an ordinary completion, so the busy spins (H) still end.
- Not settled: the routine's size (not written; a translate, a range test, a fill and the marker test are
  probably well under Ambient's 692 bytes); the restore routine's return value on the "no image" path, which the
  stub must reproduce; whether the request functions' first execute packets can host the branch without moving
  live instructions.

### H.3 Sonicware's content files and web tools (2026-12-07)

Read from the downloads in `firmware/other/downloads/` (gitignored; Sonicware's own files, not redistributed).
All use the backup protocol (category `0x60`: begin kind + length, 210-byte data chunks, end CRC) with the
product's device byte. Every file's framing and length check out (`dlscan.py`, session scratch).

| Download | Files | Device, kind | Record | CRC seed |
|---|---|---|---|---|
| 8bit v3 preset drum sounds | 29 | 2, kind 1 | `L8PM`, 0xAC bytes (sub-record `PTNM`) | kind constant `0xA9D34B2B` |
| XFM analog waveform pack | 50 | 3, kind 4 | `FMTC`, 0xBC/0xC0 bytes (sub-record `FMNM`) | 0 (plain CRC-32) |
| Bass&Beats preset wavetables | 64 | 4, kind 7 | `WSQT`, 0x10008 bytes | 0 |
| Lofi-12 preset samples / drum kits | 80 / 8 | 7, kind 2 | 48-byte descriptor + 96000 bytes | 0 |
| Mega PCM preset samples | 64 | 11, kind 5 | 48-byte descriptor + 96000 bytes | 0 |

- **Ambient NOISE backup** (Sonicware's download, `ambient0-noise-backup/Noise_backup.syx`; a whole NOISE-area
  backup, presumably exported from a unit by Sonicware): device 13, kind 3, length `0x97E000`, 47,397 data
  messages, CRC-32 with seed 0, so this backup kind carries no kind constant. The file starts with the
  unterminated tail of an earlier message (`F0 ... 60 02 7F 7F 7F`) running straight into the begin message, so
  Sonicware's published file carries a capture artefact; a parser must resynchronise on `F0` (whether the unit's
  import tolerates it was not read). Layout of `0x682000`:
  - `+0x000`: 16-byte entries, name (4 characters, padded to 8), u32 `0x7D000` (512000, the slot size), u32
    `0xFA00` or 0; nine entries (eight blank names, one named `N1.09`).
  - `+0x090`-`+0x7FF`: the rest of the 2 KiB block holds what look like RAM leftovers (`0xC16x`/`0xC17x`
    pointers, a second copy of the table at `+0x580`, `0x682000` itself at `+0x7A4`): the header is written from
    a RAM buffer larger than the table (inferred).
  - `+0x2000`: 16 slots of 512000 bytes with data, the rest erased (data ends at `+0x7D2000`).
- The two converter pages (Bass&Beats wavetable, Ambient NOISE sample) build files the same way and end with
  `calcCRC32(data, 0)`: content imports use a plain CRC-32; backups (and 8bit kind 1) start from the kind
  constant's CRC. Bass&Beats wavetable = kind 7, 128 frames × 512 samples log-compressed to 8 bits (64 KiB);
  Ambient NOISE = kind 2, device 13, resampled to 32 kHz stereo, name 4 characters in `X.X.X.X` form.
- Descriptor fields match the validators in H.1: +8 is 48000 (`0xBB80`) in Lofi-12 files and 96000 (`0x17700`) in
  Mega files, +12 is 1 or 2.
- The Ambient pattern-transfer page holds no pattern data: it fetches 64 `.syx` files from sonicware.co.jp
  (`/DL/LIVEN_Ambient/Sounds/Preset_Patterns_1_5/BANK1-4/`) and sends them one message at a time with a
  user-selectable gap, 100 ms by default.
- 64 Bass&Beats preset wavetables of 64 KiB is 4 MiB; if the PRESET image's `PWTD` partition holds them, its body
  runs from `0x1C0000` past `0x5C0000` (inferred, not read).
- For the cross-flash tool: on a writable pair, a donor's factory content can be loaded through the donor's own
  import from these files, so the tool needs to ship no Sonicware content. Covered: 8bit drum sounds, Bass&Beats
  wavetables, Mega samples, Ambient patterns (from the page's URLs) and Ambient's NOISE area (the NOISE backup, a
  whole-area restore); Lofi-12's packs exist but Lofi-12 is read-only on every host (H.2). Not covered: XFM
  factory voices (the pack is extra content), patterns of every product except Ambient.

## Open

- Which multiplexer channel each knob is on, and the converter part (C.3).
- Role of the GPIO bank 8 interrupt pin (B.2) and of the second INTMUX writer.
- Flash: contents of each region in C.6.1 (only extents were read), the Bass&Beats regions below `0xE57000`, the
  flash extent of the Lofi-12 and Mega sample areas, and the actual parts fitted (a board photo or a JEDEC ID read);
  settings (`PREF`) record layout; meaning of the per-kind constants.
- The absolute sample rate rests on an assumed 24.576 MHz clock.
- The CPU clock: UART0 is given divisor 192 for 31250 baud, so its clock is 96 MHz and the CPU probably runs at 192 MHz
  (UART0 is on PLL0_SYSCLK2 = CPU / 2, if the boot loader leaves the usual divider). No PLL write is in any app.
- The segment font was not located.
- `CN.LP` / `LOOP` / `SCHM` feature meaning.

## Tool notes

- `hw_inventory.py` lists two "unknown" peripherals, `0x01B77000+0x400` and `0x01E84000+0x800`: they are the
  integers 28,800,000 and 32,000,000 built in code (8bit `0xC0565EEC`, `0xC0553680`), not addresses.
- `region_diff.py` and `codec_map.py` are fixed to SmplTrek / Lofi-12 XT / CyDrums, so Liven comparisons used
  `func_match` plus the simulation harnesses here.
- `func_match.py --symbols` raises `KeyError: 'prefix'` for symbol entries without a `prefix` field.
- `init_data.py --tasks` reports a false Task record in Bass&Beats (`0xC14AE708`, priority -1052068944).
- `string_refs.Image.data_words` scans loaded sections only, so values that live in copy-table data (Hwi module
  state, task objects) need `init_data`.
- `mmtd2elf.py`'s help names only .zip/.bin inputs; .syx works.

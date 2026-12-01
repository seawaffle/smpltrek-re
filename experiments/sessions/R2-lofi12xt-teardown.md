# Report R2: an opened Lofi-12 XT, board photographs and flash-read notes (external report, read 2026-12-01)

> **Not one of this repository's sessions.** This is another person's published work on their own Lofi-12 XT:
> https://git.dejvino.cz/dejvino/lofi-12xt-firmware (author Dejvino, MIT licence; read at commit `1eb6ba6`,
> its documents dated 2026-09-26 to 2026-09-30). The unit here is not opened, so these are the only photographs of a board of this
> family that the repository can cite by source. Three evidence grades are kept apart below: **photograph** (the published photo was
> read here), **reported** (the author's text, resting on flash reads that are not published and cannot be
> re-checked here), and **checked here** (re-run against the files in `firmware/`).

Nothing from that repository is copied here: no photographs, no code. The photographs are referred to by their
path in it.

## Unit

A Lofi-12 XT running SYSTEM 1.5.205 (the author's string comparison of the flash read against the 1.5.205 update
file). **The BOOT, MCU and PRESET versions are not stated.** The author read both SPI flashes with an external
programmer (CH341a, SOIC-8 clip) and keeps the reads private.

## Photographs (read here, 2026-12-01)

`docs/photos/core-module-top.jpg`, the CPU module, one side:

| Reference | Marking | Note |
|---|---|---|
| IC200 | `TMS320 C6748EZWT`, `13CP99W`, `GI 375`, `527 ZWT` | the DSP: a C6748, in the ZWT package |
| (above IC200) | `EtronTech EM68C16CWQG-25H`, `B07DY15MSYA0051`, `E000000065166` | the DDR2 memory. The author gives it as 1 Gbit, which fits the 128 MiB the app maps as cacheable DDR |
| (left of IC200) | crystal marked `24.000` | fits the 24 MHz input the clock tree was decoded with |
| IC300, IC301 | SOIC-8, each under a small paper label in this photo | the two SPI flashes |
| IC201 | small 5 or 6 pin part marked `D0Y8H` | not identified |
| CN200A, CN201A, CN203A | board-to-board connectors | no 2x7 pad field (CN202, HW-4) is on this side |

`docs/photos/ic300-ic301-closeup.jpg`, the flashes with the labels removed: both read `MXIC MX 25L12833F M2I-10G`
(lot lines `5H297400` and `5H333800`, both `L212960`). So on this unit the flash is the **MX25L12833F**.

`docs/photos/uart-zoom.jpg`, the main board: `405-VTOR-3849B`, `28-AUG-2023`, rail labels `A+7.5V` and `A-7.5V`, and a
silkscreen table for a 32-pin connector to the CPU module. As printed, pin 1 top right, odd pins in the right column:

| Even pin | Odd pin |
|---|---|
| 2 `SYNC_OUT` | 1 `SYNC_IN` |
| 4 `MIDI_RX` | 3 `MIDI_TX` |
| 6 `OLED_DC` | 5 `DGND` |
| 8 `SPI0_MOSI` | 7 `SPI0_/CS3` |
| 10 `DGND` | 9 `SPI0_SCK` |
| 12 `TP1` | 11 `UART_TX1` |
| 14 `UART_RX1` | 13 `TP2` |
| 16 `SPI1_/CS0` | 15 `DGND` (printed `DNGD`) |
| 18 `SPI1_MOSI` | 17 `SPI1_SCK` |
| 20 `VUSB` | 19 `OE` |
| 22 `DGND` | 21 `USB_DM` |
| 24 `DGND` | 23 `USB_DP` |
| 26 `SD_/EN` | 25 `SD_DET` |
| 28 `SD_DATA2` | 27 `SD_DATA3` |
| 30 `SD_DATA0` | 29 `SD_DATA1` |
| 32 `SD_CLK` | 31 `SD_CMD` |

The pin numbers are read from the printed 1, 2, 9, 10, 19, 20, 31, 32 beside the table, the rest counted. A second
table above it is cut off by the frame; `ON/OFF`, `P_CHK`, `P_KEY` and a label starting `BAT_` are legible in it.

## What the pin table means against the firmware (inference, made here)

- `SPI1_/CS0`, `SPI1_MOSI`, `SPI1_SCK` and `OLED_DC` are the display's lines: the firmware muxes SPI1 SCS0, CLK and
  SIMO0 with no SOMI, and drives GP2[11] as data/command (`docs/04-hardware-access.md` "OLED on SPI1").
- `UART_TX1` / `UART_RX1` are UART1, which the firmware uses for the panel MCU at 460800 baud. The author lists
  them as a candidate debug port; by the firmware they are the panel link, and the MCU is on this main board.
- `MIDI_RX` / `MIDI_TX` are UART0, `SYNC_IN` / `SYNC_OUT` the GPIO sync lines.
- `SD_DET` and `SD_/EN` fit the two GPIO lines of `sd_card_hw_init`: GP4[0], read as card detect (low = card), and
  GP4[1], driven low and never changed. An active-low enable held low is what the firmware does with GP4[1]. Which
  net is which pin is not traced, and what `SD_/EN` switches (card power, a buffer) is not known.
- `SPI0_MOSI`, `SPI0_SCK` and `SPI0_/CS3` leave the CPU module, and there is no MISO beside them, so something
  write-only on the main board sits on the flash's bus. The firmware muxes only SPI0 SCS0 and SCS1 (the flashes).
  `OE` is next to nothing in the table that explains it. Both are leads, not findings: candidates are the dormant
  48-channel frame engine (`UNKNOWNS.md` "LEDs") or a part the stock firmware never drives.
- `P_KEY`, `P_CHK`, `ON/OFF`, `BAT_...`: names for the power key, power check, hold and battery lines; not mapped to
  pins here.

## Reported (the author's text; not re-checked)

**Boards.** `405-VTOR-3852` (jacks, MIDI, USB), `405-VTOR-3849B` (main: SD slot, MCU, power), `405-VTOR-3853`
(jack sub-board, `2/JUN/2022`), and the unmarked CPU module with CN200A, CN201A, CN203A, CN203B. The panel MCU is
marked `ARTERY AT32F421K8T`. Flash VCC measures 3.3 V.

**Device 0 (IC300).** A TI AIS image at offset 0 with no CRC opcodes:

| | This Lofi-12 XT (reported) | SmplTrek BOOT 1.0.17 (A4 dump, `docs/05-bootloader.md`) |
|---|---|---|
| section loads | 10, `0xC7074630`..`0xC70B0598` | 11, `0xC7074628`..`0xC70AEA60` |
| largest section | `0xC7074800`, 0x33B00 bytes | |
| Jump & Close | at file 0x38660, entry `0xC70A28A0` | entry `0xC70A1160` |
| CRC-32 routine | `0xC70A0A60` | `0xC709F320` |
| container CRC fill constant | `0xC27C6282`, built in the checker | `0xF2970822` at `0xC709D1C4` |

So the bootloader on that unit is a different build from 1.0.17, linked in the same DDR area, with the same class
names (`SystemUpdater::update{Boot,Main,Preset,MCU,MCUBoot}Section`, `SystemVerify`, `BootLoader`) and the same
screens. Its version is not given. After the AIS image the author gives, roughly: erased to about 0x100000, data to
about 0x1EFFFF, erased to 0x4Fxxxx, data from 0x500000 to 0xFC7C17.

**Device 1 (IC301).** An `AILS` header and drum-pattern names at offset 0; 24 `RIFF/WAVE` files from 0x8007E0;
used almost to the end (0xFFFD7B).

**Entering the updater.** PAD held at power-on, as in report R1.

**Reading the flashes.** The author's `docs/flash-dumping.md` is a worked procedure: peel the labels, check the
programmer's signal level (the common black CH341a drives 5 V signals even in its 3.3 V position), hold the DSP in
reset when clipping in circuit, read each part twice and compare, never write during a backup.

## Checked here (2026-12-01, file only)

The author's container rule is "CRC-32 from 0 over the file with bytes 8..11 replaced by `0xC27C6282`". Run against
the three official Lofi-12 XT files in `firmware/lofi12` next to this repository's rule (zlib seed `8061B03E`, field
zeroed):

| File | Stored `+8` | Fill-constant form | Seeded form |
|---|---|---|---|
| 1.1.156 (1,595,605 bytes) | `F58AF539` | same | same |
| 1.2.179 (1,606,197 bytes) | `DFF0D8C2` | same | same |
| 1.5.205 (1,707,049 bytes) | `B17C0857` | same | same |

So `0xC27C6282` is the Lofi-12 XT counterpart of the SmplTrek bootloader's `0xF2970822`: the same rule in the
bootloader's own form. The author found the constant by solving for it per file and then in the bootloader's code.

Against the Lofi-12 XT app's own flash requests (static, `docs/01-platform-map.md` "Flash use by the app": headers
at 0x3FFE4 and 0x40000): a 1.5.205 SYSTEM image (1,707,001 bytes) written at 0x40000 ends at 0x1E0BF9, which fits
the reported "data to about 0x1EFFFF". The reported start "about 0x100000" does not fit 0x40000. The author's
figures are approximate and the read is not available, so this is left open.

Device 1 matches the SmplTrek layout: there the PDPT partition (an `AILS` header, then the preset drum patterns) is
at 0x01000000, device 1 offset 0, and the PISN sample partition at 0x01800000, device 1 offset 0x800000.

## What this adds

- **Photograph, one Lofi-12 XT:** the DSP is a C6748 (ZWT), the flashes are MX25L12833F, the DDR2 is an EtronTech
  EM68C16CWQG-25H, the crystal is 24.000 MHz (claim HW-76; notes on HW-1, HW-54, INT-12).
- **Photograph plus inference:** names for the CPU-module connector's lines, with `SD_/EN` as the likely role of
  GP4[1], and two lines (`SPI0_/CS3`, `OE`) the stock firmware does not explain.
- **Reported:** a second SD-era bootloader build exists on a Lofi-12 XT, with its own fill constant, which this
  repository's file-level seed already agreed with; a Lofi-12 XT's device 1 starts like a SmplTrek's.
- **Reported:** a tested way to read both flashes with an external programmer, which is also the only recovery
  path for a unit whose boot area is lost.

## Not established

- The BOOT, MCU and PRESET versions of that unit, and so whether its bootloader is the BOOT 1.0.2 of report R1.
- The flash headers on a Lofi-12 XT (the words at 0x3FFE4 and 0x40000 of device 0), the exact extents, and what
  the data from 0x500000 is (the Lofi-12 XT app never reads a `pmtd` header).
- The other side of the CPU module (CN202, CN203B), the codec and display-controller markings, the audio clock.
- Continuity for any line in the pin table. The author has not traced it either.
- Whether a SmplTrek or CyDrums board carries the same parts and the same board revision.

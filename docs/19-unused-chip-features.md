# Parts of the DSP chip the stock firmware does not use

Written 2026-11-30. Scope: the SmplTrek family (SmplTrek, Lofi-12 XT, CyDrums) and the unit's bootloader, BOOT
1.0.17. Evidence is static reading of the images plus runs in the emulator; nothing here was run on a unit. Each
block's existence is shown from TI's manuals, not from the firmware.

The chip is a C6746 or a C6748 (INT-16; which of the two is fitted is not known, `UNKNOWNS.md`). The manuals at
hand describe the C6748. Blocks the C6746 does not have are marked; that column comes from the table in
`analysis/hw_inventory.py`, which was made from the two data sheets' memory maps (SPRS591F for the C6746, not
re-read for this page).

## Manuals cited

| Short name | Document |
|---|---|
| DS | SPRS590G, *TMS320C6748 Fixed- and Floating-Point DSP* (data sheet). Table 3-4, "C6748 Top Level Memory Map", gives every block's address range |
| TRM | SPRUH79C, *TMS320C6748 DSP Technical Reference Manual*. Tables 8-1 and 8-2 list each block's power module (LPSC) and its state after reset |
| MEGA | SPRUFK5A, *TMS320C674x DSP Megamodule Reference Guide* |
| CPU | SPRUFE8B, *TMS320C674x DSP CPU and Instruction Set Reference Guide* |

## Method and its limits

Three checks, all of which a block must pass to be listed as unused:

1. **No code constant.** `analysis/hw_inventory.py --unused` lists the blocks of the memory map whose addresses no
   MVK/MVKH pair in the image builds. Run on all 13 releases (SmplTrek 1.0.65 to 3.2.174, Lofi-12 XT 1.1.156 to
   1.5.205, CyDrums 1.1.84 and 2.0.97 beta) and on the bootloader's disassembly: the same blocks are missing from
   every one.
2. **No access in an emulated start-up.** SmplTrek 3.2.174 (1.33 x 10^9 cycles, 3.6 s of guest time, to the
   sequencer), Lofi-12 XT 1.5.205 (0.24 x 10^9, 0.65 s) and CyDrums 1.1.84 (0.22 x 10^9, 0.6 s) were started in the
   emulator with a register capture over every range below. No access was captured, and no run stopped: the
   emulator faults on an access to a block it does not model.
3. **Power module left off.** After the SmplTrek start-up the modules in the Enable state are PSC0 0, 1, 4, 5, 9
   (EDMA3_0 CC and TC0, SPI0, MMC/SD0, UART0) and PSC1 3, 6, 7, 10, 12 (GPIO, DDR2, McASP0, SPI1, UART1), besides
   the ones the TRM lists as enabled at reset. USB0 (PSC1 1) is enabled later in the start-up, cable or not (3.6 s in; corrected 2026-12-04, see
   `01-platform-map.md`, "USB": this line used to say "when a cable is attached", which no run showed). Lofi-12 XT
   and CyDrums gave the same list, CyDrums without UART0 in its shorter run. The emulator starts each module in
   the TRM's reset state except DDR2 and GPIO, which the bootloader is assumed to have enabled.

Limits:

- Check 1 misses an address reached another way. The method shows this itself: no code constant addresses the
  McASP0 data port (`0x01D02000`), yet the emulated start-up writes that address into two DMA parameter sets
  (`docs/stock-register-writes/mcasp-edma.csv`, PaRAM0.SRC and PaRAM65.SRC). So the data port is used, and it is
  not in the tables below. That is why checks 2 and 3 are required as well.
- Check 2 covers start-up and an idle sequencer, not every menu, USB mode or the factory test mode.
- Whether an unused block works on these units is not known. Nothing has ever exercised one here.
- "Needs pins" means the block is only useful through package pins, and the board's wiring is not known (the unit
  has not been opened). It is a statement about the block, not about this board.

Reproduce:

```sh
python3 -B analysis/hw_inventory.py "firmware/smpltrek/SmplTrek v3.2.174.zip" --unused
python3 -B analysis/hw_inventory.py firmware/lofi12/Lofi-12XT_v1.5.205.zip --unused
python3 -B analysis/hw_inventory.py firmware/cydrums/CyDrums_v1.1.84.zip --unused
```

The emulated check uses `CPU.capture_start(ranges)` and `CPU.psc_modules()` on `emulator/stock.py`'s `Stock`
after `run(1_800_000_000)`, for the three images and their profiles.

## Unused blocks that need no pins

These work inside the chip, so the board's wiring does not decide whether they can be used.

| Block | Address (DS Table 3-4) | Described in | Power module, reset state (TRM 8-1, 8-2) | On a C6746 |
|---|---|---|---|---|
| PRU subsystem: two 32-bit cores, each with 4 KB of program RAM and 512 bytes of data RAM, and their own interrupt controller | `0x01C30000-0x01C3FFFF` (DS section on the PRUSS; TRM 12.8.1 "PRUSS Memory Map") | TRM chapter 12 | PSC0 13, SwRstDisable | yes |
| Memory protection unit 2: read, write and execute permissions on ranges of DDR, with a fault interrupt | `0x01E15000-0x01E15FFF` | TRM chapter 5 (Table 5-1: MPU2 covers `0xC0000000-0xDFFFFFFF`) | none listed | yes |
| Memory protection unit 1: the same for the 128 KB shared RAM | `0x01E14000-0x01E14FFF` | TRM chapter 5 (Table 5-1) | none listed | yes |
| Megamodule memory protection: page permissions for L1P, L1D and L2 | `0x0184A000-0x0184AFFF` (inside "DSP Memory", `0x01840000-0x0184FFFF`) | MEGA chapter 8; registers in MEGA 2.9.2 (`L1PMPPA0` at `0x0184A600`) | part of the DSP | yes |
| Power-down controller | `0x01810000-0x01810FFF` ("DSP Powerdown") | MEGA chapter 9 (`PDCCMD`) | part of the DSP | yes |
| Internal DMA (IDMA) and the rest of the "DSP EMC" block | `0x01820000-0x0182FFFF` | MEGA chapter 5 | part of the DSP | yes |
| McASP0 audio FIFO | `0x01D01000-0x01D01FFF` ("McASP 0 AFIFO Ctrl") | TRM chapter 23 (Figure 23-28, `AFIFOREV`, `WFIFOCTL`) | PSC1 7, with McASP0 (enabled by stock; the FIFO's registers are never written) | yes |
| Second DMA controller: EDMA3_1 CC and its transfer controller TC2 | `0x01E30000-0x01E37FFF`, `0x01E38000-0x01E383FF` | TRM chapter 16 | PSC1 0 and 21, SwRstDisable | yes |
| Second transfer controller of the first DMA controller (EDMA3_0 TC1) | `0x01C08400-0x01C087FF` | TRM chapter 16 | PSC0 2, SwRstDisable | yes |
| Timer64P3 | `0x01F0D000-0x01F0DFFF` | TRM chapter 29 | none listed | yes |
| Timer64P2 | `0x01F0C000-0x01F0CFFF` | TRM chapter 29 | none listed | yes |
| eCAP0, eCAP1, eCAP2: capture units that also run as 32-bit counters (APWM mode) | `0x01F06000-0x01F08FFF` | TRM chapter 14 (14.2.1) | PSC1 20, SwRstDisable | yes |
| eHRPWM0, eHRPWM1 time bases (their outputs need pins) | `0x01F00000-0x01F03FFF` | TRM chapter 15 | PSC1 17, SwRstDisable | yes |

Notes:

- **Timer64P2 and P3.** Their base addresses are in the initialised data of every image, in SYS/BIOS's timer
  table, which lists all four timers whether used or not (INT-17). No code constant and no emulated access
  touches either. Timer64P0 is the 1 ms tick; Timer64P1 is used while USB audio streams (`emulator/README.md`).
  Neither firmware uses Timer64P1's watchdog mode (TRM 29.1.6).
- **MPU2 and the megamodule protection** are what would let a firmware keep one piece of code from writing over
  another. The CPU side of that, supervisor and user modes, is CPU chapter 8; whether stock ever leaves supervisor
  mode was not examined.

## Unused blocks that need pins

| Block | Address (DS Table 3-4) | Described in | Power module, reset state | On a C6746 |
|---|---|---|---|---|
| Real-time clock | `0x01C23000-0x01C23FFF` | TRM chapter 26. It needs its own 32 kHz clock on `RTC_XI` and its own supply `RTC_CVDD` (TRM 26.2.1, 26.2.3; DS terminal table) | none listed | yes |
| McBSP0, McBSP1 (serial audio ports) and their FIFOs | `0x01D10000-0x01D11FFF`, FIFO data `0x01F10000-0x01F11FFF` | TRM chapter 24 | PSC1 14 and 15, SwRstDisable | yes |
| Second SD/MMC controller (MMCSD1) | `0x01E1B000-0x01E1BFFF` | TRM chapter 25 | PSC1 18, SwRstDisable | yes |
| Ethernet MAC and MDIO | `0x01E20000-0x01E24FFF` | TRM chapter 17 | PSC1 5, SwRstDisable | yes |
| Host port interface (HPI) | `0x01E10000-0x01E10FFF` ("UHPI") | TRM chapter 20 | PSC1 4, SwRstDisable | yes |
| Universal parallel port (uPP) | `0x01E16000-0x01E16FFF` | TRM chapter 31 | PSC1 19, SwRstDisable | yes |
| Video port (VPIF) | `0x01E17000-0x01E17FFF` | TRM chapter 34 | PSC1 9, SwRstDisable | yes |
| External memory interface (EMIFA) | control `0x68000000-0x68007FFF` | TRM chapter 18 | PSC0 3, SwRstDisable | yes |
| LCD controller | `0x01E13000-0x01E13FFF` | TRM chapter 22 | PSC1 16, SwRstDisable | no |
| SATA | `0x01E18000-0x01E19FFF` | TRM chapter 27 | PSC1 8, SwRstDisable | no |
| USB 1.1 host (USB1, OHCI) | `0x01E25000-0x01E25FFF` | TRM chapter 32 | PSC1 2, SwRstDisable | no |

EMIFA: nothing configures it, and nothing is fitted on its chip select 0 (stores there are dropped on the unit:
`emulator/README.md`, "Bench results applied").

## Addressed by driver code, never set up

| Block | Address | What the images hold | Why it counts as unused |
|---|---|---|---|
| I2C1 | `0x01E28000-0x01E28FFF` (TRM chapter 21; PSC1 11) | two code constants in each image, one in the bootloader | They are in the generic driver's instance tables; the I2C open has one caller, for instance 0 (`docs/01-platform-map.md`, "Other buses"). Its power module stays off and no access is captured |
| UART2 | `0x01D0D000-0x01D0DFFF` (TRM chapter 30; PSC1 13) | one code constant in each image | It is in the shared UART driver's base table; no set-up for it was found (`docs/04-hardware-access.md`). Its power module stays off and no access is captured |

## USB0 features left unused

USB0 itself is used (device mode). Two of its capabilities are not:

- **Host mode** (TRM chapter 33). No image has a caller for the linked host functions (HW-69).
- **High speed outside card-reader mode.** The composite audio and MIDI device runs at full speed in all three
  products; only card-reader mode enables high speed (`docs/stock-register-writes/`).

## Set up before the app starts, not touched by it

These are in use, but no app image addresses them: the boot ROM and the bootloader configure them
(`docs/04-hardware-access.md`, "State the bootloader leaves, and the clocks"; HW-73).

| Block | Address | Described in |
|---|---|---|
| PLL controller 0 and 1 | `0x01C11000-0x01C11FFF`, `0x01E1A000-0x01E1AFFF` | TRM chapter 7 |
| DDR2 memory controller | `0xB0000000-0xB0007FFF` | TRM chapter 13 |
| EDMA3_0 TC0 | `0x01C08000-0x01C083FF` | TRM chapter 16. Its power module is enabled by the app (PSC0 1); its registers are not addressed |

## Not settled

- **The 128 KB shared RAM** (`0x80000000-0x8001FFFF`, DS Table 3-4 "On-chip RAM"; PSC1 31, enabled at reset). No
  emulated start-up touches it. The images do build constants from `0x80000000` to `0x80000007`, which read as bit
  masks, not addresses, but that was not checked site by site.
- **Supervisor and user modes** (CPU chapter 8): not examined.
- **The DSP security and revision ID registers** (`0x01811000-0x01812FFF`): no code constant; not looked at
  further.
- **C6746 or C6748.** The three C6748-only blocks above exist only if the larger part is fitted.
- **The original ELZ_1, ELZ_1 play and MINIMAL** are outside this page. Their images do not address the PRU either
  (same scan, 2026-11-30); the ELZ_1 does use the LCD controller and eHRPWM1 (`docs/17-elz1.md`).

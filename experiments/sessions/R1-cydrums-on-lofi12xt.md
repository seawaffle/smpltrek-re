# Report R1: sterilised CyDrums 1.1.84 on a Lofi-12 XT (external report, run 2026-11-23)

> **Not one of this repository's sessions.** This is a report from another person's unit, filed as
> [GitHub issue 1](https://github.com/seawaffle/smpltrek-re/issues/1) on 2026-11-24. Everything under "Reported"
> is the reporter's account (operator report; no photographs, film or captures are recorded here). What was
> checked here is under "Checked here". **Recovery to official firmware had not been reported when this was
> written (2026-11-30).**

It is the first run in the "onto a Lofi-12 XT" direction, which until now was only checked offline.

## Checked here (2026-11-30, file only)

The reporter gives the build recipe and hashes. Rebuilt in memory from `firmware/cydrums/CyDrums_v1.1.84.zip`
with the repository's `sonicware_integrity` module:

| | Reported | Rebuilt here |
|---|---|---|
| Official `CyDrums.bin` | SHA-256 `e297d23e98b336d40d3e7445a3c98cf4434e9122824793833970cbba0b6e2155` | same |
| Entry `0xACBF8` → `26 06 ef a1`, family word 12, resealed with the `lofi12` seeds | 2,271,021 bytes, SHA-256 `69a3eec958b85696537d6dd7d454e51d0b8ad6118e5457878d99d44e9d5851f4` | same |
| Bytes that differ from the official file | 13: 0x8-0xB, 0x10, 0x38-0x3B, 0xACBF8-0xACBFB | same |
| The same patch with family word 5, `smpltrek` seeds | `da1b34acc92fbb80bb55ca6fde418ae00f708f96902e8883daa0bae6399f2f44`, session C5's image | same |

So the image is the one specified in `docs/01-platform-map.md`, "The same patch fits CyDrums 1.1.84", sealed for
a Lofi-12 XT instead of a SmplTrek. `check_sterilised_cydrums.py --target lofi12 --decode` prints PASS for it
(cmtd CRC `e9ade0a7`, mmtd CRC `c5016415`); the option was added for this report.

## Reported

**Unit.** Lofi-12 XT, SYSTEM INFO before the flash: BOOT 1.0.2, SYSTEM 1.5.205. MCU and PRESET versions not noted.

| Step | Reported result |
|---|---|
| BOOT MODE (PAD + power), SYSTEM UPDATE with the image | confirmation `SYSTEM: V1.5.205 -> V1.1.84`, one SYSTEM line |
| Install | completed |
| Normal boot, card with the image and the official `CyDrums` folder | CyDrums started, wavetable page shown, button presses registered |
| First card (4 GB card in an adapter) | after about 15 s the app dropped to "INSERT CARD". The card then mounted unreliably on a computer; its files still matched and CyDrums had written nothing. The reporter reads this as a card-detect contact fault |
| Second card (Kingston 8 GB, FAT32, MBR, same files) | stays mounted; pads play with sound; buttons work as on a CyDrums at the same panel positions |

**USB MIDI** (host: macOS, mido/rtmidi):
- The unit enumerates as a USB MIDI port named `CyDrums`, in and out. No mass-storage volume appeared.
- CyDrums read the XT's own settings block: MIDI OUT TO was off and PC CH was 15. Both were changed in SYSTEM
  MENU for the test (RAM only, since the settings writer is patched out).
- Out, with MIDI OUT TO = USB: at first clock only (2,633 in 45 s, about 146 BPM, without transport). With TX
  note/cmd enabled, 20 s of playing gave 68 note-on and 68 note-off, all note 60, each pad on its own channel
  1-8, velocity 16-122. A knob sent CC 77 on channel 1 (values 0-16). Clock then followed transport (172 ticks).
  No Start, Stop or Continue was seen.
- In: note 60, velocity 80, sent on channels 1, 2 and 3 played three different track sounds, with pad LEDs.

## What this adds (device, one external unit, operator report)

- BOOT 1.0.2 on a Lofi-12 XT accepts a foreign system image with family word 12 and the `lofi12` seeds, writes it
  and boots it. That is the acceptance rule read from the SmplTrek's BOOT 1.0.17, now seen on a second bootloader
  version and a second product. There is no sample of BOOT 1.0.2 here.
- CyDrums 1.1.84 runs on Lofi-12 XT hardware with its card content: display, pads, buttons, audio out, USB MIDI in
  and out.
- CyDrums on an XT reads the XT's settings block and shows MIDI OUT TO as off, as the Lofi-12 XT app did on a
  SmplTrek in C3.

## Not established

- **Recovery on a Lofi-12 XT**: PAD + power back to official 1.5.205 with CyDrums installed, and whether the XT's
  settings survive. The reporter said a comment would follow; asked in the issue on 2026-11-30.
- The cause of the first card's "INSERT CARD".
- MCU and PRESET versions, pad feel or aftertouch, LEDs page by page, MIDI over DIN, MIDI Start/Stop, sampling
  inputs, USB audio, what CyDrums writes to its card over time.

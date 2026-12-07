#!/usr/bin/env python3
"""How many cycles SmplTrek 3.2.174's audio render takes per 128-frame block, under load (Enaga's benchmark B7).

    python3 -B emulator/stock_capacity.py build            # the ten-track project, through the emulated panel
    python3 -B emulator/stock_capacity.py heavy            # time audio_render_main and its parts over 400 blocks
    python3 -B emulator/stock_capacity.py heavy --cache    # the same with the data cache model's estimate
    python3 -B emulator/stock_capacity.py effects          # each of the 36 rack effects alone, on a drum project

`build` drives the stock firmware through its own panel on a card holding the factory kits and instruments
(project_card.py) and four long WAVs in the pool, and saves Project001 with ten tracks: DRUM x 4 (kits and patterns),
INST x 3 (A.Guitar, two step-recorded notes each), LOOP x 2 (LONG1.WAV, LONG3.WAV, no time stretch) and SHOT
(LONG4.WAV). It needs the low-read option: assigning a sample and creating an INST track read through null pointers
(emulator/README.md, "Stock checks").

`heavy` loads it and, through MIDI IN on the firmware's own receive path, turns INSERT FX (on track 1), SEND FX and
MASTER FX on with the chosen types, sets a non-flat EQ (CC 65-67) and a send (CC 63) on every track, then presses PLAY
and sends note-ons on the voice tracks' channels every 100 ms. METRONOME is set by a store to g_settings+0x58 (and its
volume, +0x4C), which has no CC. Timing is call_timer.CallTimer: cycles from entry to return less the interrupts
taken inside.

`effects` uses the generated FUNK drum project (project_card.py) and selects one effect at a time by CC.
"""
import argparse
import json
import math
from pathlib import Path
import struct
import sys
import wave

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE / "tests"))
from build import WORK
from call_timer import CallTimer
from project_card import MS, preset_files, project_card
from stock import Stock

BLOCK = 992000                     # cycles in a 128-frame block at 372 MHz and 48 kHz
RENDER = 0xc159ac24                # audio_render_main
FUNCTIONS = {
    RENDER: "audio_render_main", 0xc159a0c0: "audio_mix_main", 0xc15aa344: "audio_mix_tracks",
    0xc15a9e6c: "audio_track_render", 0xc163782c: "VoiceTrack.render", 0xc1552260: "LoopTrack.render",
    0xc15e0820: "GlobalTrack.render", 0xc15eb7f8: "USBTrack.render", 0xc1661de4: "ExtTrack.render",
    0xc15afdb4: "LoopTrack stream read (0xc15afdb4)", 0xc16779e0: "fn_c16779e0",
    0xc15aafe8: "audio_mix_usb", 0xc15aabd4: "audio_mix_ext", 0xc1625d8c: "file player mix", 0xc1630228: "resampler",
    0xc1685cec: "click render (metronome, pre-count)", 0xc16173c8: "output meter", 0xc1617368: "input meter",
    0xc15134b4: "peak meter slot", 0xc168f014: "USB audio send", 0xc159a6ec: "audio_fill_input_block",
    0xc159aa54: "audio_mix_input_monitor", 0xc1599f84: "audio_gain_ramp", 0xc159abf0: "audio_output_gain_ramp",
    0xc1599db8: "record tap", 0xc159a9f8: "ReSmp mix check (0xc159a9f8)", 0xc1599e64: "ReSmp recorder chain (0xc1599e64)",
    0xc15ef9c4: "fn_c15ef9c4", 0xc165f030: "tap_c165f030", 0xc1645304: "audio_preview_mix", 0xc15aa670: "sidechain loop",
}
SPLIT = {0xc15a9e6c: lambda r: f"track {r['a4'] + 1}",                          # its first argument is the track
         0xc163782c: lambda r: f"VoiceTrack {(r['a4'] - 0xc14f5568) // 64}",    # g_voice_tracks, 64 bytes each
         0xc1552260: lambda r: f"{r['a4']:#x}"}
INSERT = ("Chorus Flanger Phaser InsertDelay AnalogDelay Vibrate AutoWah Tremolo RingModulator SamplerateCrusher AutoPan "
          "Isolator TiltFilter Compressor RackComp CleanAmp CrunchAmp RockAmp MetalAmp BassAmp").split()
SEND = "StereoDigitalDelay PingPongDelay ReverseDelay TapeEcho Room Plate Hall Arena Tunnel Infinity SideChainCompressor".split()
MASTER = "AnalogRecord CassetteTape MultiBandCompressor EQandLimiter Maximizer".split()
# Rack, address, offset of the member pointers, names, the CC that switches it, the type CC and its step per type.
RACKS = (("insert", 0xc1495288, 8, INSERT, 36, 37, 5), ("send", 0xc14c421c, 8, SEND, 42, 43, 12),
         ("master", 0xc14c2400, 12, MASTER, 48, 49, 25))
PROJECT_CHANNEL = 13               # g_midi_channel_settings[0] in the factory flash (channel 14)
SETTINGS = 0xc14fac58              # g_settings
FUNC, PROJECT, PLAY, OK, LEFT, CLR = 19, 20, 22, 23, 24, 30


def word(cpu, address):
    return struct.unpack("<i", cpu.read(address, 4))[0]


def members(cpu):
    """Every rack member with its object and process function (vtable +8; +12 for the sidechain compressor)."""
    rows = []
    for rack, base, first, names, *_ in RACKS:
        for index, name in enumerate(names):
            obj = word(cpu, base + first + 4 * index) & 0xffffffff
            vtable = word(cpu, obj) & 0xffffffff
            slot = 12 if (rack, index) == ("send", 10) else 8
            rows.append(dict(rack=rack, index=index, name=name, object=obj, process=word(cpu, vtable + slot) & 0xffffffff))
    return rows


def long_wav(path, seconds, frequency):
    if not path.exists():
        with wave.open(str(path), "wb") as file:
            file.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            frames = bytearray()
            for i in range(seconds * 48000):
                v = round(9000 * math.sin(math.tau * frequency * i / 48000) + 3000 * math.sin(math.tau * 3.1 * frequency * i / 48000))
                frames += struct.pack("<hh", v, -v)
            file.writeframes(bytes(frames))
    return path


# Panel steps: a key number, ("e", encoder, detents) or a wait in ms (>= 100). The type dialog remembers its last
# choice; its order is LOOP, SHOT, INST, DRUM, MIDI.
NOTES = (26, OK, 36, 17, OK, 26)                         # record standby, a note on step 1 and one higher on step 5
BUILD = (
    ("drum-1", (OK, 18, 18, 18, OK, ("e", 3, 1), OK, CLR, CLR)),
    ("drum-2", (25, OK, OK, ("e", 2, 3), ("e", 3, 2), OK, CLR, CLR)),
    ("drum-3", (25, OK, OK, ("e", 2, 3), ("e", 3, 3), OK, CLR, CLR)),
    ("drum-4", (25, OK, OK, ("e", 2, 3), ("e", 3, 4), OK, CLR, CLR)),
    ("inst-5", (25, OK, LEFT, OK, 2000, *NOTES, CLR, CLR)),
    ("inst-6", (25, OK, OK, 2000, *NOTES, CLR, CLR)),
    ("inst-7", (25, OK, OK, 2000, *NOTES, CLR, CLR)),
    # LOOP: its editor, SAMPLE POOL (key 2), the Pool folder, the file, the loader's NEXT and LOAD (no time stretch).
    ("loop-8", (25, OK, LEFT, LEFT, OK, OK, 2, 25, OK, 25, OK, 4000, 9, 9, 4000, CLR)),
    ("loop-9", (25, OK, OK, OK, 2, 25, 25, OK, 4000, 9, 9, 4000, CLR)),          # the pool remembers: LONG3
    ("shot-10", (25, OK, 18, OK, 1000, 25, OK, 4000, 9, 9, 4000, CLR, CLR)),     # straight to the pool: LONG4
    ("saved", (PROJECT, 25, OK, LEFT, OK, 3000, CLR)),
)


def build(output):
    from media import build_card
    from stock_multitrack import Session
    from display import png
    files, flash = preset_files(instruments=True)
    pool = dict(files)
    for n, (seconds, frequency) in enumerate(((30, 110), (30, 165), (20, 220), (20, 330))):
        pool[f"/SmplTrek/Pool/Audio/LONG{n + 1}.WAV"] = long_wav(output / f"long{n + 1}.wav", seconds, frequency)
    card = build_card(output / "pool.img", pool, size_mb=256, long_names=True)
    session = Session(output, "build", card, flash, False, low_reads=True)
    with session.stock as stock:
        session.settle(6000); session.step(CLR)
        for label, actions in BUILD:
            for action in actions:
                if isinstance(action, tuple):
                    session.step((action[1], action[2]))
                else:
                    session.step(action)
            session.capture(label)
        types = [word(stock.cpu, 0xc16ed768 + 4 * i) for i in range(10)]
        (output / "heavy.img").write_bytes(stock.cpu.sd_read())
    if types != [4, 4, 4, 4, 3, 3, 3, 1, 1, 2]:
        raise RuntimeError(f"track types {types}, expected DRUM x 4, INST x 3, LOOP x 2, SHOT; see the frames in {output}")
    print(f"saved {output / 'heavy.img'} (flash {flash}); frames in {output}")
    return output / "heavy.img", flash


def heavy(output, args):
    card = output / "heavy.img"
    if not card.exists():
        raise SystemExit(f"no {card}: run `build` first")
    _, flash = preset_files(instruments=True)
    with Stock(card=card, flash_image=flash, reserved_low_writes=True, reserved_low_reads=True) as stock:
        cpu = stock.cpu

        def advance(ms):
            report = stock.run(int(ms * MS), 1000000)
            if report["error"]:
                raise RuntimeError(report["error"])

        def key(k):
            stock.key_input(k, True); advance(80); stock.key_input(k, False); advance(400)

        def cc(channel, number, value):
            stock.midi_in(bytes([0xb0 | channel, number, value])); advance(2)

        advance(6000); key(CLR)
        chosen = dict(insert=args.insert, send=args.send, master=args.master)
        for rack, _, _, names, on, kind, step in RACKS:
            if chosen[rack] is not None:
                cc(PROJECT_CHANNEL, on, 127); cc(PROJECT_CHANNEL, kind, chosen[rack] * step)
        for track in range(10):
            for number, value in ((65, 64), (66, 70), (67, 110), (63, 80), (61, 100)):
                cc(track, number, value)
        if not args.no_metronome:
            cpu.write(SETTINGS + 0x58, struct.pack("<i", 1)); cpu.write(SETTINGS + 0x4c, struct.pack("<i", 8))
        key(PLAY); advance(1500)
        tracks = [int(t) for t in args.tracks.split(",") if t]
        burst = b"".join(bytes([0x90 | t, n, 110]) for t in tracks for n in range(36, 36 + args.notes))
        for _ in range(5):
            if burst:
                stock.midi_in(burst)
            advance(250)
        state = dict(insert=[word(cpu, 0xc1495288), word(cpu, 0xc1495288 + 4)], send=[word(cpu, 0xc14c421c), word(cpu, 0xc14c421c + 4)],
                     master=[word(cpu, 0xc14c2400), word(cpu, 0xc14c2400 + 4), word(cpu, 0xc14c2400 + 8)],
                     insert_track=word(cpu, 0xc1500d18), track_types=[word(cpu, 0xc16ed768 + 4 * i) for i in range(15)],
                     voice_cap=word(cpu, 0xc16f3320 + 1172), metronome=word(cpu, SETTINGS + 0x58))
        functions = dict(FUNCTIONS)
        for row in members(cpu):
            functions.setdefault(row["process"], f'{row["rack"]} process {row["process"]:#x}')
        timer = CallTimer(cpu, functions, root=RENDER, split=SPLIT)
        if args.cache:
            cpu.cache_model(); began = cpu.cycles()
        while len(timer.blocks) < args.blocks:          # a burst every 37 blocks (about 100 ms)
            if burst:
                stock.midi_in(burst)
            timer.run(min(37, args.blocks - len(timer.blocks)), 400_000_000)
        text = timer.text(cycle_budget=BLOCK)
        summary = dict(timer.summary(), state=state, settings={k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()})
        if args.cache:
            import cache_report
            stats = cpu.cache_model_stats(); blocks = (cpu.cycles() - began) / BLOCK
            by = {}
            for row in stats["rows"]:
                by.setdefault(row["interrupt"], []).append(row)
            summary["cache"] = {}
            for number, rows in sorted(by.items()):
                counts = cache_report.totals(rows)
                summary["cache"][number] = dict(per_block={k: v / blocks for k, v in counts.items()},
                                                estimate_per_block=cache_report.estimate(counts) / blocks)
                text += (f"\ninterrupt {number}: misses would add {cache_report.estimate(counts) / blocks:,.0f} cycles a block; "
                         + ", ".join(f"{k} {v / blocks:,.1f}" for k, v in counts.items()))
        _, audio = cpu.audio_output()
        summary["underruns"] = audio["underruns"]
    print(json.dumps(state)); print(text); print("underruns", summary["underruns"])
    (output / "heavy.json").write_text(json.dumps(summary, indent=1) + "\n")


def effects(output, blocks):
    card, flash, _ = project_card(output / "funk.img", "FUNK", 1)
    rows = []
    with Stock(card=card, flash_image=flash, reserved_low_writes=True) as stock:
        cpu = stock.cpu

        def advance(ms):
            report = stock.run(int(ms * MS), 1000000)
            if report["error"]:
                raise RuntimeError(report["error"])

        def cc(number, value):
            stock.midi_in(bytes([0xb0 | PROJECT_CHANNEL, number, value])); advance(5)

        advance(6000)
        for k in (CLR, PLAY):
            stock.key_input(k, True); advance(200); stock.key_input(k, False); advance(300)
        advance(700)
        racks = {rack: (base, on, kind, step) for rack, base, _, _, on, kind, step in RACKS}
        for base, on, _, _ in racks.values():
            cc(on, 0)
        timer = CallTimer(cpu, {RENDER: "audio_render_main"}, root=RENDER); timer.run(blocks, 2_000_000_000)
        off = timer.summary()["functions"]["audio_render_main"]["inclusive"]
        for member in members(cpu):
            base, on, kind, step = racks[member["rack"]]
            cc(on, 127); cc(kind, member["index"] * step); advance(150)
            if (word(cpu, base), word(cpu, base + 4)) != (member["index"], 1):
                raise RuntimeError(f"{member['name']} was not selected")
            timer = CallTimer(cpu, {RENDER: "audio_render_main", member["process"]: "process"}, root=RENDER)
            timer.run(blocks, 2_000_000_000)
            found = timer.summary()["functions"]
            process = found["process"]["inclusive"]
            rows.append(dict(rack=member["rack"], index=member["index"], name=member["name"], process=f'{member["process"]:#x}',
                             calls=found["process"]["calls"], **process,
                             render_mean=found["audio_render_main"]["inclusive"]["mean"]))
            print(f'{member["rack"]:6} {member["index"]:2} {member["name"]:20} {process["min"]:9,} {process["mean"]:11,.0f} {process["max"]:9,}', flush=True)
            cc(on, 0)
    (output / "effects.json").write_text(json.dumps(dict(render_all_off=off, blocks=blocks, effects=rows), indent=1) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=("build", "heavy", "effects"))
    parser.add_argument("--output", type=Path, default=WORK / "stock-capacity")
    parser.add_argument("--blocks", type=int, default=400)
    parser.add_argument("--insert", type=int, default=18, help="insert type on track 1 (default 18, MetalAmp, the most costly)")
    parser.add_argument("--send", type=int, default=6, help="send type (default 6, Hall)")
    parser.add_argument("--master", type=int, default=1, help="master type (default 1, CassetteTape, the most costly)")
    parser.add_argument("--notes", type=int, default=6, help="note-ons per channel in each burst")
    parser.add_argument("--tracks", default="0,1,2,3,4,5,6,9", help="channels (track - 1) that get notes; the LOOP tracks take none")
    parser.add_argument("--no-metronome", action="store_true")
    parser.add_argument("--cache", action="store_true", help="also run the data cache model and estimate what misses add")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    if args.step == "build":
        build(args.output)
    elif args.step == "heavy":
        heavy(args.output, args)
    else:
        effects(args.output, min(args.blocks, 60))


if __name__ == "__main__":
    main()

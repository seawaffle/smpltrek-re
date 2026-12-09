# WebAssembly spike

Can the emulator run in a browser at a useful speed? This measures the C++ core built with Emscripten
against the native build, on the same recorded workload, before any web port is attempted.

## Method

- `emulator/call_trace.py`: with `SMPLTREK_CALL_TRACE=path`, `CPU` records every call into the core,
  with its arguments, input buffers, result and a CRC of each buffer afterwards. Packets the Python
  decoder supplies are among them, so a replay needs neither Python nor the disassembler. A trace
  holds the firmware and card images: keep it under `work/`.
- `replay.cpp` replays a trace against the core and times the calls. The same source builds with
  g++, clang and em++ (`build.sh`). It counts results and output buffers that differ from the
  recording; 0 means the replay ran exactly as the original.

## Results (2026-12-08)

Stock, `performance.py --samples 1` (250 million boot cycles plus one 50-million-cycle slice),
interpreter only (stock leaves compiled blocks off), one host CPU pinned, three repeats each.
Seconds inside `c6_run`:

| Workload | g++ native | clang native | wasm (Node 22, em++ 7.0.4) | wasm against g++ |
|---|---|---|---|---|
| With fast-forward (the default) | 0.79 to 0.82 | 1.29 to 1.31 | 1.42 to 1.66 | 1.8× |
| Every cycle (`--no-fast-forward`) | 3.98 to 4.27 | 4.38 to 4.78 | 6.79 to 7.15 | 1.7× |

- All replays were exact: 364,234 calls, no result or output buffer differing.
- The g++ replay matches the time the same calls took from Python (0.86 and 4.01 s), so the
  driver adds nothing.
- Against g++ (the build `core_build.py` uses), wasm is **about 1.7 to 1.8× slower**. Most of the
  gap with fast-forward is clang's, not wasm's: clang native is 1.6× slower than g++ there, and wasm
  only 1.1× slower than clang. In the every-cycle run clang is 1.1× and wasm 1.5× over clang.
- At 1.75× slower, the interpreter's 0.98× (idle) and 1.20× (preview) real time from
  `performance-investigation.md` would be about 0.56× and 0.69×. Compiled blocks, if the same
  ratio held, would give about 2× idle, 2.5× preview and 0.7× for a generated song.

## Enaga's load (2026-12-09)

Enaga's CAPACITY app (`~/workspace/enaga`, `tools/capacity.py`'s `start`), one guest second after
warm-up, native g++ build:

| Size | Asleep (IDLE) | Packets | Real time, interpreter | With compiled blocks |
|---|---|---|---|---|
| 4x4 | 273M of 372M cycles | 84.5M | 0.30× | |
| 10x4 | 224M of 372M cycles | 128M | 0.19× | 0.44× |

- Enaga sleeps between interrupts, and the emulator skips those cycles at no cost, so what counts is
  the active code: 41 ns a packet at 10x4, where real time needs 7.8 (128M packets a second). Wasm
  needs about 4.4 ns.
- Interpreted, `perf` on the replay puts 38% in `issue_fast`, 37% in the per-cycle machinery
  (`tick` 17%, `run_impl` 14%, `interrupt` 6%), 10% in `advance_loop` (SPLOOP) and 9% in `load`.
- With compiled blocks (433 installed), host code ran 105M of the 148M active cycles (71%) in
  5.7M entries (18 cycles each); entries refused while running (an event or interrupt inside, or
  memory other than plain RAM) were 6.5M, more than the entries. The 29% left to the interpreter
  takes most of the time. Refused at compile time, by heat: "not straight fast code" 12.3%
  (`player_run`), no host form for an instruction 1.5% (libgcc's `__gnu_fixunssfsi`).
- So Enaga is not real time natively either. The work to get it there is the same work the browser
  needs, and it can be measured natively first.

### Faster, step by step

10x4, native, `enaga_bench.py 10x4 --blocks`. Single one-second runs; repeats differ by up to a few
hundredths. Every run below left the same fingerprint (state, audio and mapped memory) as the
interpreter.

| Added | Real time |
|---|---|
| Blocks as they were | 0.44× |
| Loops that branch back before the last branch landed (overlapped) | 0.57 to 0.63× |
| Loops whose branch lands just as the body ends | 0.72× |
| A straight block to fall back on when the branches in flight don't fit | 0.71× (no gain) |
| Fast-forward gives up for a while after 8 recordings in a row without a proof | 0.82× |
| Decoded SPLOOP bodies kept between entries | 0.86× |
| `ADDU` into a pair in the fast path | 0.85 to 0.87× (no gain) |
| SPLOOP blocks run a loop's first iterations and its end too | 0.95 to 1.02× |
| Guest registers in host locals inside loop blocks | 1.06 to 1.07× |
| EDMA registers in an array, not a hash map | 1.10 to 1.11× |

So 10x4 is about real time natively. Over 3 guest seconds, interpreter and blocks, same fingerprint
at each size:

| Size | Interpreter | Blocks |
|---|---|---|
| 4x4 | 0.21× | 1.45× |
| 10x4 | 0.18× | 1.01× |
| 10x8 | 0.12× | 0.78× |

- Fast-forward never finds a repeat in Enaga, and compiled code is refused while it records.
  Stock's speed did not suffer from the backoff (1.17× before, 1.20× after, same output).
- Before the loop ends were compiled, 5.1M SPLOOP cycles a second were interpreted: 3.4M in the first
  iterations and 1.5M after the last began, over 216K loops. Now 0.2M are. Compiled code runs 94% of
  the active cycles.
- Tried and dropped: blocks that go on past an unconditional branch instead of returning to the run
  loop. 18% fewer entries, but only 2% fewer host instructions and about 1% fewer cycles.
- Stock gains a little: `stock_multitrack.py --blocks` plays at 2.07 to 2.12×, against 1.86 to 1.92×
  before this work, with the same saved results. Only a tenth of its cycles run in blocks.
- `enaga_bench.py --diagnose` lists what is interpreted, and which entries were refused and why.

## What a web port would still need

- **A decoder in C++.** The core does not decode: `decoder.py` disassembles each page with
  `tic6x-elf-objdump` and `analysis/packets.py`, then installs the packets. A browser has neither.
- **Compiled blocks without a host compiler.** `blocks.py` builds C++ with g++ at run time.
  In a browser that means emitting wasm modules for hot code at run time (a second back end), or
  building stock's blocks ahead of time (which would ship a translation of Sonicware's firmware).
- **Python's orchestration in JS** (`cpu.py`, `stock.py`, `stock_ui.py`, card images), the UI
  talking to a worker in place of the HTTP server, and audio through an AudioWorklet.
- Fixed here: `core/oled.h` used `std::to_string` without `<string>`, which libc++ does not
  forgive. The core catches exceptions, so em++ needs `-fwasm-exceptions`.

## Worth trying next

- Why clang is 1.6× slower than g++ on the fast-forward path: whatever it is costs wasm the same.
- Profile-guided optimisation for the wasm build, and wasm SIMD where the core hashes or compares
  state.

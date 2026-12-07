#!/usr/bin/env python3
"""pitch_check.py -- find the fundamental of a recorded MIDI note 69 (A4) and say what it implies about the clock.

Liven plan T9: a donor app built for one audio clock running on a board with another plays every pitch off by
the clock ratio. Bass&Beats divides by 12 (32 kHz) where 48 kHz donors divide by 8, so if the master clock is
not what the donor assumes, A4 comes out near 293.3 Hz (x 2/3) or 660 Hz (x 3/2) instead of 440 Hz.

    python3 -B tools/pitch_check.py RECORDING.wav [--expect 440]

Reads 8/16/24/32-bit PCM WAV (any rate, any channel count; channels are averaged). Splits the loudest part of
the recording into 100 ms windows, estimates each window's period with a YIN-style cumulative mean normalised
difference (which resists octave errors better than plain autocorrelation), and reports the median.
Standard library only.

Caveats: the donor's own patch may be transposed (octave, coarse tune); an exact octave off (220/880 Hz) means
check the patch first, not the clock. A wildly inharmonic patch (noise, FM bells) gives no clear period: use a
plain waveform (saw, square, sine) with effects off.

Exit codes: 0 = matches the expectation, 1 = off (see the verdict), 2 = error or no clear pitch.
"""
import argparse
import math
from pathlib import Path
import statistics
import struct
import sys
import wave

RATIOS = [(1.0, "clock matches the donor's assumption"),
          (2 / 3, "2:3 clock difference (donor plays slow: board clock lower than it assumes)"),
          (3 / 2, "3:2 clock difference (donor plays fast: board clock higher than it assumes)"),
          (0.5, "an octave low: check the patch's octave/transpose before the clock"),
          (2.0, "an octave high: check the patch's octave/transpose before the clock")]


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(frames)
    if width == 1:
        values = [b - 128 for b in raw]
    elif width == 2:
        values = list(struct.unpack(f"<{len(raw) // 2}h", raw))
    elif width == 3:
        values = [int.from_bytes(raw[i:i + 3], "little", signed=True) for i in range(0, len(raw), 3)]
    elif width == 4:
        values = list(struct.unpack(f"<{len(raw) // 4}i", raw))
    else:
        raise ValueError(f"unsupported sample width {width}")
    mono = [sum(values[i:i + channels]) / channels for i in range(0, len(values), channels)]
    return mono, rate


def yin_period(x, rate, fmin, fmax, threshold=0.15):
    """Period in samples (float, parabolic refinement) or None."""
    lo, hi = max(2, int(rate / fmax)), int(rate / fmin) + 2
    n = len(x) - hi
    if n <= hi:
        return None
    d = [0.0] * hi
    for tau in range(1, hi):
        s = 0.0
        for i in range(n):
            diff = x[i] - x[i + tau]
            s += diff * diff
        d[tau] = s
    cmnd = [1.0] * hi
    running = 0.0
    for tau in range(1, hi):
        running += d[tau]
        cmnd[tau] = d[tau] * tau / running if running else 1.0
    best = None
    for tau in range(lo, hi - 1):
        if cmnd[tau] < threshold:
            while tau + 1 < hi - 1 and cmnd[tau + 1] < cmnd[tau]:
                tau += 1
            best = tau
            break
    if best is None:
        best = min(range(lo, hi - 1), key=lambda t: cmnd[t])
        if cmnd[best] > 0.4:
            return None
    a, b, c = cmnd[best - 1], cmnd[best], cmnd[best + 1]
    denom = a - 2 * b + c
    return best + (0.5 * (a - c) / denom if denom else 0.0)


def estimate(samples, rate, fmin=150.0, fmax=1000.0, window_s=0.1, max_windows=15):
    size = int(rate * window_s)
    windows = [samples[i:i + size] for i in range(0, len(samples) - size, size)]
    if not windows:
        raise ValueError("recording shorter than one 100 ms window")
    energy = [math.sqrt(sum(v * v for v in w) / len(w)) for w in windows]
    peak = max(energy)
    if peak == 0:
        raise ValueError("recording is silent")
    loud = [w for w, e in zip(windows, energy) if e > 0.3 * peak][:max_windows]
    freqs = []
    for w in loud:
        mean = sum(w) / len(w)
        period = yin_period([v - mean for v in w], rate, fmin, fmax)
        if period:
            freqs.append(rate / period)
    if len(freqs) < max(2, len(loud) // 2):
        raise ValueError(f"no clear pitch ({len(freqs)} of {len(loud)} loud windows gave one); use a plain waveform")
    return statistics.median(freqs), freqs


def cents(f, ref):
    return 1200 * math.log2(f / ref)


def verdict(f, expect, tolerance=35.0):
    best = min(RATIOS, key=lambda r: abs(cents(f, expect * r[0])))
    off = cents(f, expect * best[0])
    if abs(off) <= tolerance:
        return best[0] == 1.0, f"{expect * best[0]:.1f} Hz ({off:+.0f} cents): {best[1]}"
    return False, f"matches none of 440 x {{1, 2/3, 3/2, 1/2, 2}} within {tolerance:.0f} cents ({cents(f, expect):+.0f} cents from {expect} Hz)"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--expect", type=float, default=440.0, help="expected fundamental in Hz (default 440)")
    args = parser.parse_args(argv)
    try:
        samples, rate = read_wav(args.recording)
        f, freqs = estimate(samples, rate)
    except (ValueError, OSError, wave.Error, EOFError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    ok, text = verdict(f, args.expect)
    spread = max(freqs) - min(freqs)
    print(f"{args.recording}: {rate} Hz, {len(samples) / rate:.2f} s")
    print(f"fundamental {f:.2f} Hz (median of {len(freqs)} windows, spread {spread:.2f} Hz)")
    print(f"ratio to {args.expect:g} Hz: {f / args.expect:.4f}")
    print(f"verdict: {text}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""Tests for pitch_check.py on synthesised WAVs (no device recording needed).
Run: python3 -B -m unittest discover -s tools -p "test_pitch_check.py" -v"""
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pitch_check as pc


def write_wav(path, freq, rate=48000, seconds=0.6, shape="saw", width=2, channels=2, noise=0.0):
    import random
    rng = random.Random(1)
    frames = []
    for i in range(int(rate * seconds)):
        phase = (i * freq / rate) % 1.0
        v = 2 * phase - 1 if shape == "saw" else math.sin(2 * math.pi * phase)
        v = 0.5 * v + noise * (rng.random() - 0.5)
        frames.append(v)
    scale = 2 ** (8 * width - 1) - 1
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        data = bytearray()
        for v in frames:
            sample = int(v * scale)
            for _ in range(channels):
                data += sample.to_bytes(width, "little", signed=True) if width != 1 else bytes([sample + 128])
        w.writeframes(bytes(data))


class Pitch(unittest.TestCase):
    def run_on(self, freq, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a4.wav"
            write_wav(path, freq, **kw)
            samples, rate = pc.read_wav(path)
            return pc.estimate(samples, rate)[0], pc.main([str(path)])

    def test_440_matches(self):
        f, code = self.run_on(440.0)
        self.assertAlmostEqual(f, 440.0, delta=0.5)
        self.assertEqual(code, 0)

    def test_clock_ratios_are_named(self):
        for freq, ratio in ((293.33, 2 / 3), (660.0, 3 / 2)):
            with self.subTest(freq=freq):
                f, code = self.run_on(freq, rate=44100, width=3, channels=1)
                self.assertAlmostEqual(f, freq, delta=1.5)   # about 4 cents; the verdict allows 35
                self.assertEqual(code, 1)
                self.assertIn("clock difference", pc.verdict(f, 440.0)[1])

    def test_sine_with_noise_and_octave(self):
        f, _ = self.run_on(440.0, shape="sine", noise=0.1)
        self.assertAlmostEqual(f, 440.0, delta=1.0)
        f, code = self.run_on(220.0)
        self.assertEqual(code, 1)
        self.assertIn("octave", pc.verdict(f, 440.0)[1])

    def test_silence_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "silent.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(b"\0\0" * 48000)
            self.assertEqual(pc.main([str(path)]), 2)


if __name__ == "__main__":
    unittest.main()

"""Per-voice shelving EQ applied to streamed audio; numpy only, state kept across chunks.

Filters use the RBJ Audio EQ Cookbook shelf formulas (the same ones as ffmpeg's ``bass`` and
``treble``), so a setting auditioned with ffmpeg sounds the same here.
"""

import math

import numpy as np

from .config import EqBand


def _coefficients(band: EqBand, rate: int) -> tuple[float, ...]:
    """Normalised biquad coefficients (b0, b1, b2, a1, a2) for one band."""
    if band.type == "gain":
        return (10 ** (band.gain_db / 20), 0.0, 0.0, 0.0, 0.0)
    a = 10 ** (band.gain_db / 40)
    w0 = 2 * math.pi * band.freq / rate
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2 * band.q)
    root = 2 * math.sqrt(a) * alpha
    sign = 1 if band.type == "low_shelf" else -1
    b0 = a * ((a + 1) - sign * (a - 1) * cos_w0 + root)
    b1 = sign * 2 * a * ((a - 1) - sign * (a + 1) * cos_w0)
    b2 = a * ((a + 1) - sign * (a - 1) * cos_w0 - root)
    a0 = (a + 1) + sign * (a - 1) * cos_w0 + root
    a1 = -sign * 2 * ((a - 1) + sign * (a + 1) * cos_w0)
    a2 = (a + 1) + sign * (a - 1) * cos_w0 - root
    return (b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


class _Biquad:
    """Transposed direct form II; its two state values carry over between chunks."""

    def __init__(self, coefficients: tuple[float, ...]):
        self.b0, self.b1, self.b2, self.a1, self.a2 = coefficients
        self.z1 = 0.0
        self.z2 = 0.0

    def __call__(self, samples: np.ndarray) -> np.ndarray:
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1, z2 = self.z1, self.z2
        out = np.empty(len(samples), dtype=np.float64)
        for i, x in enumerate(samples.tolist()):
            y = b0 * x + z1
            z1 = b1 * x - a1 * y + z2
            z2 = b2 * x - a2 * y
            out[i] = y
        self.z1, self.z2 = z1, z2
        return out


class Equalizer:
    """One stream's EQ: create a new one per request so state never leaks between them."""

    def __init__(self, bands: tuple[EqBand, ...], rate: int):
        self.filters = [_Biquad(_coefficients(band, rate)) for band in bands]

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        if not self.filters:
            return audio
        samples = np.asarray(audio, dtype=np.float64)
        if samples.ndim > 1 and sum(size > 1 for size in samples.shape) > 1:
            raise ValueError("expected mono audio")
        samples = samples.reshape(-1)
        for biquad in self.filters:
            samples = biquad(samples)
        return samples.astype(np.float32)

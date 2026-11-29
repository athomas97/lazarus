"""G.711 µ-law 8 kHz (phone) <-> PCM16 24 kHz (the voice backend's default) conversion.

Only needed when the voice backend is NOT set to LAZARUS_BACKEND_<NAME>_AUDIO_FORMAT=g711_ulaw. With g711_ulaw the
phone audio passes straight through and none of this runs. Pure Python (the stdlib `audioop` is gone in 3.13);
a 20 ms phone frame is 160 samples, so the cost is negligible.
"""

from __future__ import annotations

import sys
from array import array

_BIAS = 0x84
_CLIP = 32635
RATIO = 3  # 24 kHz / 8 kHz


def _bytes_to_pcm(data: bytes) -> array:
    a = array("h")
    a.frombytes(data[: len(data) - len(data) % 2])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _pcm_to_bytes(a: array) -> bytes:
    if sys.byteorder == "big":
        a = array("h", a)
        a.byteswap()
    return a.tobytes()


def linear_to_ulaw(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    sample = min(abs(sample), _CLIP) + _BIAS
    exponent = 7
    mask = 0x4000
    while exponent > 0 and not sample & mask:
        exponent -= 1
        mask >>= 1
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


def ulaw_to_linear(byte: int) -> int:
    byte = ~byte & 0xFF
    t = (((byte & 0x0F) << 3) + _BIAS) << ((byte & 0x70) >> 4)
    return (_BIAS - t) if byte & 0x80 else (t - _BIAS)


_DECODE = [ulaw_to_linear(b) for b in range(256)]


def ulaw_decode(data: bytes) -> array:
    return array("h", (_DECODE[b] for b in data))


def ulaw_encode(samples) -> bytes:
    return bytes(linear_to_ulaw(s) for s in samples)


class PhoneAudioConverter:
    """Stateful converter for one call, so chunk boundaries never click or drop samples.

    to_backend(ulaw_8k)  -> pcm16 24 kHz bytes   (caller -> model)
    to_phone(pcm16_24k)  -> ulaw 8 kHz bytes     (model -> caller)
    """

    def __init__(self) -> None:
        self._last = 0  # last 8 kHz sample, for interpolating across chunks
        self._rest = array("h")  # samples left over when a chunk isn't a multiple of 3

    def to_backend(self, ulaw: bytes) -> bytes:
        src = ulaw_decode(ulaw)
        out = array("h")
        prev = self._last
        for s in src:
            for k in range(1, RATIO + 1):  # linear interpolation: prev -> s over three output samples
                out.append(prev + (s - prev) * k // RATIO)
            prev = s
        if src:
            self._last = prev
        return _pcm_to_bytes(out)

    def to_phone(self, pcm: bytes) -> bytes:
        src = self._rest + _bytes_to_pcm(pcm)
        usable = len(src) - len(src) % RATIO
        self._rest = src[usable:]
        # Average each group of three: a cheap low-pass before dropping to 8 kHz.
        down = (sum(src[i:i + RATIO]) // RATIO for i in range(0, usable, RATIO))
        return ulaw_encode(down)

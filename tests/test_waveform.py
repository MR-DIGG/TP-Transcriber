"""Regression tests for ``tp_transcriber.services.waveform.compute_peaks``.

The previous pure-Python implementation slurped the whole WAV into
memory and decoded every sample into a Python float list, which made
file selection unusably slow on long recordings.  The current
implementation streams one bucket-worth of frames at a time and
decodes each chunk with numpy.

These tests pin the *behaviour* of the public API so a future
optimisation pass can't silently regress the output shape, length,
range, or width-handling.  A bundled pure-Python reference
implementation is used as the correctness baseline so the assertion
threshold can stay tight (within 2% per bucket).
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np
import pytest

from tp_transcriber.services.waveform import compute_peaks


# ---------------------------------------------------------------------------
# Reference implementation — the old pure-Python version, kept here so the
# new vectorised path has something to be checked against.  Slow on big
# files but fine for the few-thousand-sample fixtures used in the tests.
# ---------------------------------------------------------------------------

def _reference_compute_peaks(wav_path: Path, buckets: int = 500) -> list[float]:
    with wave.open(str(wav_path), "rb") as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    total_samples = len(raw) // sampwidth if sampwidth else 0
    if total_samples == 0:
        return [0.0] * buckets

    if sampwidth == 1:
        ints = struct.unpack(f"{total_samples}B", raw[:total_samples])
        samples = [(v - 128) / 128.0 for v in ints]
    elif sampwidth == 2:
        ints = struct.unpack(f"<{total_samples}h", raw[: total_samples * 2])
        samples = [v / 32768.0 for v in ints]
    elif sampwidth == 3:
        samples = []
        for i in range(0, total_samples * 3, 3):
            b0, b1, b2 = raw[i], raw[i + 1], raw[i + 2]
            v = b0 | (b1 << 8) | (b2 << 16)
            if v >= 0x800000:
                v -= 0x1000000
            samples.append(v / 8_388_608.0)
    elif sampwidth == 4:
        ints = struct.unpack(f"<{total_samples}i", raw[: total_samples * 4])
        samples = [v / 2_147_483_648.0 for v in ints]
    else:
        return [0.0] * buckets

    if nchannels > 1:
        mono = []
        for i in range(0, len(samples) - nchannels + 1, nchannels):
            mono.append(sum(samples[i : i + nchannels]) / nchannels)
        samples = mono

    n = len(samples)
    if n == 0:
        return [0.0] * buckets

    peaks: list[float] = []
    for b in range(buckets):
        start = int(b * n / buckets)
        end = int((b + 1) * n / buckets)
        if end <= start:
            end = start + 1
        chunk = samples[start : min(end, n)]
        peaks.append(max(abs(s) for s in chunk) if chunk else 0.0)

    max_p = max(peaks) if peaks else 0.0
    if max_p > 0.0:
        peaks = [p / max_p for p in peaks]
    return peaks


# ---------------------------------------------------------------------------
# Fixture builder — synthetic sine + amplitude envelope.  The envelope is
# what gives different buckets different peak values; without it every
# bucket would normalise to ~1.0 and the test wouldn't catch reshape or
# bucketing bugs.
# ---------------------------------------------------------------------------

def _make_wav(
    path: Path,
    *,
    sample_rate: int = 8_000,         # low SR keeps the fixture cheap
    duration_sec: float = 2.0,
    nchannels: int = 1,
    sampwidth: int = 2,
    freq: float = 220.0,
) -> None:
    n_frames = int(sample_rate * duration_sec)
    t = np.arange(n_frames) / sample_rate

    chans = []
    for c in range(nchannels):
        sig = 0.7 * np.sin(2 * np.pi * freq * (t + 0.005 * c))
        env = 0.5 + 0.5 * np.sin(2 * np.pi * 0.4 * t)   # slow amplitude wobble
        chans.append(sig * env)
    interleaved = np.stack(chans, axis=1).reshape(-1)

    if sampwidth == 1:
        ints = np.clip(interleaved * 127 + 128, 0, 255).astype(np.uint8)
        raw = ints.tobytes()
    elif sampwidth == 2:
        ints = np.clip(interleaved * 32_767, -32_768, 32_767).astype("<i2")
        raw = ints.tobytes()
    elif sampwidth == 3:
        ints = np.clip(
            interleaved * 8_388_607, -8_388_608, 8_388_607
        ).astype(np.int32)
        out = bytearray()
        for v in ints.tolist():
            if v < 0:
                v += 0x1000000
            out.append(v & 0xFF)
            out.append((v >> 8) & 0xFF)
            out.append((v >> 16) & 0xFF)
        raw = bytes(out)
    elif sampwidth == 4:
        ints = np.clip(
            interleaved * 2_147_483_647, -2_147_483_648, 2_147_483_647
        ).astype("<i4")
        raw = ints.tobytes()
    else:
        raise ValueError(f"unsupported sampwidth {sampwidth}")

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "label, nchannels, sampwidth",
    [
        ("mono 8-bit",   1, 1),
        ("mono 16-bit",  1, 2),
        ("stereo 16-bit", 2, 2),
        ("stereo 24-bit", 2, 3),
        ("mono 32-bit",  1, 4),
    ],
)
def test_matches_reference(tmp_path: Path, label: str, nchannels: int, sampwidth: int) -> None:
    """New implementation matches the reference within ~2% per bucket."""
    p = tmp_path / f"{label.replace(' ', '_')}.wav"
    _make_wav(p, nchannels=nchannels, sampwidth=sampwidth)

    buckets = 200
    new = compute_peaks(p, buckets=buckets)
    ref = _reference_compute_peaks(p, buckets=buckets)

    assert len(new) == buckets
    assert len(ref) == buckets

    # Tolerance is loose because the new implementation bucketises at the
    # frame level and the reference bucketises at the sample level (post
    # channel-collapse); for stereo the two pick slightly different sample
    # ranges per bucket.  2% is comfortably within visual indistinguishability
    # for a 500-bar waveform widget.
    for i, (a, b) in enumerate(zip(new, ref)):
        assert abs(a - b) < 0.02, (
            f"{label}: bucket[{i}] new={a:.4f} ref={b:.4f}"
        )


def test_range_is_normalised(tmp_path: Path) -> None:
    """Every bucket falls in [0, 1] and the loudest hits 1.0."""
    p = tmp_path / "norm.wav"
    _make_wav(p, nchannels=2, sampwidth=2)
    peaks = compute_peaks(p, buckets=200)
    assert all(0.0 <= v <= 1.0 for v in peaks)
    assert max(peaks) == pytest.approx(1.0, abs=1e-6)


def test_returns_zeros_for_nonexistent_file(tmp_path: Path) -> None:
    bogus = tmp_path / "does_not_exist.wav"
    peaks = compute_peaks(bogus, buckets=42)
    assert peaks == [0.0] * 42


def test_zero_buckets_returns_empty(tmp_path: Path) -> None:
    p = tmp_path / "tiny.wav"
    _make_wav(p, nchannels=1, sampwidth=2, duration_sec=0.05)
    assert compute_peaks(p, buckets=0) == []


def test_tiny_file_does_not_crash(tmp_path: Path) -> None:
    """File with fewer frames than buckets should still return *buckets* values."""
    p = tmp_path / "tiny.wav"
    # 5 frames at 8 kHz ≈ 0.6 ms — way fewer frames than the bucket count.
    _make_wav(p, nchannels=1, sampwidth=2, duration_sec=5 / 8_000)
    peaks = compute_peaks(p, buckets=500)
    assert len(peaks) == 500
    assert all(0.0 <= v <= 1.0 for v in peaks)


def test_unsupported_sample_width_returns_zeros(tmp_path: Path) -> None:
    """A WAV we can't decode (e.g. float PCM, 64-bit) should degrade quietly."""
    # Hand-roll a minimal WAV header reporting sampwidth=6 (which neither
    # the old nor the new implementation supports).  We use the wave module
    # for the framing then patch the sampwidth byte in-place — the simpler
    # ``wf.setsampwidth(6)`` route raises on write.
    p = tmp_path / "weird.wav"
    _make_wav(p, nchannels=1, sampwidth=2, duration_sec=0.1)
    data = bytearray(p.read_bytes())
    # Byte offset 34 in a canonical PCM WAV header is BitsPerSample (uint16 LE).
    # Set it to 48 bits (sampwidth=6) — both implementations bail out.
    data[34] = 48
    data[35] = 0
    p.write_bytes(bytes(data))
    peaks = compute_peaks(p, buckets=100)
    assert peaks == [0.0] * 100

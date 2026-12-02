"""Waveform peak extraction from WAV files.

Pure audio processing — no Qt dependency.  Streams the file one
output-bucket-worth of frames at a time using ``wave.setpos`` so memory
use stays bounded regardless of file length, and decodes each chunk in a
single vectorised numpy call.  This is dramatically faster than the
previous pure-Python implementation, especially for long recordings —
work is O(buckets) disk reads and O(samples) only inside numpy's C
backend, instead of O(samples) Python bytecode iterations holding the
GIL.

Public API
----------
compute_peaks(wav_path, buckets=500) -> list[float]
    Each value is in [0.0, 1.0].  Handles mono and multi-channel WAVs
    (channels are averaged to mono).  Tolerates 8-bit unsigned, 16-bit,
    24-bit, and 32-bit signed little-endian PCM.  Returns
    ``[0.0] * buckets`` on any unrecoverable error.

Implementation notes
--------------------
For a 1-hour stereo 16-bit/44.1 kHz WAV the previous version allocated
a ~600 MB ``bytes`` buffer, decoded 300+ million samples into a Python
list of floats, then iterated that list three times (decode, mono
collapse, bucket) — many seconds of work that blocked the UI through
GIL contention even when run on a background QThread.

The current version:
  1. Reads the WAV header only.
  2. For each of ``buckets`` output slots, ``wf.setpos(...)`` jumps to
     that bucket's frame range and ``readframes(count)`` pulls only
     that slice — typically a few hundred kB.
  3. Decodes the chunk via ``numpy.frombuffer`` with the appropriate
     little-endian dtype (or a small custom unpack for 24-bit, which
     has no native numpy dtype).
  4. Reshapes to ``(frames, channels)``, averages across channels,
     takes ``abs().max()`` — all inside numpy's C path, which releases
     the GIL during the heavy lifting.
  5. Normalises at the end so the loudest bucket is 1.0.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


# Sample-width → (little-endian numpy dtype, normalisation divisor) for
# the widths numpy can decode natively.  24-bit lives outside this table
# because PCM_24 has no native numpy dtype — see ``_peak_from_chunk_24``.
_NATIVE_DTYPES: dict[int, tuple[str, float]] = {
    1: ("u1",  128.0),                  # unsigned 8-bit (centred on 128)
    2: ("<i2", 32768.0),                # signed 16-bit LE
    4: ("<i4", 2_147_483_648.0),        # signed 32-bit LE
}


def compute_peaks(wav_path: Path, buckets: int = 500) -> list[float]:
    """Downsample a WAV file to *buckets* peak amplitude values.

    Each returned value is the maximum absolute amplitude of the
    (channel-averaged) waveform within its time-slice, normalised so
    the loudest bucket is 1.0.  Returns ``[0.0] * buckets`` if the
    file is empty, unreadable, or has an unsupported sample width.

    Args:
        wav_path: Path to the .wav file.
        buckets:  Number of output buckets (default 500 — one per 2 px
            bar at a 1000 px canvas width).

    Returns:
        list of *buckets* floats in [0.0, 1.0].
    """
    if buckets <= 0:
        return []

    try:
        with wave.open(str(wav_path), "rb") as wf:
            nchannels: int = wf.getnchannels()
            sampwidth: int = wf.getsampwidth()
            nframes:   int = wf.getnframes()

            if nframes <= 0 or nchannels <= 0:
                return [0.0] * buckets

            if sampwidth == 3:
                peaks = _stream_peaks(
                    wf, nframes, nchannels, buckets,
                    decoder=_peak_from_chunk_24,
                    divisor=8_388_608.0,
                )
            elif sampwidth in _NATIVE_DTYPES:
                dtype, divisor = _NATIVE_DTYPES[sampwidth]
                peaks = _stream_peaks(
                    wf, nframes, nchannels, buckets,
                    decoder=_make_native_decoder(dtype),
                    divisor=divisor,
                )
            else:
                return [0.0] * buckets
    except Exception:
        return [0.0] * buckets

    # Normalise so the loudest bucket is 1.0.  Matches the original.
    max_p = max(peaks) if peaks else 0.0
    if max_p > 0.0:
        peaks = [p / max_p for p in peaks]
    return peaks


# ---------------------------------------------------------------------------
# Streaming core — one wave.setpos() + readframes() + numpy reduce per bucket
# ---------------------------------------------------------------------------

def _stream_peaks(
    wf: wave.Wave_read,
    nframes: int,
    nchannels: int,
    buckets: int,
    *,
    decoder,                # Callable[[bytes], np.ndarray]  — returns int samples
    divisor: float,
) -> list[float]:
    """Walk the file in *buckets* slices, recording one peak per slice.

    ``decoder`` is responsible for turning the raw bytes of a chunk into
    a 1-D numpy integer array of interleaved samples.  Mono collapse
    (channel averaging) is identical across all sample widths and is
    handled here.
    """
    peaks: list[float] = [0.0] * buckets

    for b in range(buckets):
        # Integer bucket boundaries.  Using integer arithmetic with the
        # whole-frame total avoids the rounding drift the original
        # ``int(b * n / buckets)`` formulation could introduce on long
        # files (where ``b * n`` may overflow 32-bit doubles' mantissa).
        start_frame = (b * nframes) // buckets
        end_frame   = ((b + 1) * nframes) // buckets
        if end_frame <= start_frame:
            end_frame = start_frame + 1
        if start_frame >= nframes:
            break
        if end_frame > nframes:
            end_frame = nframes

        count = end_frame - start_frame
        try:
            wf.setpos(start_frame)
            raw = wf.readframes(count)
        except (wave.Error, EOFError):
            continue
        if not raw:
            continue

        samples = decoder(raw)
        if samples.size == 0:
            continue

        # Channel collapse — average across channels per frame.  Reshape
        # then mean(axis=1).  Truncate to whole frames defensively in
        # case a partial frame slipped through at EOF.
        if nchannels > 1:
            true_frames = samples.size // nchannels
            if true_frames == 0:
                continue
            samples = samples[: true_frames * nchannels].reshape(
                true_frames, nchannels
            )
            # mean() of an integer array returns float64 — no overflow,
            # and the abs().max() that follows stays in float space.
            mono = samples.mean(axis=1)
            peak = float(np.abs(mono).max())
        else:
            peak = float(np.abs(samples).max())

        peaks[b] = peak / divisor

    return peaks


# ---------------------------------------------------------------------------
# Per-width decoders — return a 1-D int array of interleaved samples
# ---------------------------------------------------------------------------

def _make_native_decoder(dtype: str):
    """Return a decoder for a width numpy can read natively.

    For unsigned 8-bit we recentre at 0 in a wider type so the
    subsequent ``abs()`` is symmetric — otherwise a silent passage
    (raw value 128) would read as full-scale.
    """
    if dtype == "u1":
        def decode_u8(raw: bytes) -> np.ndarray:
            arr = np.frombuffer(raw, dtype=np.uint8)
            return arr.astype(np.int16) - 128
        return decode_u8

    def decode_native(raw: bytes) -> np.ndarray:
        return np.frombuffer(raw, dtype=dtype)
    return decode_native


def _peak_from_chunk_24(raw: bytes) -> np.ndarray:
    """Decode a chunk of 24-bit signed little-endian PCM into int32 samples.

    Numpy has no native int24 dtype, so we view the raw bytes as a
    ``(n, 3)`` uint8 matrix, assemble each row into the equivalent
    *unsigned* 24-bit value, then sign-extend any value whose high bit
    is set by subtracting 2**24.  This formulation avoids the
    contiguous-stride pitfalls of ``view(np.int8)`` on a column slice.
    """
    b_arr = np.frombuffer(raw, dtype=np.uint8)
    total_samples = b_arr.size // 3
    if total_samples == 0:
        return np.empty(0, dtype=np.int32)
    triples = b_arr[: total_samples * 3].reshape(total_samples, 3).astype(np.int32)
    unsigned = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
    # Two's-complement sign extension: values with bit 23 set represent
    # negatives in 24-bit signed PCM.
    return np.where(unsigned >= 0x80_00_00, unsigned - 0x1_00_00_00, unsigned)

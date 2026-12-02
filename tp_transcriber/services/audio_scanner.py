"""Scans a directory for .wav files and reads basic metadata."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass
class WavFile:
    path: Path
    duration_sec: float
    size_bytes: int

    @property
    def filename(self) -> str:
        return self.path.name


def scan(directory: Path) -> list[WavFile]:
    """Return every .wav file directly inside `directory` (non-recursive)."""
    if not directory.is_dir():
        return []
    results: list[WavFile] = []
    for path in sorted(directory.glob("*.wav")):
        try:
            duration = _wav_duration(path)
        except Exception:
            duration = 0.0
        results.append(
            WavFile(path=path, duration_sec=duration, size_bytes=path.stat().st_size)
        )
    return results


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return frames / float(rate) if rate else 0.0

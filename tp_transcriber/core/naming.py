"""Where a transcript is saved: next to the recording, never over a file."""

from __future__ import annotations

from pathlib import Path
from typing import Optional


def free_path(folder: Path, stem: str, ext: str) -> Path:
    """``folder/stem.ext``, or ``stem (2).ext`` and so on if that is taken."""
    candidate = folder / f"{stem}{ext}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({n}){ext}"
        n += 1
    return candidate


def transcript_path(audio: Path, ext: str, folder: Optional[Path] = None) -> Path:
    """Pick the transcript's path for *audio* (``Roof call.m4a`` → ``Roof call.txt``)."""
    return free_path(Path(folder) if folder else audio.parent, audio.stem, ext)


def safe_stem(name: str) -> str:
    """Turn an entry name into something Windows accepts as a file name."""
    bad = '<>:"/\\|?*'
    cleaned = "".join("-" if c in bad or ord(c) < 32 else c for c in name)
    cleaned = cleaned.strip(" .")
    return cleaned[:120] or "Transcript"

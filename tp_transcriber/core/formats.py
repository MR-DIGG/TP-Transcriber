"""Turn a transcript (a list of timed lines) into TXT, SRT, VTT or Markdown."""

from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

Segment = tuple[float, float, str]  # (start seconds, end seconds, text)


def clock(total: float, sep: str = ",") -> str:
    """``HH:MM:SS,mmm`` (SRT) or ``HH:MM:SS.mmm`` (VTT)."""
    total = max(0.0, float(total))
    millis = int(round((total - math.floor(total)) * 1000))
    whole = int(math.floor(total))
    if millis >= 1000:
        whole, millis = whole + 1, 0
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{millis:03d}"


def short_clock(total: Optional[float]) -> str:
    """``4:07`` or ``1:02:09`` for people."""
    if total is None:
        return "—"
    whole = int(max(0.0, float(total)))
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def plain_text(segments: Iterable[Segment]) -> str:
    return "\n".join(t.strip() for _, _, t in segments if t.strip()) + "\n"


def to_srt(segments: Sequence[Segment]) -> str:
    blocks = []
    for i, (start, end, text) in enumerate(s for s in segments if s[2].strip()):
        blocks.append(f"{i + 1}\n{clock(start)} --> {clock(end)}\n{text.strip()}\n")
    return "\n".join(blocks)


def to_vtt(segments: Sequence[Segment]) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, text in segments:
        if text.strip():
            blocks.append(f"{clock(start, '.')} --> {clock(end, '.')}\n{text.strip()}\n")
    return "\n".join(blocks)


def to_md(
    segments: Sequence[Segment],
    title: str,
    duration: Optional[float] = None,
    language: Optional[str] = None,
) -> str:
    head = [f"# {title}", ""]
    meta = []
    if duration:
        meta.append(f"Length: {short_clock(duration)}")
    if language:
        meta.append(f"Language: {language}")
    if meta:
        head += [" · ".join(meta), ""]
    body = [f"**[{short_clock(s)}]** {t.strip()}" for s, _, t in segments if t.strip()]
    return "\n".join(head) + "\n\n".join(body) + "\n"


def render(
    fmt: str,
    segments: Sequence[Segment],
    title: str = "Transcript",
    duration: Optional[float] = None,
    language: Optional[str] = None,
) -> str:
    if fmt == "srt":
        return to_srt(segments)
    if fmt == "vtt":
        return to_vtt(segments)
    if fmt == "md":
        return to_md(segments, title, duration, language)
    return plain_text(segments)

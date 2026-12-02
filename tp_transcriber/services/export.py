"""Export service — pure functions that serialise a transcript into various formats.

Each function accepts a full destination *path* (including the extension) and
writes the file, overwriting any existing content.  All functions raise on
failure so the caller can surface an error in the UI.

Supported formats
-----------------
- TXT  : verbatim transcript text, UTF-8
- MD   : Markdown document with YAML-ish header block + transcript body
- SRT  : SubRip subtitles (HH:MM:SS,mmm comma-decimal timestamps)
- VTT  : WebVTT subtitles (HH:MM:SS.mmm dot-decimal timestamps)
- DOCX : NOT implemented — python-docx is not in pyproject.toml dependencies.
         See HANDOFF note at the bottom of this file for the stretch-goal spec.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from tp_transcriber.models.entry import TranscriptionEntry


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _seconds_to_srt(total: float) -> str:
    """Return an SRT-style timestamp string ``HH:MM:SS,mmm``."""
    total = max(0.0, total)
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    seconds = int(total % 60)
    millis = round((total - math.floor(total)) * 1000)
    # Guard against rounding to 1000 ms
    if millis >= 1000:
        millis = 999
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _seconds_to_vtt(total: float) -> str:
    """Return a WebVTT-style timestamp string ``HH:MM:SS.mmm``."""
    return _seconds_to_srt(total).replace(",", ".")


def _format_duration(duration_sec: Optional[float]) -> str:
    """Human-readable ``HH:MM:SS`` or ``MM:SS`` for the MD header."""
    if duration_sec is None:
        return "unknown"
    total = max(0.0, duration_sec)
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    seconds = int(total % 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def export_txt(text: str, path: Path) -> None:
    """Write *text* verbatim to *path*, UTF-8.

    Args:
        text: The full transcript text.
        path: Destination file path (including extension).  Overwritten if it
              already exists.

    Raises:
        OSError: If the file cannot be written.
    """
    Path(path).write_text(text, encoding="utf-8")


def export_md(
    entry: TranscriptionEntry,
    text: str,
    path: Path,
) -> None:
    """Write a Markdown document to *path*.

    The document starts with a header block (entry name as H1, metadata as
    bullet list) followed by the transcript body in a monospace code block.

    Args:
        entry: The TranscriptionEntry whose metadata populates the header.
        text:  The full transcript text.
        path:  Destination file path (including extension).  Overwritten if it
               already exists.

    Raises:
        OSError: If the file cannot be written.
    """
    created = (
        entry.created_at.strftime("%Y-%m-%d %H:%M") if entry.created_at else "unknown"
    )

    lines: list[str] = [
        f"# {entry.name}",
        "",
        f"- **Source file:** {entry.source_filename}",
        f"- **Duration:** {_format_duration(entry.duration_sec)}",
        f"- **Language:** {entry.language or 'auto'}",
        f"- **Model:** {entry.model_size or 'unknown'}",
        f"- **Date:** {created}",
        "",
    ]

    if text.strip():
        lines += [
            "```",
            text.strip(),
            "```",
            "",
        ]
    else:
        lines += [
            "*No transcript content.*",
            "",
        ]

    Path(path).write_text("\n".join(lines), encoding="utf-8")


def export_srt(segments: list[dict] | None, path: Path) -> None:
    """Write a SubRip (.srt) subtitle file to *path*.

    Each segment dict must have ``"start"``, ``"end"`` (floats, seconds) and
    ``"text"`` (str) keys.  If *segments* is ``None`` or empty an empty file
    is written (valid, parseable SRT).

    Args:
        segments: List of segment dicts from the transcription result.
        path:     Destination file path (including extension).  Overwritten.

    Raises:
        OSError: If the file cannot be written.
    """
    if not segments:
        Path(path).write_text("", encoding="utf-8")
        return

    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_ts = _seconds_to_srt(float(seg["start"]))
        end_ts = _seconds_to_srt(float(seg["end"]))
        seg_text = str(seg.get("text", "")).strip()
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{seg_text}")

    Path(path).write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def export_vtt(segments: list[dict] | None, path: Path) -> None:
    """Write a WebVTT (.vtt) subtitle file to *path*.

    Starts with the mandatory ``WEBVTT`` header.  Each segment dict must have
    ``"start"``, ``"end"`` (floats, seconds) and ``"text"`` (str) keys.  If
    *segments* is ``None`` or empty a minimal valid VTT file (header only) is
    written.

    Args:
        segments: List of segment dicts from the transcription result.
        path:     Destination file path (including extension).  Overwritten.

    Raises:
        OSError: If the file cannot be written.
    """
    lines: list[str] = ["WEBVTT", ""]

    if segments:
        for idx, seg in enumerate(segments, start=1):
            start_ts = _seconds_to_vtt(float(seg["start"]))
            end_ts = _seconds_to_vtt(float(seg["end"]))
            seg_text = str(seg.get("text", "")).strip()
            lines += [
                str(idx),
                f"{start_ts} --> {end_ts}",
                seg_text,
                "",
            ]

    Path(path).write_text("\n".join(lines), encoding="utf-8")


def export_all_txt(
    items: list[tuple[TranscriptionEntry, str]],
    path: Path,
) -> int:
    """Write every transcript into ONE combined .txt file at *path*.

    Each transcript is preceded by a banner block with the entry name,
    source filename, and creation date so the sections are easy to scan
    or split later.  Entries whose sidecar text is empty are included
    with a "(no transcript content)" placeholder so the file faithfully
    reflects the whole library.

    Args:
        items: ``(entry, transcript_text)`` pairs, in the order they
               should appear in the file.
        path:  Destination file path (including extension).  Overwritten
               if it already exists.

    Returns:
        The number of entries written.

    Raises:
        OSError: If the file cannot be written.
    """
    rule = "=" * 78
    blocks: list[str] = []

    for entry, text in items:
        created = (
            entry.created_at.strftime("%Y-%m-%d %H:%M")
            if entry.created_at else "unknown date"
        )
        header = (
            f"{rule}\n"
            f"{entry.name}\n"
            f"{entry.source_filename}  |  {created}\n"
            f"{rule}"
        )
        body = text.strip() or "(no transcript content)"
        blocks.append(f"{header}\n\n{body}\n")

    Path(path).write_text("\n\n".join(blocks) + "\n" if blocks else "", encoding="utf-8")
    return len(items)


# ---------------------------------------------------------------------------
# DOCX — OPTIONAL (not implemented: python-docx is not in pyproject.toml)
# ---------------------------------------------------------------------------
# def export_docx(entry: TranscriptionEntry, text: str, path: Path) -> None:
#     ...
# See HANDOFF.md in this directory for the stretch-goal spec.


# ---------------------------------------------------------------------------
# __main__ smoke-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    """Quick smoke-test: exports a synthetic entry to a tmpdir, prints paths."""
    import tempfile
    from datetime import datetime

    # ── Synthetic data ──────────────────────────────────────────────────────
    entry = TranscriptionEntry(
        id=42,
        name="Q4 Strategy Meeting",
        source_filename="recording_03.wav",
        source_dir="/home/user/recordings",
        transcript_path="transcripts/42.txt",
        duration_sec=763.4,
        language="en",
        model_size="base",
        word_count=312,
        status="linked",
        created_at=datetime(2026, 5, 16, 14, 30, 0),
    )

    transcript_text = (
        "Yeah so on Q4, the priority is going to be retention. "
        "We're seeing churn at about 4.2% which is honestly higher "
        "than the model predicted. So the first thing we need to do "
        "is revisit our onboarding flow."
    )

    segments = [
        {"start": 0.0, "end": 4.8,
         "text": " Yeah so on Q4, the priority is going to be retention."},
        {"start": 4.8, "end": 11.2,
         "text": " We're seeing churn at about 4.2% which is honestly higher than the model predicted."},
        {"start": 11.2, "end": 18.6,
         "text": " So the first thing we need to do is revisit our onboarding flow."},
    ]

    # ── Export to a temporary directory ─────────────────────────────────────
    with tempfile.TemporaryDirectory(prefix="tp_export_test_") as tmpdir:
        base = Path(tmpdir)

        txt_path = base / "q4_meeting.txt"
        md_path  = base / "q4_meeting.md"
        srt_path = base / "q4_meeting.srt"
        vtt_path = base / "q4_meeting.vtt"

        export_txt(transcript_text, txt_path)
        export_md(entry, transcript_text, md_path)
        export_srt(segments, srt_path)
        export_vtt(segments, vtt_path)

        print("\n── TP Transcriber export smoke-test ──────────────────────────")
        for label, p in [("TXT", txt_path), ("MD", md_path),
                         ("SRT", srt_path), ("VTT", vtt_path)]:
            content = p.read_text(encoding="utf-8")
            print(f"\n[{label}]  {p}")
            print("─" * 60)
            print(content)

        print("\n── Empty-segments edge cases ─────────────────────────────────")
        empty_srt = base / "empty.srt"
        empty_vtt = base / "empty.vtt"
        export_srt(None, empty_srt)
        export_vtt([], empty_vtt)
        print(f"[SRT empty] {empty_srt!r}  size={empty_srt.stat().st_size} bytes")
        print(f"[VTT empty] {empty_vtt!r}  size={empty_vtt.stat().st_size} bytes")
        print(f"  VTT content: {empty_vtt.read_text()!r}")

        print("\n✓ All exports completed successfully.\n")

    # tmpdir is cleaned up here; we print the summary while still inside the
    # 'with' block above so the files exist when inspected.

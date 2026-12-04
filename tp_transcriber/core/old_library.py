"""One-time copy of version 1's saved transcripts into plain text files.

Version 1 kept every transcript in a library inside the app-data folder.
Version 2 has no library, so the first time it starts it copies each saved
transcript to ``Documents\\TP Transcripts\\<entry name>.txt``.  The old
library is only read, never changed or deleted.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from tp_transcriber.config import (
    EXPORT_MARKER_PATH,
    OLD_DB_PATH,
    OLD_TRANSCRIPTS_DIR,
    OLD_TRANSCRIPTS_EXPORT_DIR,
)
from tp_transcriber.core.naming import free_path, safe_stem

log = logging.getLogger(__name__)


def _entries(db_path: Path) -> list[tuple[int, str, str, str]]:
    """(id, name, source file name, transcript path) for each saved entry."""
    if not db_path.exists():
        return []
    uri = db_path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        rows = conn.execute(
            "SELECT id, name, source_filename, transcript_path FROM entries ORDER BY id"
        ).fetchall()
    return [(int(r[0]), str(r[1] or ""), str(r[2] or ""), str(r[3] or "")) for r in rows]


def copy_old_transcripts(
    db_path: Path = OLD_DB_PATH,
    transcripts_dir: Path = OLD_TRANSCRIPTS_DIR,
    dest: Path = OLD_TRANSCRIPTS_EXPORT_DIR,
    marker: Path = EXPORT_MARKER_PATH,
) -> int:
    """Copy old transcripts once.  Returns how many were copied (0 if done before)."""
    if marker.exists():
        return 0
    copied: list[str] = []
    seen: set[Path] = set()
    try:
        entries = _entries(db_path)
    except Exception as exc:  # noqa: BLE001
        log.warning("old library unreadable: %s", exc)
        entries = []

    def _copy(src: Path, stem: str) -> None:
        text = src.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            return
        dest.mkdir(parents=True, exist_ok=True)
        out = free_path(dest, safe_stem(stem), ".txt")
        with open(out, "x", encoding="utf-8") as fh:
            fh.write(text)
        copied.append(f"{src} -> {out}")

    for entry_id, name, source, tpath in entries:
        src = Path(tpath) if tpath else transcripts_dir / f"{entry_id}.txt"
        if not src.is_file():
            src = transcripts_dir / f"{entry_id}.txt"
        if not src.is_file():
            continue
        seen.add(src.resolve())
        try:
            _copy(src, name or Path(source).stem or f"Transcript {entry_id}")
        except OSError as exc:
            log.warning("couldn't copy %s: %s", src, exc)

    # Any transcript file the library list lost track of.
    if transcripts_dir.is_dir():
        for src in sorted(transcripts_dir.glob("*.txt")):
            if src.resolve() in seen:
                continue
            try:
                _copy(src, f"Old transcript {src.stem}")
            except OSError as exc:
                log.warning("couldn't copy %s: %s", src, exc)

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        f"Old library checked on {datetime.now():%Y-%m-%d %H:%M}.\n"
        f"{len(copied)} transcripts copied to {dest}.\n"
        "The old library files were left where they were.\n\n"
        + "\n".join(copied) + "\n",
        encoding="utf-8",
    )
    log.info("old library: copied %d transcripts to %s", len(copied), dest)
    return len(copied)

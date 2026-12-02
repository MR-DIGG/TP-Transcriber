"""Global library content search.

Scans the persisted transcript text (``.txt`` sidecar files) of a collection
of :class:`TranscriptionEntry` rows and returns the ids of every entry
whose transcript contains a given substring.

Design notes
------------
* Case-insensitive: ``str.casefold()`` is used so non-ASCII inputs
  ("İstanbul" vs "istanbul") match correctly.
* Whole-substring (no regex, no fuzzy match) — keeps the predictability
  the UI promises ("docs that have the text") and avoids exposing the
  user to regex-escape footguns from the search box.
* I/O is best-effort.  A missing or unreadable transcript file is treated
  as "no match" so that a single bad sidecar can't break the whole
  search.  Errors are logged at debug level for diagnosability.
* Pure function: no Qt imports, no module-level state.  The UI layer is
  expected to call this from a controller slot — the search runs
  synchronously on the GUI thread, which is fine because reading a few
  hundred small text files takes only milliseconds.  A future patch can
  wrap this in a QThread if libraries grow into the thousands.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable

from tp_transcriber.models.entry import TranscriptionEntry

log = logging.getLogger(__name__)


def search_entries(
    query: str,
    entries: Iterable[TranscriptionEntry],
) -> list[int]:
    """Return the ids of entries whose transcript text contains *query*.

    Args:
        query:    The search phrase.  Leading/trailing whitespace is
                  stripped.  Empty / whitespace-only queries return an
                  empty list (callers should special-case "no query" and
                  not invoke this function).
        entries:  Any iterable of :class:`TranscriptionEntry`.  Entries
                  without an ``id`` or without a readable
                  ``transcript_path`` are silently skipped.

    Returns:
        A list of entry ids (ints) for which the transcript text contains
        *query* as a case-insensitive substring.  Order follows the input
        iterable.  Each id appears at most once even if the query occurs
        multiple times in the transcript.
    """
    needle = (query or "").strip()
    if not needle:
        return []
    needle_cf = needle.casefold()

    matches: list[int] = []
    for entry in entries:
        if entry.id is None:
            continue
        text = _read_transcript_text(entry)
        if text is None:
            continue
        if needle_cf in text.casefold():
            matches.append(entry.id)
    return matches


def count_matches(query: str, entry: TranscriptionEntry) -> int:
    """Return the count of (non-overlapping) occurrences of *query* in *entry*.

    Returns 0 if the entry has no transcript, the query is empty, or the
    query does not appear.  Useful for ranking / surfacing hit counts in
    the UI in a future patch.  Not used by the current search flow.
    """
    needle = (query or "").strip()
    if not needle:
        return 0
    text = _read_transcript_text(entry)
    if text is None:
        return 0
    return text.casefold().count(needle.casefold())


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_transcript_text(entry: TranscriptionEntry) -> str | None:
    """Best-effort read of an entry's transcript sidecar.

    Returns ``None`` if the file does not exist, is unreadable, or the
    entry has no ``transcript_path`` set.  Never raises.
    """
    path_str = (entry.transcript_path or "").strip()
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8")
    except OSError as exc:
        log.debug("content_search: skipped %s (%s)", p, exc)
        return None
    except UnicodeDecodeError:
        # Fall back to a lenient decode so a stray binary byte doesn't
        # take a whole entry out of search results.
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

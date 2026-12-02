"""Tests for tp_transcriber.services.content_search.

Each test materialises a tiny corpus of transcript .txt files in a
tmp_path and constructs lightweight :class:`TranscriptionEntry` rows
pointing at them.  The DB is not involved — the service operates on
already-loaded entry objects.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.services.content_search import (
    count_matches,
    search_entries,
)


def _entry(
    eid: int,
    transcript_path: Path | str,
    name: str = "Sample",
    source_filename: str = "x.wav",
) -> TranscriptionEntry:
    return TranscriptionEntry(
        id=eid,
        name=name,
        source_filename=source_filename,
        source_dir="/tmp/recs",
        transcript_path=str(transcript_path),
        duration_sec=10.0,
        language="en",
        model_size="base",
        word_count=10,
        status="linked",
    )


def _write(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# search_entries
# ---------------------------------------------------------------------------

class TestSearchEntries:
    def test_empty_query_returns_empty(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "anything")
        e = _entry(1, p)
        assert search_entries("", [e]) == []
        assert search_entries("   ", [e]) == []

    def test_substring_match(self, tmp_path: Path) -> None:
        p1 = _write(tmp_path, "1.txt", "the quick brown fox")
        p2 = _write(tmp_path, "2.txt", "totally unrelated content")
        e1, e2 = _entry(1, p1), _entry(2, p2)
        assert search_entries("brown", [e1, e2]) == [1]
        assert search_entries("unrelated", [e1, e2]) == [2]

    def test_match_is_case_insensitive(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "The Quick Brown Fox")
        e = _entry(1, p)
        assert search_entries("brown", [e]) == [1]
        assert search_entries("BROWN", [e]) == [1]
        assert search_entries("BrOwN", [e]) == [1]

    def test_phrase_match(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "we discussed the quarterly results in detail")
        e = _entry(1, p)
        assert search_entries("quarterly results", [e]) == [1]
        # Word order matters — substring search, not fuzzy
        assert search_entries("results quarterly", [e]) == []

    def test_no_match_returns_empty(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "nothing here matches")
        assert search_entries("missing", [_entry(1, p)]) == []

    def test_preserves_input_order(self, tmp_path: Path) -> None:
        for i, body in enumerate(["alpha beta", "beta gamma", "gamma alpha"], start=1):
            _write(tmp_path, f"{i}.txt", body)
        entries = [
            _entry(i, tmp_path / f"{i}.txt")
            for i in (3, 1, 2)
        ]
        # All three contain "a"; result order should mirror input order.
        assert search_entries("a", entries) == [3, 1, 2]

    def test_skips_entry_without_id(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "hello world")
        e = _entry(1, p)
        e.id = None  # type: ignore[assignment]
        assert search_entries("hello", [e]) == []

    def test_skips_missing_transcript_file(self, tmp_path: Path) -> None:
        ghost = tmp_path / "ghost.txt"  # not created
        e = _entry(1, ghost)
        # Should NOT raise; entry simply doesn't match.
        assert search_entries("anything", [e]) == []

    def test_skips_entry_with_empty_transcript_path(self, tmp_path: Path) -> None:
        e = _entry(1, "")
        assert search_entries("anything", [e]) == []

    def test_unicode_match(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "naïve résumé café")
        e = _entry(1, p)
        assert search_entries("résumé", [e]) == [1]
        assert search_entries("RÉSUMÉ", [e]) == [1]

    def test_each_entry_returned_at_most_once(self, tmp_path: Path) -> None:
        # Query occurs many times in a single transcript.
        p = _write(tmp_path, "1.txt", "alpha alpha alpha alpha alpha")
        assert search_entries("alpha", [_entry(1, p)]) == [1]


# ---------------------------------------------------------------------------
# count_matches
# ---------------------------------------------------------------------------

class TestCountMatches:
    def test_counts_occurrences(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "alpha alpha beta alpha")
        assert count_matches("alpha", _entry(1, p)) == 3

    def test_zero_for_no_match(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "no occurrences here")
        assert count_matches("xyz", _entry(1, p)) == 0

    def test_zero_for_missing_file(self, tmp_path: Path) -> None:
        ghost = tmp_path / "ghost.txt"
        assert count_matches("x", _entry(1, ghost)) == 0

    def test_zero_for_empty_query(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "1.txt", "any body")
        assert count_matches("", _entry(1, p)) == 0

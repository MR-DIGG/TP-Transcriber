"""Tests for tp_transcriber.models.db and EntryStore.

Each test uses a fresh temporary SQLite file via the ``db_path`` fixture so
that tests are fully isolated and do not touch the real application database.

Monkeypatching strategy
-----------------------
The module-level functions in db.py accept an optional ``path`` kwarg.
EntryStore takes a ``db_path`` constructor argument.  Neither approach
requires monkeypatching ``config.DB_PATH`` — we just pass the temp path
directly.  This keeps the tests self-contained and avoids import-order
issues with module-level constants.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tp_transcriber.models.db import (
    EntryStore,
    delete_entry,
    find_by_hash,
    find_by_source,
    init_db,
    insert_entry,
    list_entries,
    rename_entry,
    update_entry,
    update_status,
)
from tp_transcriber.models.entry import TranscriptionEntry


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """Return a path to an initialised temporary SQLite file."""
    path = tmp_path / "test_entries.sqlite"
    init_db(path)
    return path


def _make_entry(
    name: str = "Test Entry",
    source_filename: str = "test.wav",
    source_dir: str = "/tmp/recordings",
    transcript_path: str = "transcripts/1.txt",
    file_hash: str | None = None,
    status: str = "linked",
) -> TranscriptionEntry:
    """Helper that builds a TranscriptionEntry without hitting the DB."""
    return TranscriptionEntry(
        name=name,
        source_filename=source_filename,
        source_dir=source_dir,
        transcript_path=transcript_path,
        file_hash=file_hash,
        duration_sec=42.0,
        language="en",
        model_size="base",
        word_count=10,
        status=status,
    )


# ---------------------------------------------------------------------------
# init_db
# ---------------------------------------------------------------------------

class TestInitDb:
    def test_creates_file(self, tmp_path: Path) -> None:
        path = tmp_path / "new.sqlite"
        assert not path.exists()
        init_db(path)
        assert path.exists()

    def test_idempotent(self, tmp_path: Path) -> None:
        """Calling init_db twice must not raise or corrupt the file."""
        path = tmp_path / "idem.sqlite"
        init_db(path)
        init_db(path)  # second call — no exception expected


# ---------------------------------------------------------------------------
# insert + list
# ---------------------------------------------------------------------------

class TestInsertAndList:
    def test_insert_returns_id(self, db_path: Path) -> None:
        entry = _make_entry()
        row_id = insert_entry(entry, db_path)
        assert isinstance(row_id, int)
        assert row_id >= 1

    def test_list_empty(self, db_path: Path) -> None:
        assert list_entries(db_path) == []

    def test_list_after_insert(self, db_path: Path) -> None:
        e1 = _make_entry(name="Alpha")
        e2 = _make_entry(name="Beta", source_filename="b.wav")
        insert_entry(e1, db_path)
        insert_entry(e2, db_path)
        rows = list_entries(db_path)
        assert len(rows) == 2

    def test_list_order_newest_first(self, db_path: Path) -> None:
        """Entries must be returned newest (highest id) first."""
        for name in ("First", "Second", "Third"):
            insert_entry(_make_entry(name=name), db_path)
        rows = list_entries(db_path)
        names = [r.name for r in rows]
        assert names == ["Third", "Second", "First"]

    def test_insert_preserves_fields(self, db_path: Path) -> None:
        entry = _make_entry(
            name="My Entry",
            source_filename="audio.wav",
            source_dir="/home/user/recs",
            transcript_path="transcripts/99.txt",
            file_hash="abc123",
            status="missing",
        )
        row_id = insert_entry(entry, db_path)
        rows = list_entries(db_path)
        assert len(rows) == 1
        stored = rows[0]
        assert stored.id == row_id
        assert stored.name == "My Entry"
        assert stored.source_filename == "audio.wav"
        assert stored.source_dir == "/home/user/recs"
        assert stored.transcript_path == "transcripts/99.txt"
        assert stored.file_hash == "abc123"
        assert stored.status == "missing"
        assert stored.duration_sec == pytest.approx(42.0)

    def test_timestamps_populated(self, db_path: Path) -> None:
        insert_entry(_make_entry(), db_path)
        row = list_entries(db_path)[0]
        assert row.created_at is not None
        assert row.updated_at is not None


# ---------------------------------------------------------------------------
# update_status
# ---------------------------------------------------------------------------

class TestUpdateStatus:
    def test_changes_status(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(status="linked"), db_path)
        update_status(row_id, "missing", db_path)
        rows = list_entries(db_path)
        assert rows[0].status == "missing"

    def test_touches_updated_at(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(), db_path)
        before = list_entries(db_path)[0].updated_at
        update_status(row_id, "modified", db_path)
        after = list_entries(db_path)[0].updated_at
        # Both should be populated; after >= before
        assert after is not None
        assert before is not None
        assert after >= before


# ---------------------------------------------------------------------------
# rename_entry
# ---------------------------------------------------------------------------

class TestRenameEntry:
    def test_changes_name(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(name="Old Name"), db_path)
        rename_entry(row_id, "New Name", db_path)
        rows = list_entries(db_path)
        assert rows[0].name == "New Name"

    def test_other_fields_unchanged(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(source_filename="orig.wav"), db_path)
        rename_entry(row_id, "Whatever", db_path)
        stored = list_entries(db_path)[0]
        assert stored.source_filename == "orig.wav"


# ---------------------------------------------------------------------------
# update_entry
# ---------------------------------------------------------------------------

class TestUpdateEntry:
    def test_updates_all_mutable_fields(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(), db_path)
        original = list_entries(db_path)[0]

        modified = TranscriptionEntry(
            id=original.id,
            name="Updated Name",
            source_filename="new_source.wav",
            source_dir="/other/dir",
            transcript_path="transcripts/999.txt",
            file_hash="deadbeef",
            duration_sec=120.5,
            language="fr",
            model_size="small",
            word_count=500,
            status="modified",
        )
        update_entry(modified, db_path)
        stored = list_entries(db_path)[0]

        assert stored.name == "Updated Name"
        assert stored.source_filename == "new_source.wav"
        assert stored.source_dir == "/other/dir"
        assert stored.transcript_path == "transcripts/999.txt"
        assert stored.file_hash == "deadbeef"
        assert stored.duration_sec == pytest.approx(120.5)
        assert stored.language == "fr"
        assert stored.model_size == "small"
        assert stored.word_count == 500
        assert stored.status == "modified"

    def test_raises_without_id(self, db_path: Path) -> None:
        entry = _make_entry()  # id is None
        with pytest.raises(ValueError, match="id"):
            update_entry(entry, db_path)


# ---------------------------------------------------------------------------
# delete_entry
# ---------------------------------------------------------------------------

class TestDeleteEntry:
    def test_removes_row(self, db_path: Path) -> None:
        row_id = insert_entry(_make_entry(), db_path)
        assert len(list_entries(db_path)) == 1
        delete_entry(row_id, db_path)
        assert list_entries(db_path) == []

    def test_delete_nonexistent_is_silent(self, db_path: Path) -> None:
        # Deleting an id that doesn't exist should not raise.
        delete_entry(9999, db_path)


# ---------------------------------------------------------------------------
# find_by_source
# ---------------------------------------------------------------------------

class TestFindBySource:
    def test_found(self, db_path: Path) -> None:
        entry = _make_entry(source_filename="meeting.wav", source_dir="/recs")
        insert_entry(entry, db_path)
        result = find_by_source("meeting.wav", "/recs", db_path)
        assert result is not None
        assert result.name == entry.name

    def test_not_found_wrong_filename(self, db_path: Path) -> None:
        insert_entry(_make_entry(source_filename="a.wav", source_dir="/recs"), db_path)
        assert find_by_source("b.wav", "/recs", db_path) is None

    def test_not_found_wrong_dir(self, db_path: Path) -> None:
        insert_entry(_make_entry(source_filename="a.wav", source_dir="/recs"), db_path)
        assert find_by_source("a.wav", "/other", db_path) is None

    def test_not_found_empty_db(self, db_path: Path) -> None:
        assert find_by_source("x.wav", "/dir", db_path) is None

    def test_returns_most_recent_on_duplicate(self, db_path: Path) -> None:
        """If two rows share the same source, the newest is returned."""
        insert_entry(_make_entry(name="Old", source_filename="dup.wav", source_dir="/d"), db_path)
        insert_entry(_make_entry(name="New", source_filename="dup.wav", source_dir="/d"), db_path)
        result = find_by_source("dup.wav", "/d", db_path)
        assert result is not None
        assert result.name == "New"


# ---------------------------------------------------------------------------
# find_by_hash
# ---------------------------------------------------------------------------

class TestFindByHash:
    def test_found(self, db_path: Path) -> None:
        entry = _make_entry(file_hash="cafebabe")
        insert_entry(entry, db_path)
        result = find_by_hash("cafebabe", db_path)
        assert result is not None
        assert result.file_hash == "cafebabe"

    def test_not_found(self, db_path: Path) -> None:
        insert_entry(_make_entry(file_hash="aaa"), db_path)
        assert find_by_hash("bbb", db_path) is None

    def test_null_hash_not_matched(self, db_path: Path) -> None:
        """A None file_hash must NOT match any hash query."""
        insert_entry(_make_entry(file_hash=None), db_path)
        assert find_by_hash("anything", db_path) is None

    def test_not_found_empty_db(self, db_path: Path) -> None:
        assert find_by_hash("xyz", db_path) is None


# ---------------------------------------------------------------------------
# EntryStore
# ---------------------------------------------------------------------------

class TestEntryStore:
    def test_init_creates_db(self, tmp_path: Path) -> None:
        path = tmp_path / "store.sqlite"
        store = EntryStore(db_path=path)
        assert path.exists()

    def test_insert_and_list(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        entry = _make_entry(name="Store Test")
        row_id = store.insert(entry)
        assert isinstance(row_id, int)
        rows = store.list_all()
        assert len(rows) == 1
        assert rows[0].name == "Store Test"

    def test_update(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        row_id = store.insert(_make_entry())
        rows = store.list_all()
        modified = TranscriptionEntry(
            id=row_id,
            name="Changed",
            source_filename=rows[0].source_filename,
            source_dir=rows[0].source_dir,
            transcript_path=rows[0].transcript_path,
            status="missing",
        )
        store.update(modified)
        stored = store.list_all()[0]
        assert stored.name == "Changed"
        assert stored.status == "missing"

    def test_update_status(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        row_id = store.insert(_make_entry(status="linked"))
        store.update_status(row_id, "missing")
        assert store.list_all()[0].status == "missing"

    def test_rename(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        row_id = store.insert(_make_entry(name="Before"))
        store.rename(row_id, "After")
        assert store.list_all()[0].name == "After"

    def test_delete(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        row_id = store.insert(_make_entry())
        store.delete(row_id)
        assert store.list_all() == []

    def test_find_by_source(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        store.insert(_make_entry(source_filename="find_me.wav", source_dir="/x"))
        result = store.find_by_source("find_me.wav", "/x")
        assert result is not None
        assert result.source_filename == "find_me.wav"

    def test_find_by_hash(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "s.sqlite")
        store.insert(_make_entry(file_hash="deadbeef00"))
        result = store.find_by_hash("deadbeef00")
        assert result is not None
        assert result.file_hash == "deadbeef00"

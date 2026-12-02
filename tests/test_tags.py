"""Tests for the tagging system in tp_transcriber.models.db.

Mirrors the test_db.py style: each test uses a fresh temporary SQLite file
created via the ``db_path`` fixture so tests are isolated and never touch
the real application database.

Covered behaviours:
* Schema migration is idempotent (init_db can run twice).
* Create / list / rename / delete tags and tag groups.
* Case-insensitive uniqueness on tag and group names.
* get_or_create_tag returns the same row on repeated calls.
* tag_entry / untag_entry / list_tags_for_entry round-trips.
* list_entry_ids_for_tag and _for_group return the right entries.
* Deleting a tag CASCADEs through entry_tags (FK ON DELETE CASCADE).
* Deleting an entry CASCADEs through entry_tags (FK ON DELETE CASCADE).
* Deleting a group SETs NULL on member tags (FK ON DELETE SET NULL).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tp_transcriber.models.db import (
    EntryStore,
    assign_tag_to_group,
    create_group,
    create_tag,
    delete_entry,
    delete_group,
    delete_tag,
    get_or_create_tag,
    init_db,
    insert_entry,
    list_entry_ids_for_group,
    list_entry_ids_for_tag,
    list_groups,
    list_tags,
    list_tags_for_entry,
    rename_group,
    rename_tag,
    tag_entry,
    untag_entry,
)
from tp_transcriber.models.entry import TranscriptionEntry


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """Initialised temp SQLite file scoped to one test."""
    path = tmp_path / "test_tags.sqlite"
    init_db(path)
    return path


def _make_entry(name: str = "Sample", source_filename: str = "x.wav") -> TranscriptionEntry:
    return TranscriptionEntry(
        name=name,
        source_filename=source_filename,
        source_dir="/tmp/recs",
        transcript_path="transcripts/1.txt",
        duration_sec=10.0,
        language="en",
        model_size="base",
        word_count=10,
        status="linked",
    )


# ---------------------------------------------------------------------------
# Migration idempotency — the new tag tables must coexist with existing data
# ---------------------------------------------------------------------------

class TestMigration:
    def test_init_db_idempotent_with_tag_tables(self, tmp_path: Path) -> None:
        path = tmp_path / "idem.sqlite"
        init_db(path)
        # Insert a tag, then re-run init_db — the tag must survive.
        tag_id = create_tag("alpha", None, path)
        init_db(path)
        all_tags = list_tags(path)
        assert any(t.id == tag_id and t.name == "alpha" for t in all_tags)


# ---------------------------------------------------------------------------
# Tag groups
# ---------------------------------------------------------------------------

class TestTagGroups:
    def test_create_and_list(self, db_path: Path) -> None:
        gid = create_group("Project", db_path)
        groups = list_groups(db_path)
        assert len(groups) == 1
        assert groups[0].id == gid
        assert groups[0].name == "Project"

    def test_unique_case_insensitive(self, db_path: Path) -> None:
        create_group("Priority", db_path)
        with pytest.raises(Exception):
            create_group("priority", db_path)

    def test_rename(self, db_path: Path) -> None:
        gid = create_group("Old", db_path)
        rename_group(gid, "New", db_path)
        assert list_groups(db_path)[0].name == "New"

    def test_delete_sets_member_tags_to_ungrouped(self, db_path: Path) -> None:
        gid = create_group("Project", db_path)
        tid = create_tag("q4", gid, db_path)
        # Confirm setup
        before = [t for t in list_tags(db_path) if t.id == tid][0]
        assert before.group_id == gid
        # Delete the group → member tag.group_id should become NULL
        delete_group(gid, db_path)
        after = [t for t in list_tags(db_path) if t.id == tid][0]
        assert after.group_id is None


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------

class TestTags:
    def test_create_and_list(self, db_path: Path) -> None:
        tid = create_tag("urgent", None, db_path)
        tags = list_tags(db_path)
        assert len(tags) == 1
        assert tags[0].id == tid
        assert tags[0].name == "urgent"
        assert tags[0].group_id is None

    def test_unique_case_insensitive(self, db_path: Path) -> None:
        create_tag("urgent", None, db_path)
        with pytest.raises(Exception):
            create_tag("URGENT", None, db_path)

    def test_get_or_create_returns_existing(self, db_path: Path) -> None:
        original_id = create_tag("dup", None, db_path)
        same = get_or_create_tag("DUP", None, db_path)  # case-insensitive match
        assert same.id == original_id

    def test_get_or_create_creates_when_missing(self, db_path: Path) -> None:
        tag = get_or_create_tag("fresh", None, db_path)
        assert tag.id is not None
        assert tag.name == "fresh"

    def test_rename(self, db_path: Path) -> None:
        tid = create_tag("before", None, db_path)
        rename_tag(tid, "after", db_path)
        assert list_tags(db_path)[0].name == "after"

    def test_assign_to_group(self, db_path: Path) -> None:
        gid = create_group("Project", db_path)
        tid = create_tag("q4", None, db_path)
        assign_tag_to_group(tid, gid, db_path)
        stored = [t for t in list_tags(db_path) if t.id == tid][0]
        assert stored.group_id == gid

    def test_ungroup_tag(self, db_path: Path) -> None:
        gid = create_group("Project", db_path)
        tid = create_tag("q4", gid, db_path)
        assign_tag_to_group(tid, None, db_path)
        stored = [t for t in list_tags(db_path) if t.id == tid][0]
        assert stored.group_id is None

    def test_delete_removes_tag(self, db_path: Path) -> None:
        tid = create_tag("to-delete", None, db_path)
        delete_tag(tid, db_path)
        assert list_tags(db_path) == []


# ---------------------------------------------------------------------------
# entry_tags — the join table
# ---------------------------------------------------------------------------

class TestEntryTagJoin:
    def test_tag_and_untag_entry(self, db_path: Path) -> None:
        eid = insert_entry(_make_entry(), db_path)
        tid = create_tag("urgent", None, db_path)
        tag_entry(eid, tid, db_path)

        attached = list_tags_for_entry(eid, db_path)
        assert len(attached) == 1
        assert attached[0].id == tid

        untag_entry(eid, tid, db_path)
        assert list_tags_for_entry(eid, db_path) == []

    def test_tag_entry_is_idempotent(self, db_path: Path) -> None:
        """Calling tag_entry twice should not raise nor duplicate the row."""
        eid = insert_entry(_make_entry(), db_path)
        tid = create_tag("dup-attach", None, db_path)
        tag_entry(eid, tid, db_path)
        tag_entry(eid, tid, db_path)  # second call — must be a no-op
        assert len(list_tags_for_entry(eid, db_path)) == 1

    def test_untag_nonexistent_is_silent(self, db_path: Path) -> None:
        # No exception when the pairing doesn't exist
        untag_entry(9999, 9999, db_path)

    def test_list_entry_ids_for_tag(self, db_path: Path) -> None:
        eid1 = insert_entry(_make_entry(name="A"), db_path)
        eid2 = insert_entry(_make_entry(name="B"), db_path)
        eid3 = insert_entry(_make_entry(name="C"), db_path)
        tid = create_tag("shared", None, db_path)
        tag_entry(eid1, tid, db_path)
        tag_entry(eid3, tid, db_path)
        # Only A and C should be reported
        ids = set(list_entry_ids_for_tag(tid, db_path))
        assert ids == {eid1, eid3}
        assert eid2 not in ids

    def test_list_entry_ids_for_group(self, db_path: Path) -> None:
        eid1 = insert_entry(_make_entry(name="A"), db_path)
        eid2 = insert_entry(_make_entry(name="B"), db_path)
        eid3 = insert_entry(_make_entry(name="C"), db_path)

        gid = create_group("Priority", db_path)
        t_hot = create_tag("hot", gid, db_path)
        t_cold = create_tag("cold", gid, db_path)
        t_off = create_tag("off-group", None, db_path)

        tag_entry(eid1, t_hot, db_path)
        tag_entry(eid2, t_cold, db_path)
        tag_entry(eid3, t_off, db_path)

        ids = set(list_entry_ids_for_group(gid, db_path))
        # eid3 carries the off-group tag — it must NOT match
        assert ids == {eid1, eid2}

    def test_entry_with_two_tags_in_same_group_appears_once(
        self, db_path: Path
    ) -> None:
        eid = insert_entry(_make_entry(), db_path)
        gid = create_group("Project", db_path)
        t1 = create_tag("alpha", gid, db_path)
        t2 = create_tag("beta", gid, db_path)
        tag_entry(eid, t1, db_path)
        tag_entry(eid, t2, db_path)
        ids = list_entry_ids_for_group(gid, db_path)
        assert ids == [eid]  # DISTINCT


# ---------------------------------------------------------------------------
# Cascading deletes
# ---------------------------------------------------------------------------

class TestCascades:
    def test_delete_tag_detaches_from_entries(self, db_path: Path) -> None:
        eid = insert_entry(_make_entry(), db_path)
        tid = create_tag("doomed", None, db_path)
        tag_entry(eid, tid, db_path)
        # Sanity
        assert len(list_tags_for_entry(eid, db_path)) == 1
        # Delete the tag — the entry_tags row must vanish too
        delete_tag(tid, db_path)
        assert list_tags_for_entry(eid, db_path) == []

    def test_delete_entry_detaches_tags(self, db_path: Path) -> None:
        eid = insert_entry(_make_entry(), db_path)
        tid = create_tag("orphan", None, db_path)
        tag_entry(eid, tid, db_path)
        # Delete the entry — the entry_tags row must vanish too;
        # the tag itself survives.
        delete_entry(eid, db_path)
        assert list_entry_ids_for_tag(tid, db_path) == []
        assert any(t.id == tid for t in list_tags(db_path))


# ---------------------------------------------------------------------------
# EntryStore façade — sanity check that the new methods are reachable
# ---------------------------------------------------------------------------

class TestEntryStoreTags:
    def test_create_and_tag_via_store(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "store.sqlite")
        eid = store.insert(_make_entry())
        tag = store.get_or_create_tag("via-store")
        assert tag.id is not None
        store.tag_entry(eid, tag.id)
        attached = store.list_tags_for_entry(eid)
        assert [t.name for t in attached] == ["via-store"]

    def test_group_workflow_via_store(self, tmp_path: Path) -> None:
        store = EntryStore(db_path=tmp_path / "store.sqlite")
        gid = store.create_group("Priority")
        t1 = store.get_or_create_tag("hot", group_id=gid)
        # get_or_create on an existing tag preserves its group_id —
        # use assign to move it instead.
        store.assign_tag_to_group(t1.id, gid)  # type: ignore[arg-type]
        groups = store.list_groups()
        assert [g.name for g in groups] == ["Priority"]
        tags = store.list_tags()
        assert any(t.name == "hot" and t.group_id == gid for t in tags)

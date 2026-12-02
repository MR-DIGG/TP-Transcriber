"""SQLite layer for transcription entries.

Phase 2 of the build. The schema lives here so migrations are diff-friendly.

Public functions
----------------
init_db()             -- idempotent, safe to call on every startup
insert_entry()        -- insert and return new row id
list_entries()        -- all rows, newest first
find_by_source()      -- lookup by filename + directory
find_by_hash()        -- lookup by file SHA-256
update_entry()        -- full-row update (except id / created_at)
update_status()       -- targeted status-only update
rename_entry()        -- targeted name-only update
delete_entry()        -- hard delete

EntryStore class wraps all of the above as instance methods so the UI can
hold a single object and pass it around without importing this module directly.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from tp_transcriber.config import DB_PATH
from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.models.tag import Tag, TagGroup

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_dir      TEXT NOT NULL,
    file_hash       TEXT,
    duration_sec    REAL,
    language        TEXT,
    model_size      TEXT,
    word_count      INTEGER,
    transcript_path TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'linked',
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_source_filename ON entries(source_filename);
CREATE INDEX IF NOT EXISTS idx_file_hash       ON entries(file_hash);

-- ── Tagging system (additive migration) ──────────────────────────────────
-- Three tables: tag_groups (optional collections), tags (the flat labels
-- users attach to entries), and entry_tags (M:N join).
-- All DDL is IF NOT EXISTS so init_db remains idempotent on upgrade.

CREATE TABLE IF NOT EXISTS tag_groups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE COLLATE NOCASE,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tags (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE COLLATE NOCASE,
    group_id        INTEGER,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (group_id) REFERENCES tag_groups(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS entry_tags (
    entry_id        INTEGER NOT NULL,
    tag_id          INTEGER NOT NULL,
    PRIMARY KEY (entry_id, tag_id),
    FOREIGN KEY (entry_id) REFERENCES entries(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id)   REFERENCES tags(id)    ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_entry_tags_entry ON entry_tags(entry_id);
CREATE INDEX IF NOT EXISTS idx_entry_tags_tag   ON entry_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_tags_group       ON tags(group_id);
"""


def init_db(path: Path = DB_PATH) -> None:
    """Create the database file and tables if they don't already exist.

    Safe to call on every startup — all DDL statements use IF NOT EXISTS.
    Also ensures the parent directory tree is present.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)


@contextmanager
def connect(path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    """Context manager that yields a committed, closed connection.

    Enables ``PRAGMA foreign_keys=ON`` on every connection so the
    ``entry_tags`` join table actually CASCADEs deletions of entries
    (SQLite defaults to off, despite the FOREIGN KEY syntax being
    accepted).
    """
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Write operations
# ---------------------------------------------------------------------------

def insert_entry(entry: TranscriptionEntry, path: Path = DB_PATH) -> int:
    """Insert *entry* and return the new auto-assigned row id."""
    with connect(path) as conn:
        cur = conn.execute(
            """
            INSERT INTO entries (
                name, source_filename, source_dir, file_hash,
                duration_sec, language, model_size, word_count,
                transcript_path, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry.name,
                entry.source_filename,
                entry.source_dir,
                entry.file_hash,
                entry.duration_sec,
                entry.language,
                entry.model_size,
                entry.word_count,
                entry.transcript_path,
                entry.status,
            ),
        )
        return cur.lastrowid  # type: ignore[return-value]


def update_entry(entry: TranscriptionEntry, path: Path = DB_PATH) -> None:
    """Write all mutable fields of *entry* back to the DB.

    Requires ``entry.id`` to be set.  Touches ``updated_at`` automatically.
    Does NOT overwrite ``created_at``.
    """
    if entry.id is None:
        raise ValueError("Cannot update an entry without an id.")
    with connect(path) as conn:
        conn.execute(
            """
            UPDATE entries SET
                name            = ?,
                source_filename = ?,
                source_dir      = ?,
                file_hash       = ?,
                duration_sec    = ?,
                language        = ?,
                model_size      = ?,
                word_count      = ?,
                transcript_path = ?,
                status          = ?,
                updated_at      = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                entry.name,
                entry.source_filename,
                entry.source_dir,
                entry.file_hash,
                entry.duration_sec,
                entry.language,
                entry.model_size,
                entry.word_count,
                entry.transcript_path,
                entry.status,
                entry.id,
            ),
        )


def update_status(entry_id: int, status: str, path: Path = DB_PATH) -> None:
    """Targeted status-only update. Prefer ``update_entry`` for bulk changes."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE entries SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, entry_id),
        )


def rename_entry(entry_id: int, new_name: str, path: Path = DB_PATH) -> None:
    """Targeted name-only update. Prefer ``update_entry`` for bulk changes."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE entries SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_name, entry_id),
        )


def delete_entry(entry_id: int, path: Path = DB_PATH) -> None:
    """Hard-delete the row with *entry_id*. Does NOT remove sidecar files."""
    with connect(path) as conn:
        conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))


# ---------------------------------------------------------------------------
# Read operations
# ---------------------------------------------------------------------------

def list_entries(path: Path = DB_PATH) -> list[TranscriptionEntry]:
    """Return all entries ordered newest-first.

    Primary sort is ``created_at DESC``; ``id DESC`` is the tiebreaker for
    entries inserted within the same second (SQLite's CURRENT_TIMESTAMP has
    1-second resolution).
    """
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT * FROM entries ORDER BY created_at DESC, id DESC"
        ).fetchall()
        return [_row_to_entry(row) for row in rows]


def find_by_source(
    filename: str,
    directory: str,
    path: Path = DB_PATH,
) -> Optional[TranscriptionEntry]:
    """Return the entry whose source_filename and source_dir match exactly.

    Returns ``None`` if no match is found.  When multiple rows match (a data
    integrity issue), the most-recently-updated one is returned.
    """
    with connect(path) as conn:
        row = conn.execute(
            """
            SELECT * FROM entries
            WHERE source_filename = ? AND source_dir = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (filename, directory),
        ).fetchone()
        return _row_to_entry(row) if row else None


def find_by_hash(
    file_hash: str,
    path: Path = DB_PATH,
) -> Optional[TranscriptionEntry]:
    """Return the entry whose file_hash matches *file_hash*.

    Returns ``None`` if no match is found.  When multiple rows match, the
    most-recently-updated one is returned.
    """
    with connect(path) as conn:
        row = conn.execute(
            """
            SELECT * FROM entries
            WHERE file_hash = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (file_hash,),
        ).fetchone()
        return _row_to_entry(row) if row else None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _row_to_entry(row: sqlite3.Row) -> TranscriptionEntry:
    """Map a ``sqlite3.Row`` to a ``TranscriptionEntry`` dataclass."""
    from datetime import datetime

    def _parse_ts(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        # SQLite stores CURRENT_TIMESTAMP as "YYYY-MM-DD HH:MM:SS"
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        return None

    return TranscriptionEntry(
        id=row["id"],
        name=row["name"],
        source_filename=row["source_filename"],
        source_dir=row["source_dir"],
        file_hash=row["file_hash"],
        duration_sec=row["duration_sec"],
        language=row["language"],
        model_size=row["model_size"],
        word_count=row["word_count"],
        transcript_path=row["transcript_path"],
        status=row["status"],
        created_at=_parse_ts(row["created_at"]),
        updated_at=_parse_ts(row["updated_at"]),
    )


# ---------------------------------------------------------------------------
# EntryStore — convenience wrapper for UI consumption
# ---------------------------------------------------------------------------

class EntryStore:
    """Thin façade over the module-level DB functions.

    The UI holds one ``EntryStore`` instance and calls its methods.  Each call
    is fully committed and the connection is closed before returning — there is
    no persistent connection held open.

    Parameters
    ----------
    db_path:
        Path to the SQLite file.  Defaults to the application-wide
        ``config.DB_PATH``.  Pass a different path in tests.
    """

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self._path = db_path
        init_db(db_path)  # idempotent — safe to call here every time

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def init(self) -> None:
        """Re-run schema creation (idempotent).  Rarely needed by callers."""
        init_db(self._path)

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def insert(self, entry: TranscriptionEntry) -> int:
        """Insert *entry* and return its new integer id."""
        return insert_entry(entry, self._path)

    def update(self, entry: TranscriptionEntry) -> None:
        """Persist all mutable fields of *entry* (requires entry.id)."""
        update_entry(entry, self._path)

    def update_status(self, entry_id: int, status: str) -> None:
        """Targeted status-only patch."""
        update_status(entry_id, status, self._path)

    def rename(self, entry_id: int, new_name: str) -> None:
        """Targeted name-only patch."""
        rename_entry(entry_id, new_name, self._path)

    def delete(self, entry_id: int) -> None:
        """Hard-delete by id."""
        delete_entry(entry_id, self._path)

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def list_all(self) -> list[TranscriptionEntry]:
        """All entries, newest first."""
        return list_entries(self._path)

    def find_by_source(
        self, filename: str, directory: str
    ) -> Optional[TranscriptionEntry]:
        """Look up by source_filename + source_dir."""
        return find_by_source(filename, directory, self._path)

    def find_by_hash(self, file_hash: str) -> Optional[TranscriptionEntry]:
        """Look up by SHA-256 file hash."""
        return find_by_hash(file_hash, self._path)

    # ------------------------------------------------------------------
    # Tagging — tag groups
    # ------------------------------------------------------------------

    def create_group(self, name: str) -> int:
        """Create a new tag group; return its id.  Raises on duplicate name."""
        return create_group(name, self._path)

    def list_groups(self) -> list[TagGroup]:
        """All tag groups, ordered by sort_order then name."""
        return list_groups(self._path)

    def rename_group(self, group_id: int, new_name: str) -> None:
        """Rename an existing group."""
        rename_group(group_id, new_name, self._path)

    def delete_group(self, group_id: int) -> None:
        """Delete a group; member tags become ungrouped (group_id → NULL)."""
        delete_group(group_id, self._path)

    # ------------------------------------------------------------------
    # Tagging — tags
    # ------------------------------------------------------------------

    def create_tag(self, name: str, group_id: Optional[int] = None) -> int:
        """Create a tag; return its id.  Raises on duplicate name."""
        return create_tag(name, group_id, self._path)

    def get_or_create_tag(
        self, name: str, group_id: Optional[int] = None
    ) -> Tag:
        """Idempotent: return the existing tag with this name, or create it.

        Used by the TagEditor — typing a new tag name should add a brand-new
        tag, but re-typing an existing tag should attach the existing tag
        row instead of erroring out.
        """
        return get_or_create_tag(name, group_id, self._path)

    def list_tags(self) -> list[Tag]:
        """All tags, ordered case-insensitively by name."""
        return list_tags(self._path)

    def rename_tag(self, tag_id: int, new_name: str) -> None:
        """Rename an existing tag."""
        rename_tag(tag_id, new_name, self._path)

    def delete_tag(self, tag_id: int) -> None:
        """Delete a tag.  CASCADEs through entry_tags to detach it everywhere."""
        delete_tag(tag_id, self._path)

    def assign_tag_to_group(
        self, tag_id: int, group_id: Optional[int]
    ) -> None:
        """Set or clear a tag's group membership.  Pass None to ungroup."""
        assign_tag_to_group(tag_id, group_id, self._path)

    # ------------------------------------------------------------------
    # Tagging — entry ↔ tag join
    # ------------------------------------------------------------------

    def tag_entry(self, entry_id: int, tag_id: int) -> None:
        """Attach a tag to an entry.  No-op if the pairing already exists."""
        tag_entry(entry_id, tag_id, self._path)

    def untag_entry(self, entry_id: int, tag_id: int) -> None:
        """Detach a tag from an entry.  No-op if no such pairing exists."""
        untag_entry(entry_id, tag_id, self._path)

    def list_tags_for_entry(self, entry_id: int) -> list[Tag]:
        """All tags currently attached to *entry_id*, ordered by tag name."""
        return list_tags_for_entry(entry_id, self._path)

    def list_entry_ids_for_tag(self, tag_id: int) -> list[int]:
        """All entry ids tagged with *tag_id*."""
        return list_entry_ids_for_tag(tag_id, self._path)

    def list_entry_ids_for_group(self, group_id: int) -> list[int]:
        """All entry ids tagged with any tag in *group_id*."""
        return list_entry_ids_for_group(group_id, self._path)


# ---------------------------------------------------------------------------
# Tag CRUD — module-level (mirrors the entry CRUD pattern above)
# ---------------------------------------------------------------------------

def _row_to_tag(row: sqlite3.Row) -> Tag:
    """Map a sqlite3.Row to a Tag dataclass."""
    return Tag(
        id=row["id"],
        name=row["name"],
        group_id=row["group_id"],
    )


def _row_to_group(row: sqlite3.Row) -> TagGroup:
    """Map a sqlite3.Row to a TagGroup dataclass."""
    return TagGroup(
        id=row["id"],
        name=row["name"],
        sort_order=row["sort_order"],
    )


# ── tag_groups ────────────────────────────────────────────────────────────

def create_group(name: str, path: Path = DB_PATH) -> int:
    """Insert a new tag group and return its id."""
    with connect(path) as conn:
        cur = conn.execute(
            "INSERT INTO tag_groups (name) VALUES (?)",
            (name,),
        )
        return cur.lastrowid  # type: ignore[return-value]


def list_groups(path: Path = DB_PATH) -> list[TagGroup]:
    """Return all tag groups ordered by ``sort_order`` then ``name``."""
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT id, name, sort_order FROM tag_groups "
            "ORDER BY sort_order ASC, name COLLATE NOCASE ASC"
        ).fetchall()
        return [_row_to_group(r) for r in rows]


def rename_group(
    group_id: int, new_name: str, path: Path = DB_PATH
) -> None:
    """Rename the group identified by *group_id*."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE tag_groups SET name = ? WHERE id = ?",
            (new_name, group_id),
        )


def delete_group(group_id: int, path: Path = DB_PATH) -> None:
    """Delete a group; member tags become ungrouped (FK ON DELETE SET NULL)."""
    with connect(path) as conn:
        conn.execute("DELETE FROM tag_groups WHERE id = ?", (group_id,))


# ── tags ──────────────────────────────────────────────────────────────────

def create_tag(
    name: str,
    group_id: Optional[int] = None,
    path: Path = DB_PATH,
) -> int:
    """Insert a new tag (optionally inside *group_id*) and return its id."""
    with connect(path) as conn:
        cur = conn.execute(
            "INSERT INTO tags (name, group_id) VALUES (?, ?)",
            (name, group_id),
        )
        return cur.lastrowid  # type: ignore[return-value]


def get_or_create_tag(
    name: str,
    group_id: Optional[int] = None,
    path: Path = DB_PATH,
) -> Tag:
    """Return an existing tag by name, or create a fresh one with *group_id*.

    Case-insensitive on name (the column uses COLLATE NOCASE).  When an
    existing tag is returned its current ``group_id`` is preserved — the
    *group_id* argument only takes effect on creation.
    """
    with connect(path) as conn:
        row = conn.execute(
            "SELECT id, name, group_id FROM tags "
            "WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
        if row is not None:
            return _row_to_tag(row)
        cur = conn.execute(
            "INSERT INTO tags (name, group_id) VALUES (?, ?)",
            (name, group_id),
        )
        new_id = cur.lastrowid
        return Tag(id=new_id, name=name, group_id=group_id)


def list_tags(path: Path = DB_PATH) -> list[Tag]:
    """All tags, sorted case-insensitively by name."""
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT id, name, group_id FROM tags "
            "ORDER BY name COLLATE NOCASE ASC"
        ).fetchall()
        return [_row_to_tag(r) for r in rows]


def rename_tag(tag_id: int, new_name: str, path: Path = DB_PATH) -> None:
    """Rename the tag identified by *tag_id*."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE tags SET name = ? WHERE id = ?",
            (new_name, tag_id),
        )


def delete_tag(tag_id: int, path: Path = DB_PATH) -> None:
    """Delete a tag.  CASCADEs through entry_tags to detach it everywhere."""
    with connect(path) as conn:
        conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))


def assign_tag_to_group(
    tag_id: int,
    group_id: Optional[int],
    path: Path = DB_PATH,
) -> None:
    """Set or clear a tag's group membership."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE tags SET group_id = ? WHERE id = ?",
            (group_id, tag_id),
        )


# ── entry_tags ────────────────────────────────────────────────────────────

def tag_entry(entry_id: int, tag_id: int, path: Path = DB_PATH) -> None:
    """Attach a tag to an entry.  Uses INSERT OR IGNORE for idempotency."""
    with connect(path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO entry_tags (entry_id, tag_id) VALUES (?, ?)",
            (entry_id, tag_id),
        )


def untag_entry(entry_id: int, tag_id: int, path: Path = DB_PATH) -> None:
    """Detach a tag from an entry.  No-op if the pairing doesn't exist."""
    with connect(path) as conn:
        conn.execute(
            "DELETE FROM entry_tags WHERE entry_id = ? AND tag_id = ?",
            (entry_id, tag_id),
        )


def list_tags_for_entry(
    entry_id: int, path: Path = DB_PATH
) -> list[Tag]:
    """Return all tags attached to *entry_id*, ordered by tag name."""
    with connect(path) as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.name, t.group_id
            FROM tags t
            INNER JOIN entry_tags et ON et.tag_id = t.id
            WHERE et.entry_id = ?
            ORDER BY t.name COLLATE NOCASE ASC
            """,
            (entry_id,),
        ).fetchall()
        return [_row_to_tag(r) for r in rows]


def list_entry_ids_for_tag(
    tag_id: int, path: Path = DB_PATH
) -> list[int]:
    """Return all entry ids tagged with *tag_id*."""
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT entry_id FROM entry_tags WHERE tag_id = ?",
            (tag_id,),
        ).fetchall()
        return [r["entry_id"] for r in rows]


def list_entry_ids_for_group(
    group_id: int, path: Path = DB_PATH
) -> list[int]:
    """Return all entry ids tagged with ANY tag in *group_id*.

    Uses DISTINCT because a single entry could carry multiple tags from
    the same group and we only want it returned once.
    """
    with connect(path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT et.entry_id
            FROM entry_tags et
            INNER JOIN tags t ON t.id = et.tag_id
            WHERE t.group_id = ?
            """,
            (group_id,),
        ).fetchall()
        return [r["entry_id"] for r in rows]

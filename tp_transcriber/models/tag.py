"""Tag and TagGroup — in-memory shapes for the tagging system.

Tags are flat strings attached to ``TranscriptionEntry`` rows.  A tag may
optionally belong to a ``TagGroup`` for visual + filter grouping.  Both
concepts are stored in their own SQLite tables; see ``models/db.py``.

Design notes
------------
* Tag names are case-insensitive (stored with ``COLLATE NOCASE``).
* Group membership is optional — a tag with ``group_id is None`` is
  considered "ungrouped".
* Groups themselves carry an explicit ``sort_order`` so the user can
  drag-reorder them in a future patch without a schema change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class TagGroup:
    """A named collection of tags.

    Groups are purely a UI/organizational concept — they have no effect on
    which entries match which tag, only on how the tag filter dropdown is
    organised and how filters can fan out to "any tag in this group".
    """

    name: str
    id: Optional[int] = None
    sort_order: int = 0
    created_at: Optional[datetime] = None


@dataclass
class Tag:
    """A single tag.  Belongs to at most one ``TagGroup``.

    ``group_id`` is ``None`` for ungrouped tags.  Tag names are unique
    case-insensitively across the whole library.
    """

    name: str
    id: Optional[int] = None
    group_id: Optional[int] = None
    created_at: Optional[datetime] = None

"""TranscriptionEntry — the in-memory shape of a row in the entries table."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Optional

EntryStatus = Literal["linked", "missing", "modified"]


@dataclass
class TranscriptionEntry:
    """One transcription record. Mirrors the SQLite schema in models/db.py."""

    name: str
    source_filename: str
    source_dir: str
    transcript_path: str

    id: Optional[int] = None
    file_hash: Optional[str] = None
    duration_sec: Optional[float] = None
    language: Optional[str] = None
    model_size: Optional[str] = None
    word_count: Optional[int] = None
    status: EntryStatus = "linked"
    created_at: Optional[datetime] = field(default=None)
    updated_at: Optional[datetime] = field(default=None)

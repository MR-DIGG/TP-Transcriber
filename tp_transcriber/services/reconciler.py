"""Reconciliation layer — links stored entries to files on disk.

The reconciler answers one question: given a list of transcription entries and
a directory of .wav files, which entries are still valid?

Three states are possible
-------------------------
linked
    The source file exists at the expected path (and, if ``hash_check=True``,
    the content hash still matches).

missing
    The source file is not present in *directory* at all.

modified
    The file exists but its content hash differs from the stored hash.
    Only set when ``hash_check=True`` *and* the entry has a stored hash.
    Without a stored hash we cannot detect modification, so the entry stays
    ``linked``.

Design contract
---------------
``reconcile`` is a **pure function** — it reads from disk but does NOT write
to the database.  The caller decides what to persist.  Use
``persist_reconciliation`` as the standard write-back helper.

This separation makes the reconciler testable without a real DB and lets the
UI run a dry-run reconcile (e.g. to preview changes) before committing.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING

from tp_transcriber.models.entry import TranscriptionEntry

if TYPE_CHECKING:
    from tp_transcriber.models.db import EntryStore


def reconcile(
    entries: list[TranscriptionEntry],
    directory: Path,
    *,
    hash_check: bool = False,
) -> list[TranscriptionEntry]:
    """Determine the status of each entry relative to *directory*.

    Parameters
    ----------
    entries:
        The entries to reconcile.  Typically obtained from
        ``EntryStore.list_all()`` or ``db.list_entries()``.
    directory:
        The directory that is currently open in the UI.  Each entry's
        ``source_filename`` is resolved relative to this path.
    hash_check:
        When ``True``, re-hash each present file and compare to
        ``entry.file_hash``.  If they differ the entry is marked
        ``"modified"``.  When ``False`` (default), existence alone is
        sufficient to set ``"linked"``.

    Returns
    -------
    list[TranscriptionEntry]
        New list of *copies* of the input entries with ``status`` updated.
        The original objects are **not** mutated.  ``updated_at`` is left
        unchanged; the DB layer sets it on write.

    Notes
    -----
    * Hashing is done on the caller's thread.  For large collections consider
      running this function in a ``QThread`` or ``ThreadPoolExecutor``.
    * An entry whose ``file_hash`` is ``None`` is never marked ``"modified"``
      even with ``hash_check=True`` — we cannot detect modification without a
      baseline.
    """
    # Lazy import to avoid pulling in hashlib at module load time.
    from tp_transcriber.services.hashing import sha256_of_file

    reconciled: list[TranscriptionEntry] = []

    for entry in entries:
        candidate: Path = directory / entry.source_filename

        if not candidate.exists():
            new_status = "missing"
        elif hash_check and entry.file_hash:
            try:
                current_hash = sha256_of_file(candidate)
            except OSError:
                # If we can't read the file treat it as missing rather than
                # crashing the whole reconciliation run.
                current_hash = None

            if current_hash is None or current_hash != entry.file_hash:
                new_status = "modified"
            else:
                new_status = "linked"
        else:
            new_status = "linked"

        # Produce a shallow copy so the caller's list is independent.
        updated = dataclasses.replace(entry, status=new_status)  # type: ignore[type-var]
        reconciled.append(updated)

    return reconciled


def persist_reconciliation(
    store: "EntryStore",
    reconciled: list[TranscriptionEntry],
) -> None:
    """Write reconciled statuses back to the database via *store*.

    Only entries whose ``id`` is set are persisted.  Entries without an id
    (i.e. not yet inserted) are silently skipped.

    Parameters
    ----------
    store:
        An ``EntryStore`` instance bound to the application database.
    reconciled:
        The list returned by :func:`reconcile`.  Each entry's ``status``
        field is written; all other fields are left as-is in the DB (we use
        the targeted ``update_status`` helper, not a full ``update``).
    """
    for entry in reconciled:
        if entry.id is not None:
            store.update_status(entry.id, entry.status)

"""Tests for tp_transcriber.services.reconciler (and incidental hashing.py).

Fixture strategy
----------------
* ``wav_dir`` — a ``tmp_path`` subdirectory populated with small dummy .wav
  files.  The files use a minimal valid RIFF/WAVE header (44 bytes) so that
  hashing.py can open them normally.  The reconciler does not parse WAV
  headers, so empty files also work for the basic linked/missing cases; we use
  the real header for the hash-check cases to keep the fixture realistic.

* ``make_entry`` — factory that creates an unsaved TranscriptionEntry whose
  source_filename points to a file in ``wav_dir``.

* ``store`` — a fully initialised EntryStore backed by a temp SQLite file,
  used to test ``persist_reconciliation``.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from tp_transcriber.models.db import EntryStore, init_db
from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.services.reconciler import persist_reconciliation, reconcile


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _minimal_wav(path: Path, num_samples: int = 0) -> None:
    """Write a minimal but syntactically valid 16-bit mono PCM WAV file.

    The data chunk contains *num_samples* silent (zero) samples at 44100 Hz.
    This is enough for hashing.py and audio_scanner to handle without errors.
    """
    sample_rate = 44100
    num_channels = 1
    bits_per_sample = 16
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    data_size = num_samples * block_align
    chunk_size = 36 + data_size  # size of rest of header + data

    with open(path, "wb") as f:
        # RIFF header
        f.write(b"RIFF")
        f.write(struct.pack("<I", chunk_size))
        f.write(b"WAVE")
        # fmt sub-chunk
        f.write(b"fmt ")
        f.write(struct.pack("<I", 16))          # sub-chunk size
        f.write(struct.pack("<H", 1))           # PCM
        f.write(struct.pack("<H", num_channels))
        f.write(struct.pack("<I", sample_rate))
        f.write(struct.pack("<I", byte_rate))
        f.write(struct.pack("<H", block_align))
        f.write(struct.pack("<H", bits_per_sample))
        # data sub-chunk
        f.write(b"data")
        f.write(struct.pack("<I", data_size))
        f.write(b"\x00" * data_size)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def wav_dir(tmp_path: Path) -> Path:
    """Directory containing three real minimal WAV files."""
    d = tmp_path / "recordings"
    d.mkdir()
    for name in ("alpha.wav", "beta.wav", "gamma.wav"):
        _minimal_wav(d / name, num_samples=100)
    return d


@pytest.fixture()
def store(tmp_path: Path) -> EntryStore:
    """Initialised EntryStore backed by a temporary database."""
    db = tmp_path / "entries.sqlite"
    init_db(db)
    return EntryStore(db_path=db)


def _entry(
    filename: str,
    source_dir: str,
    file_hash: str | None = None,
    status: str = "linked",
) -> TranscriptionEntry:
    return TranscriptionEntry(
        name=filename.replace(".wav", "").title(),
        source_filename=filename,
        source_dir=source_dir,
        transcript_path=f"transcripts/{filename}.txt",
        file_hash=file_hash,
        status=status,
    )


# ---------------------------------------------------------------------------
# reconcile — linked case
# ---------------------------------------------------------------------------

class TestReconcileLinked:
    def test_file_present_no_hash(self, wav_dir: Path) -> None:
        entry = _entry("alpha.wav", str(wav_dir))
        result = reconcile([entry], wav_dir)
        assert len(result) == 1
        assert result[0].status == "linked"

    def test_file_present_hash_check_disabled(self, wav_dir: Path) -> None:
        """With hash_check=False, a stored hash is ignored — result is linked."""
        entry = _entry("beta.wav", str(wav_dir), file_hash="stale_hash_ignored")
        result = reconcile([entry], wav_dir, hash_check=False)
        assert result[0].status == "linked"

    def test_file_present_hash_matches(self, wav_dir: Path) -> None:
        from tp_transcriber.services.hashing import sha256_of_file
        real_hash = sha256_of_file(wav_dir / "gamma.wav")
        entry = _entry("gamma.wav", str(wav_dir), file_hash=real_hash)
        result = reconcile([entry], wav_dir, hash_check=True)
        assert result[0].status == "linked"

    def test_multiple_entries_all_linked(self, wav_dir: Path) -> None:
        entries = [
            _entry("alpha.wav", str(wav_dir)),
            _entry("beta.wav", str(wav_dir)),
        ]
        result = reconcile(entries, wav_dir)
        assert all(r.status == "linked" for r in result)
        assert len(result) == 2

    def test_does_not_mutate_originals(self, wav_dir: Path) -> None:
        entry = _entry("alpha.wav", str(wav_dir), status="missing")
        result = reconcile([entry], wav_dir)
        # The reconciler should return new objects
        assert entry.status == "missing"          # original unchanged
        assert result[0].status == "linked"       # new copy updated


# ---------------------------------------------------------------------------
# reconcile — missing case
# ---------------------------------------------------------------------------

class TestReconcileMissing:
    def test_file_absent(self, wav_dir: Path) -> None:
        entry = _entry("does_not_exist.wav", str(wav_dir))
        result = reconcile([entry], wav_dir)
        assert result[0].status == "missing"

    def test_file_absent_with_hash(self, wav_dir: Path) -> None:
        entry = _entry("ghost.wav", str(wav_dir), file_hash="somehash")
        result = reconcile([entry], wav_dir, hash_check=True)
        assert result[0].status == "missing"

    def test_mixed_present_and_absent(self, wav_dir: Path) -> None:
        entries = [
            _entry("alpha.wav", str(wav_dir)),   # present
            _entry("nope.wav", str(wav_dir)),     # absent
        ]
        result = reconcile(entries, wav_dir)
        statuses = {r.source_filename: r.status for r in result}
        assert statuses["alpha.wav"] == "linked"
        assert statuses["nope.wav"] == "missing"

    def test_empty_directory(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        entry = _entry("phantom.wav", str(empty))
        result = reconcile([entry], empty)
        assert result[0].status == "missing"

    def test_empty_entry_list(self, wav_dir: Path) -> None:
        result = reconcile([], wav_dir)
        assert result == []


# ---------------------------------------------------------------------------
# reconcile — modified case
# ---------------------------------------------------------------------------

class TestReconcileModified:
    def test_hash_differs(self, wav_dir: Path) -> None:
        """Stored hash differs from disk → status modified."""
        entry = _entry("alpha.wav", str(wav_dir), file_hash="badhash000")
        result = reconcile([entry], wav_dir, hash_check=True)
        assert result[0].status == "modified"

    def test_no_hash_stored_not_modified(self, wav_dir: Path) -> None:
        """file_hash=None with hash_check=True → we cannot detect modification → linked."""
        entry = _entry("beta.wav", str(wav_dir), file_hash=None)
        result = reconcile([entry], wav_dir, hash_check=True)
        assert result[0].status == "linked"

    def test_hash_check_false_never_modified(self, wav_dir: Path) -> None:
        """hash_check=False → stale hash ignored, stays linked."""
        entry = _entry("gamma.wav", str(wav_dir), file_hash="wrong_hash")
        result = reconcile([entry], wav_dir, hash_check=False)
        assert result[0].status == "linked"


# ---------------------------------------------------------------------------
# reconcile — edge cases for hashing.py
# ---------------------------------------------------------------------------

class TestHashingEdgeCases:
    def test_sha256_empty_file(self, tmp_path: Path) -> None:
        """sha256_of_file must not crash on an empty file."""
        from tp_transcriber.services.hashing import sha256_of_file
        empty = tmp_path / "empty.wav"
        empty.write_bytes(b"")
        # SHA-256 of empty bytes is a known constant
        assert sha256_of_file(empty) == (
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        )

    def test_quick_hash_empty_file(self, tmp_path: Path) -> None:
        from tp_transcriber.services.hashing import quick_hash
        empty = tmp_path / "empty.wav"
        empty.write_bytes(b"")
        h = quick_hash(empty)
        assert isinstance(h, str)
        assert len(h) == 64

    def test_sha256_consistent(self, wav_dir: Path) -> None:
        from tp_transcriber.services.hashing import sha256_of_file
        p = wav_dir / "alpha.wav"
        assert sha256_of_file(p) == sha256_of_file(p)

    def test_quick_hash_consistent(self, wav_dir: Path) -> None:
        from tp_transcriber.services.hashing import quick_hash
        p = wav_dir / "beta.wav"
        assert quick_hash(p) == quick_hash(p)

    def test_sha256_differs_for_different_files(self, wav_dir: Path) -> None:
        from tp_transcriber.services.hashing import sha256_of_file
        h_a = sha256_of_file(wav_dir / "alpha.wav")
        # Write a different file with distinct content
        other = wav_dir / "other.wav"
        _minimal_wav(other, num_samples=200)  # more samples → different bytes
        h_b = sha256_of_file(other)
        assert h_a != h_b

    def test_quick_hash_large_file(self, tmp_path: Path) -> None:
        """Files > 128 KiB should use the head/tail strategy without error."""
        from tp_transcriber.services.hashing import quick_hash, _QUICK_BOUNDARY
        big = tmp_path / "big.wav"
        # Write just over 2 × boundary bytes so head+tail slicing is exercised
        big.write_bytes(b"\x00" * (_QUICK_BOUNDARY * 2 + 1))
        h = quick_hash(big)
        assert isinstance(h, str)
        assert len(h) == 64


# ---------------------------------------------------------------------------
# persist_reconciliation
# ---------------------------------------------------------------------------

class TestPersistReconciliation:
    def test_updates_statuses_in_db(self, wav_dir: Path, store: EntryStore) -> None:
        # Insert two entries, both initially linked
        e1 = _entry("alpha.wav", str(wav_dir), status="linked")
        e2 = _entry("ghost.wav", str(wav_dir), status="linked")
        id1 = store.insert(e1)
        id2 = store.insert(e2)

        # Fetch stored entries, reconcile, and persist
        stored = store.list_all()
        reconciled = reconcile(stored, wav_dir)
        persist_reconciliation(store, reconciled)

        # Re-read from DB
        after = {r.id: r for r in store.list_all()}
        assert after[id1].status == "linked"   # alpha.wav exists
        assert after[id2].status == "missing"  # ghost.wav does not

    def test_skips_entries_without_id(self, wav_dir: Path, store: EntryStore) -> None:
        """Entries without an id (not yet persisted) must be silently skipped."""
        entry = _entry("alpha.wav", str(wav_dir))
        # Do NOT insert; id is None
        assert entry.id is None
        import dataclasses
        reconciled = [dataclasses.replace(entry, status="missing")]
        # Should not raise
        persist_reconciliation(store, reconciled)
        # DB is still empty
        assert store.list_all() == []

    def test_empty_list_no_error(self, wav_dir: Path, store: EntryStore) -> None:
        persist_reconciliation(store, [])  # must not raise

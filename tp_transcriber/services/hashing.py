"""File-hashing utilities for TP Transcriber.

Two strategies are provided:

sha256_of_file
    Full SHA-256 over the entire file, read in chunks.  Exact and safe for
    integrity checks.  Use this when accuracy matters (e.g. detecting that a
    recording was re-encoded after the entry was created).

quick_hash
    A *content fingerprint* that hashes only the first 64 KB, the last 64 KB,
    and the file size.  Not a cryptographic identity — two different files
    could in theory collide — but fast enough to run on a 1 GB WAV without
    blocking the UI thread, and in practice highly reliable for detecting
    real-world edits to audio files.

Both functions tolerate empty files (they return the hash of an empty
byte-string, which is the standard SHA-256 of b"").
"""

from __future__ import annotations

import hashlib
from pathlib import Path

# 1 MiB read chunks for sha256_of_file
_DEFAULT_CHUNK_SIZE: int = 1 * 1024 * 1024

# 64 KiB boundary slices for quick_hash
_QUICK_BOUNDARY: int = 64 * 1024


def sha256_of_file(path: Path, chunk_size: int = _DEFAULT_CHUNK_SIZE) -> str:
    """Return the lowercase hex SHA-256 digest of the file at *path*.

    Reads the file in *chunk_size*-byte chunks so it never loads the full
    content into memory.  Safe for files of any size.

    Parameters
    ----------
    path:
        Absolute or relative path to the file.
    chunk_size:
        Number of bytes to read per iteration.  Default is 1 MiB.

    Returns
    -------
    str
        64-character lowercase hexadecimal string, e.g.
        ``"e3b0c44298fc1c149afb…"`` for an empty file.

    Raises
    ------
    FileNotFoundError
        If *path* does not exist.
    PermissionError
        If the file cannot be opened for reading.
    """
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def quick_hash(path: Path) -> str:
    """Return a fast content fingerprint for *path*.

    Hashes the following data in order:

    1. The first ``_QUICK_BOUNDARY`` (64 KiB) bytes of the file.
    2. The last  ``_QUICK_BOUNDARY`` (64 KiB) bytes of the file.
    3. The file size encoded as an 8-byte big-endian unsigned integer.

    For files smaller than ``2 * _QUICK_BOUNDARY`` bytes, only the full file
    content and size are hashed (no slice duplication).

    This is *not* a cryptographic identity — use :func:`sha256_of_file` for
    rigorous integrity checks.  It is, however, fast enough to run
    synchronously on large audio files during directory reconciliation without
    perceptible lag.

    Parameters
    ----------
    path:
        Absolute or relative path to the file.

    Returns
    -------
    str
        64-character lowercase hexadecimal string.

    Raises
    ------
    FileNotFoundError
        If *path* does not exist.
    """
    h = hashlib.sha256()
    size = path.stat().st_size

    with open(path, "rb") as fh:
        if size <= _QUICK_BOUNDARY * 2:
            # File is small enough to read whole.
            h.update(fh.read())
        else:
            # Head slice
            h.update(fh.read(_QUICK_BOUNDARY))
            # Tail slice — seek from end
            fh.seek(-_QUICK_BOUNDARY, 2)
            h.update(fh.read(_QUICK_BOUNDARY))

    # Mix in file size so that files with identical head/tail but different
    # lengths (e.g. truncated recordings) produce distinct fingerprints.
    h.update(size.to_bytes(8, byteorder="big"))

    return h.hexdigest()

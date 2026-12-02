# Persistence & Reconciliation Layer — Handoff Notes

**Agent:** Persistence / Reconciliation  
**Date:** 2026-05-16  
**Phase:** 2 (Database hardening) + Reconciliation services

---

## Files Touched / Created

| File | Change |
|---|---|
| `tp_transcriber/models/db.py` | Hardened (see below) |
| `tp_transcriber/services/hashing.py` | New — file hashing utilities |
| `tp_transcriber/services/reconciler.py` | New — reconciliation logic |
| `tests/test_db.py` | New — full DB test suite |
| `tests/test_reconciler.py` | New — reconciler + hashing tests |
| `tests/__init__.py` | New — makes tests/ a package |
| `tp_transcriber/models/HANDOFF.md` | This file |

---

## db.py — What Changed

### New functions

| Symbol | Signature | Notes |
|---|---|---|
| `find_by_source` | `(filename, directory, path) → Optional[TranscriptionEntry]` | Exact match on `source_filename` + `source_dir`. Returns the most-recently-updated row on collision. |
| `find_by_hash` | `(file_hash, path) → Optional[TranscriptionEntry]` | Lookup by SHA-256 hex string. Returns `None` when hash is NULL in DB. |
| `update_entry` | `(entry, path) → None` | Full mutable-field write-back. Raises `ValueError` if `entry.id is None`. Does NOT touch `created_at`. |

### Changed functions

- All module-level functions now accept an optional `path: Path = DB_PATH` kwarg, so tests can pass a temp DB without monkeypatching.
- `_row_to_entry` now populates `created_at` and `updated_at` by parsing the `YYYY-MM-DD HH:MM:SS` format SQLite uses for `CURRENT_TIMESTAMP`.

### EntryStore class

```python
store = EntryStore(db_path=path)   # path is optional; defaults to config.DB_PATH
                                    # init_db() is called in __init__ — idempotent
store.insert(entry)    → int        # returns new id
store.update(entry)    → None       # requires entry.id
store.update_status(id, status)
store.rename(id, name)
store.delete(id)
store.list_all()       → list[TranscriptionEntry]   # newest first
store.find_by_source(filename, directory)  → Optional[TranscriptionEntry]
store.find_by_hash(file_hash)              → Optional[TranscriptionEntry]
```

**The UI should hold exactly one `EntryStore` instance** (typically created in
`MainWindow.__init__`) and pass it into any service that needs DB access.

---

## services/hashing.py

```python
sha256_of_file(path, chunk_size=1MB) → str   # full SHA-256, streaming
quick_hash(path)                     → str   # head+tail+size fingerprint
```

- Both return 64-char lowercase hex strings.
- Both tolerate empty files without raising.
- `sha256_of_file` is the authoritative hash stored in `entries.file_hash`.
- `quick_hash` is for UX where you need a fast sanity check (e.g., waveform
  cache invalidation). Do NOT use it as the stored `file_hash`.

---

## services/reconciler.py

### `reconcile(entries, directory, *, hash_check=False) → list[TranscriptionEntry]`

Pure function. Does **not** write to the DB.

Decision table:

| File exists? | `hash_check` | Hash stored? | Hash matches? | Result |
|---|---|---|---|---|
| No | any | any | — | `"missing"` |
| Yes | False | any | — | `"linked"` |
| Yes | True | No | — | `"linked"` |
| Yes | True | Yes | Yes | `"linked"` |
| Yes | True | Yes | No | `"modified"` |

Returns **copies** of the input entries — originals are not mutated.

### `persist_reconciliation(store, reconciled) → None`

Calls `store.update_status(id, status)` for each entry with a non-None `id`.
Entries without an id are silently skipped.

### Typical UI usage pattern

```python
# On directory change:
entries = store.list_all()
reconciled = reconcile(entries, current_directory)
persist_reconciliation(store, reconciled)
# Rebuild sidebar from reconciled list (statuses are already fresh):
sidebar.refresh(reconciled)
```

For an integrity check (e.g., user-triggered "Verify files"):

```python
reconciled = reconcile(entries, current_directory, hash_check=True)
persist_reconciliation(store, reconciled)
```

---

## Assumptions About Other Agents' Interfaces

- `TranscriptionEntry` is imported from `tp_transcriber.models.entry` and
  treated as fixed. No fields were added to the dataclass.
- `config.DB_PATH` is treated as the default path. All functions accept an
  override via the `path` kwarg, so the real config is never imported in tests.
- `audio_scanner.WavFile` is not touched; the reconciler works purely from
  `TranscriptionEntry.source_filename` and `Path` arguments.

---

## Things the Integration Pass Should Know

1. **Call `init_db()` once at startup** — or just construct `EntryStore()`
   which does it implicitly.
2. **`reconcile` is CPU-bound with `hash_check=True`** — run it in a
   `QThread` for large directories to keep the UI responsive.
3. **`update_entry` overwrites all mutable fields** — don't call it if you
   only want to patch status. Use `store.update_status()` or `update_status()`
   for the common reconciliation case.
4. **`find_by_hash` returns `None` for NULL hashes** — entries transcribed
   before hash computation was added will not be re-linkable by hash until
   `file_hash` is populated (e.g., on next transcribe or explicit re-hash).
5. **No foreign-key constraints** — SQLite FK enforcement is off by default.
   The reconciler does not rely on join semantics; it works purely in Python.

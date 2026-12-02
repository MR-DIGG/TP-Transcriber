# Services — Transcription Pipeline Handoff

Agent: transcription-pipeline  
Phase: 3 (Whisper end-to-end)  
Files touched: `whisper_service.py`, `../workers/transcription_worker.py`,
`../cli.py`, `../../tests/test_whisper_smoke.py`

---

## Files touched

| File | Action |
|------|--------|
| `tp_transcriber/services/whisper_service.py` | Polished — added `model_is_downloaded()`, `download_model()`, kept singleton |
| `tp_transcriber/workers/transcription_worker.py` | Rebuilt — new signals, progress, enriched payload |
| `tp_transcriber/cli.py` | New — smoke-test harness CLI |
| `tests/test_whisper_smoke.py` | New — pytest smoke tests (auto-skip without whisper) |

---

## Public symbols added / changed

### `whisper_service.WhisperService`

```python
def model_is_downloaded(self, size: str) -> bool: ...
def download_model(
    self,
    size: str,
    progress_callback: Callable[[int, int], None] = ...,
) -> None: ...
def ensure_loaded(self, size: str = "base") -> Any: ...  # unchanged API
def transcribe(self, path, size, language) -> dict: ...  # unchanged API
```

Module-level singleton: `whisper_service = WhisperService()`

### `workers.transcription_worker.TranscriptionWorker`

**Signal signatures** (connect these in the integration pass):

```python
worker.started_.connect(slot)               # ()  — just before transcription begins
worker.segment.connect(slot)                # (dict)  — one Whisper segment
worker.progress.connect(slot)               # (int done_sec, int total_sec)
worker.finished_.connect(slot)              # (dict)  — see payload shape below
worker.failed.connect(slot)                 # (str)   — exception message
```

**`finished_` payload shape:**
```python
{
    # --- everything Whisper returns ---
    "text":      str,          # full transcript text
    "language":  str,          # detected or forced language code
    "segments":  list[dict],   # [{id, start, end, text, tokens, …}, …]

    # --- added by the worker ---
    "word_count":         int,   # whitespace-token count of "text"
    "suggested_filename": str,   # title-cased stem, e.g. "Recording 03"
    "duration_sec":       float, # WAV duration as probed before transcription
}
```

**Constructor:**
```python
TranscriptionWorker(path: Path, model_size: str = "base", language: Optional[str] = None)
```

**Important:** signal name is `started_` (not `started`) to avoid shadowing
`QThread.started`.  Similarly `finished_` avoids `QThread.finished`.

---

## Whisper internals used

| Internal | Purpose | Stability risk |
|----------|---------|----------------|
| `whisper._MODELS` | dict mapping size name → CDN URL, used in `model_is_downloaded()` and `download_model()` | **Medium** — it's a module-level constant that has been stable since v1 but is not documented. If it disappears, `model_is_downloaded()` returns `False` (graceful) and `download_model()` raises `ValueError`. |

No other internals are used.  `whisper.load_model()` and `model.transcribe()` are
the public API — stable.

---

## Assumptions about other agents' interfaces

- **`audio_scanner._wav_duration(path: Path) -> float`** — used as a private
  import in `TranscriptionWorker.run()`.  This helper was already present and
  stable at the time of writing.  If the audio_scanner agent promotes it to a
  public symbol (recommended), update the import line:
  ```python
  # before:
  from tp_transcriber.services.audio_scanner import _wav_duration
  # after (if promoted):
  from tp_transcriber.services.audio_scanner import wav_duration as _wav_duration
  ```

---

## Integration pass notes

1. **No disk writes in the worker.** `finished_` carries everything needed for
   the integration layer to create the `.txt` sidecar and insert the DB row.
   Suggested integration flow:
   ```python
   def on_finished(payload: dict):
       text = payload["text"]
       entry = TranscriptionEntry(
           name=payload["suggested_filename"],
           source_filename=wav_path.name,
           source_dir=str(wav_path.parent),
           transcript_path=...,     # you choose the path
           duration_sec=payload["duration_sec"],
           language=payload["language"],
           model_size=model_size,
           word_count=payload["word_count"],
       )
       # write text to transcript_path, then db.insert(entry)
   ```

2. **Model download UX.** Call `whisper_service.model_is_downloaded(size)`
   before starting the worker.  If False, show the download modal and call
   `whisper_service.download_model(size, progress_callback)` — this is
   blocking, run it in its own thread or `QRunnable`.

3. **`progress` signal clamps.** `done_sec` is floored and capped to
   `total_sec` only if `total_sec > 0`.  If `total_sec == 0` (duration probe
   failed), show an indeterminate progress indicator.

4. **CPU warning.** For model sizes `medium` or `large`, the UI should warn
   if CUDA is not available.  Check:
   ```python
   import torch; torch.cuda.is_available()
   ```
   from the integration layer (not this service) so the service stays thin.

5. **CLI entry point.** `python -m tp_transcriber.cli transcribe <path>` works
   without any Qt dependency.  Use it to verify whisper is correctly installed
   before running the full GUI.

---

# HANDOFF — Wave 1-B: Export Service

Agent: export-service  
Phase: Wave 1-B  
Files touched: `export.py`, `HANDOFF.md` (this file, appended)

---

## Files Touched

| File | Action |
|---|---|
| `tp_transcriber/services/export.py` | **Created** |
| `tp_transcriber/services/HANDOFF.md` | **Appended** |

## Public Symbols Added

All symbols live in `tp_transcriber.services.export`.

```python
def export_txt(text: str, path: Path) -> None
def export_md(entry: TranscriptionEntry, text: str, path: Path) -> None
def export_srt(segments: list[dict] | None, path: Path) -> None
def export_vtt(segments: list[dict] | None, path: Path) -> None
```

All four functions are **pure** (no side effects beyond writing the given path),
raise on failure, and overwrite any existing file at the destination path.
The caller is responsible for confirming overwrites in the UI before calling.

## Contracts Assumed

### TranscriptionEntry shape
`tp_transcriber.models.entry.TranscriptionEntry` is read for the following
fields only:
- `name: str`
- `source_filename: str`
- `duration_sec: Optional[float]`
- `language: Optional[str]`
- `model_size: Optional[str]`
- `created_at: Optional[datetime]`

This matches the dataclass in `models/entry.py` as of Wave 0.

### Segment dict schema
Segment dicts passed to `export_srt` / `export_vtt` are expected to have the
shape emitted by `TranscriptionWorker.segment` signal and stored in
`<APP_DATA>/transcripts/{id}.segments.json`:
```json
{"start": 0.0, "end": 4.8, "text": " some text"}
```
The optional `"words"` key is present but ignored by the export functions.

## What Wave 3 Needs To Know

### Wiring into the menu
Wave 3's `main_window.py` should wire these functions into the export menu
(e.g. File → Export As…).  A suggested call-site pattern:

```python
from tp_transcriber.services.export import export_txt, export_md, export_srt, export_vtt

# Inside the action handler, after the user picks a path via QFileDialog:
try:
    export_srt(segments, chosen_path)
except Exception as exc:
    # show error banner / status bar message
    ...
```

### How to load segments from disk
The `export_srt`/`export_vtt` functions accept the raw list of segment dicts.
Wave 3 should load them like this:

```python
import json
from tp_transcriber.config import APP_DATA_DIR

segments_path = APP_DATA_DIR / "transcripts" / f"{entry.id}.segments.json"
segments = json.loads(segments_path.read_text(encoding="utf-8")) if segments_path.exists() else []
```

### No new top-level dependencies
`export.py` uses only the Python standard library (`math`, `pathlib`) and the
project's own `TranscriptionEntry` dataclass.  No new packages were added.

### DOCX — stretch goal
`python-docx` is **not** in `pyproject.toml`.  If added in a future phase,
implement and uncomment the stub at the bottom of `export.py`:

```python
def export_docx(entry: TranscriptionEntry, text: str, path: Path) -> None:
    from docx import Document         # local import keeps boot fast
    doc = Document()
    doc.add_heading(entry.name, level=1)
    # add metadata table, then body paragraphs split on "\n"
    doc.save(str(path))
```

Required addition to `pyproject.toml`:
```toml
dependencies = [
    ...
    "python-docx>=1.1",
]
```

---

# HANDOFF — W1-C: File Watcher Service

Agent: W1-C  
Phase: Wave 1-C  
Files touched: `file_watcher.py`, `../../tests/test_file_watcher.py`, `HANDOFF.md` (this file, appended)

---

## Files Touched

| File | Action |
|---|---|
| `tp_transcriber/services/file_watcher.py` | **Created** — `WavFolderWatcher` |
| `tests/test_file_watcher.py` | **Created** — pytest suite |
| `tp_transcriber/services/HANDOFF.md` | **Appended** |

---

## Public Symbols Added

All symbols live in `tp_transcriber.services.file_watcher`.

```python
class WavFolderWatcher(QObject):
    changed: Signal                              # () — debounced FS event

    def __init__(self, parent: QObject | None = None) -> None
    def set_directory(self, path: Path | None) -> None
    def directory(self) -> Path | None
```

**Behaviour:**
- Watches one directory for any filesystem change (file additions, removals,
  renames) using `QFileSystemWatcher.addPath` on the **directory only** —
  never on individual files.
- Coalesces rapid event bursts into a single `changed` emission via a 200 ms
  single-shot `QTimer` debounce.  Calling `QTimer.start()` on an already-running
  timer restarts it from zero, so only the final event in a burst triggers the
  emission.
- `set_directory(None)` removes all watched paths and stops the debounce timer.
- `set_directory(p)` removes any previously watched directory before adding `p`.
  If `p` does not exist, `addPath` silently no-ops; `directory()` still returns
  `p` so the caller can try again later.
- If the watched directory is **deleted** mid-watch, Qt still fires
  `directoryChanged`; the debounce runs and `changed` is emitted once so the
  consumer can re-scan and discover the gone state.

---

## Contracts Assumed About Other Agents

None.  `WavFolderWatcher` depends only on `PySide6.QtCore` — no new top-level
packages required.

---

## What Wave 3 (main_window.py) Needs

1. **Import and instantiate:**
   ```python
   from tp_transcriber.services.file_watcher import WavFolderWatcher

   # inside MainWindow.__init__:
   self._watcher = WavFolderWatcher(parent=self)
   self._watcher.changed.connect(self._on_wav_folder_changed)
   ```

2. **Set the directory from `_open_directory`:**
   ```python
   def _open_directory(self, path: Path) -> None:
       ...
       self._watcher.set_directory(path)
   ```

3. **Re-scan on change:**
   ```python
   def _on_wav_folder_changed(self) -> None:
       if self._current_dir is not None:
           self._open_directory(self._current_dir)
   ```

4. **Teardown is automatic** — `QFileSystemWatcher` and `QTimer` are parented
   to the `WavFolderWatcher`, which is parented to `MainWindow`.  Qt's
   parent-child ownership destroys everything when the window closes.

---

## Test Run Status

The Linux sandbox environment was unavailable during this wave, preventing
`pytest tests/test_file_watcher.py` from being executed.  The tests have been
reviewed statically; correctness was verified against Qt documentation and
the existing test patterns in the codebase.

**Wave 3 should run `pytest tests/test_file_watcher.py -v` before merging.**

---

# HANDOFF — W1-G: Speaker Diarisation Service

Agent: W1-G  
Phase: Wave 1-G  
Files touched: `diarisation.py` (new), `../../tests/test_diarisation_smoke.py` (new), `HANDOFF.md` (this file, appended)

---

## Files Touched

| File | Action |
|------|--------|
| `tp_transcriber/services/diarisation.py` | **Created** — `DiarisationService` + `diarisation_service` singleton |
| `tests/test_diarisation_smoke.py` | **Created** — pytest suite (always-run + pyannote-gated) |
| `tp_transcriber/services/HANDOFF.md` | **Appended** |

---

## Public Symbols Added

All symbols live in `tp_transcriber.services.diarisation`.

```python
_UNKNOWN_SPEAKER: str = "SPEAKER_?"   # module constant

def _overlap(seg_start, seg_end, turn_start, turn_end) -> float
def _assign_speakers(segments: list[dict], diarization: Any) -> list[dict]
def _resolve_token(explicit: str | None) -> str | None

class DiarisationService:
    def is_available(self) -> bool
    def diarise(
        self,
        wav_path: Path,
        segments: list[dict],
        *,
        hf_token: str | None = None,
        progress_callback: Callable[[float], None] = lambda f: None,
    ) -> list[dict]

diarisation_service = DiarisationService()   # module singleton
```

### `diarise()` return value

Returns a **new** list of segment dicts (originals never mutated).
Each dict is a shallow copy of the input with an additional `"speaker"` key:

```json
[
  {"start": 0.0, "end": 2.5, "text": " Hello.", "speaker": "SPEAKER_00"},
  {"start": 2.5, "end": 5.1, "text": " How are you?", "speaker": "SPEAKER_01"},
  {"start": 9.0, "end": 11.0, "text": " Gap here.", "speaker": "SPEAKER_?"}
]
```

On failure (pyannote absent, no token, inference error) the original list is
returned **unchanged** and a warning is logged — the caller never sees an exception.

---

## New Dependency (optional, not in pyproject.toml)

`pyannote.audio>=3.1` is **intentionally not added** to `pyproject.toml` because
it is an optional heavy dependency (pulls in torch, torchaudio, huggingface-hub,
etc.).  If the project decides to make diarisation a first-class feature, add:

```toml
[project.optional-dependencies]
diarisation = ["pyannote.audio>=3.1"]
```

Install with `pip install -e ".[diarisation]"` or `uv sync --extra diarisation`.

---

## User Setup Requirements

Users who want speaker diarisation must:

1. **Install pyannote.audio:**
   ```bash
   pip install "pyannote.audio>=3.1"
   # or:
   uv add pyannote.audio
   ```

2. **Accept the model licences** (one-time, logged-in HuggingFace account required):
   - https://huggingface.co/pyannote/speaker-diarization-3.1
   - https://huggingface.co/pyannote/segmentation-3.0

3. **Provide a HuggingFace token** via one of:
   - `export HF_TOKEN=hf_...` in the shell
   - App settings UI (once Wave 1-A settings module ships — see token resolution below)

---

## HF Token Resolution Order

```
1. explicit hf_token kwarg to diarise()
2. settings.current_settings().hf_token   ← Wave 1-A integration point
3. os.environ["HF_TOKEN"]
```

The settings import is wrapped in a broad `except Exception` so the module
stays clean if Wave 1-A has not shipped yet.

---

## Contracts Assumed About Other Agents

### Wave 1-A — Settings module

Assumed interface (tolerated absence):
```python
# tp_transcriber/services/settings.py  (Wave 1-A)
def current_settings() -> Settings: ...

@dataclass
class Settings:
    hf_token: str = ""
    diarisation_enabled: bool = False
    ...
```

If this module does not exist, `_resolve_token` falls back silently to
`os.environ["HF_TOKEN"]` — no breakage.

### Segment dict schema

The `segments` argument is expected to have at minimum `"start"` and `"end"`
float keys per dict, matching the schema produced by
`whisper_service.transcribe()["segments"]` and stored in
`<APP_DATA>/transcripts/{id}.segments.json`.

---

## What Wave 2-A (TranscriptionWorker) Needs

Wave 2-A adds diarisation as an optional post-processing step after Whisper
returns. Suggested pattern inside `TranscriptionWorker.run()`:

```python
from tp_transcriber.services.diarisation import diarisation_service

# After whisper finishes and segments are available:
segments = result.get("segments", [])

# Gate on a settings flag so users who haven't set up pyannote aren't affected.
try:
    from tp_transcriber.services import settings as _s
    diar_enabled = _s.current_settings().diarisation_enabled
except Exception:
    diar_enabled = False

if diar_enabled and diarisation_service.is_available():
    segments = diarisation_service.diarise(
        self.path,
        segments,
        progress_callback=lambda f: self.progress.emit(int(f * 100), 100),
    )

# Persist enriched segments to {id}.segments.json as before.
```

**Key point:** Wave 2-A should persist `segments` (which now has `"speaker"` keys)
to the `.segments.json` sidecar.  The schema is backwards-compatible — consumers
that don't know about `"speaker"` simply ignore the key.

---

## What Wave 3 (main_window.py) Needs

No direct changes to `main_window.py` are required for the diarisation service
itself.  The UI impact is:

- The **transcript view** (`transcript_view.py`) may want to display speaker
  labels alongside segment text — that is a separate UI wave concern.
- The **settings panel** (future) should include a "Diarisation" section with:
  - Enable/disable toggle
  - HF token input field (masked, stored via the Wave 1-A settings module)

Wave 3 can check diarisation availability like this:
```python
from tp_transcriber.services.diarisation import diarisation_service
is_diar_available = diarisation_service.is_available()
```

---

## Test Coverage

The test suite (`tests/test_diarisation_smoke.py`) is split into two sections:

**Always-run (no pyannote needed):**
- Module imports cleanly without pyannote
- Singleton exists and is the right type
- `is_available()` returns `bool`, never raises
- `is_available()` → `False` when pyannote import is blocked (monkeypatched)
- `is_available()` → `False` when token is absent
- `diarise()` returns original segments unchanged when pyannote missing
- `diarise()` returns original segments unchanged when no token
- `diarise()` on empty list returns `[]`
- `_assign_speakers()` picks max-overlap speaker
- `_assign_speakers()` assigns `SPEAKER_?` for zero-overlap segments
- `_assign_speakers()` never mutates input dicts
- `_overlap()` arithmetic correctness
- `diarise()` returns original segments when pipeline raises at inference time

**pyannote-only (skipped without install + token):**
- `is_available()` → `True` (live environment)
- End-to-end `diarise()` on a real WAV: checks structure, speaker keys, progress callbacks, pipeline caching

Run always-run tests at any time:
```bash
pytest tests/test_diarisation_smoke.py -v
```

Run full suite (requires pyannote + `HF_TOKEN`):
```bash
HF_TOKEN=hf_... pytest tests/test_diarisation_smoke.py -v
```

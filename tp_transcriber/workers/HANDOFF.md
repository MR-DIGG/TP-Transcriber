# W2-A Handoff — Whisper service + transcription worker

## Files touched

| File | Change type |
|---|---|
| `tp_transcriber/services/whisper_service.py` | Modified |
| `tp_transcriber/workers/transcription_worker.py` | Modified |

---

## Public symbols added / changed

### `whisper_service.py`

**`WhisperService.transcribe(path, size, language, word_timestamps=True)`**
- Added `word_timestamps: bool = True` parameter (4th positional, keyword-safe).
- Forwarded verbatim to `model.transcribe(..., word_timestamps=word_timestamps)`.
- When `True`, each segment in `result["segments"]` gains a `"words"` key:
  ```python
  [{"start": float, "end": float, "text": str}, …]
  ```
- Default is `True`; pass `False` only in tests or CLI paths that don't need
  per-word timing (saves a few percent inference time).

### `transcription_worker.py`

**New signal: `progress_elapsed = Signal(int)`**
- Emitted every ~1 second while the blocking `whisper_service.transcribe` call
  is running.
- Payload is `int` seconds elapsed since transcription started (monotonic clock,
  never negative).
- Driven by a daemon `threading.Thread` (not a `QTimer`) because `run()` is a
  blocking call with no Qt event loop active on the worker thread.  PySide6
  signal emission is thread-safe, so cross-thread delivery is automatically
  queued.

**Diarisation hook (step 4 in `run()`)**
- Guarded by `getattr(s, "enable_diarisation", False)` so it degrades cleanly
  if the settings dataclass hasn't gained that field yet.
- On failure the exception is caught, a `WARNING` is logged, and transcription
  continues with the original segments — the UI never sees an error from this
  path alone.

**Segment shape (after this wave)**
```python
{
    "id":     int,
    "start":  float,
    "end":    float,
    "text":   str,
    "tokens": list[int],
    "words":  [{"start": float, "end": float, "text": str}, …],  # NEW
    # when diarisation ran:
    "speaker": str,   # e.g. "SPEAKER_00" or "SPEAKER_?"          # OPTIONAL
}
```

**`finished_` payload shape (unchanged fields, new guarantee)**
```python
{
    # --- All standard whisper keys (text, language, segments, …) ---
    "segments":          list[dict],   # enriched shape above; persist as-is
    "word_count":        int,
    "suggested_filename": str,
    "duration_sec":      float,
}
```

---

## Contracts assumed about other agents

| Agent | Assumption |
|---|---|
| Wave 1-G (diarisation_service) | `diarisation_service.is_available()` and `diarisation_service.diarise(wav_path, segments)` exist exactly as found in `tp_transcriber/services/diarisation.py`. The service was already shipped — no stub needed. |
| Wave 1-A (settings) | `current_settings()` exists in `tp_transcriber.settings` and returns an object. `enable_diarisation` attribute is optional; absence is handled with `getattr(s, "enable_diarisation", False)`. |
| Wave 2-B (waveform widget) | Will read `"words"` from each segment dict in the `finished_` / `segment` payloads. The key is always present when whisper runs with `word_timestamps=True` (i.e. always, in this worker). |
| Wave 3 (main_window) | Must connect `worker.progress_elapsed.connect(self._update_elapsed_label)`. The label should format as `"TRANSCRIBING · MM:SS"` where `MM = elapsed // 60` and `SS = elapsed % 60`. Wave 3 persists `payload["segments"]` (which already carries words + speaker) directly to `{id}.segments.json` — no further enrichment is needed. |

---

## Notes for Wave 3

1. **New signal to wire up:** `TranscriptionWorker.progress_elapsed(int)` — connect
   it to whatever label/widget shows the live transcription timer in the status bar.

2. **`finished_` payload is write-ready:** `payload["segments"]` is a plain Python
   list of dicts that matches the `{id}.segments.json` schema exactly.  JSON-dump
   it directly; no reshaping required.

3. **Diarisation toggle:** To enable diarisation, add `enable_diarisation: bool = False`
   to the `Settings` dataclass in `tp_transcriber/settings.py` and wire a checkbox
   in the Settings dialog.  The worker already reads this field defensively.

---

## No new top-level dependencies

All additions use stdlib (`threading`, `time`, `logging`) and existing project
dependencies (`PySide6`, `openai-whisper`).  `pyannote.audio` is an optional
dependency, already documented in the diarisation service's own HANDOFF.

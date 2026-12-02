# TP TRANSCRIBER — MASTER PLAN

A local-first, Whisper-powered transcription studio for `.wav` files.
Sleek. Futuristic. Sharp 90° corners. Built in Python + PySide6.

---

## 1. Vision

TP Transcriber turns a folder of voice recordings into a searchable, named library of transcripts. The app is local — no cloud, no upload. The user picks a directory, sees their `.wav` files rendered as minimalist cards, clicks one, hits TRANSCRIBE, and watches the text stream in. Each transcript is saved beside a friendly name and a pointer back to the original audio. If the audio later gets moved or deleted, the transcript and its name stay — the entry just flags itself as `MISSING SOURCE`.

The product is opinionated about look-and-feel: dark mode, sharp edges, monospace typography for technical content, thin sans-serif for headers, single-pixel borders, no gradients, restrained motion. Think DAW meets terminal meets Bauhaus.

---

## 2. Locked-in Tech Decisions

| Layer | Choice | Rationale |
|---|---|---|
| Language | Python 3.11+ | Required by openai-whisper, modern typing |
| GUI | **PySide6** (Qt 6) | Full QSS control for the aesthetic; sharp corners, custom title bar, smooth threading |
| Transcription | **openai-whisper** (local) | Reference OpenAI implementation, runs offline once the model is cached |
| Storage | **SQLite + sidecar `.txt`** | Metadata in DB, raw text in human-readable files |
| Audio I/O | `wave` (stdlib) + `ffmpeg` (system) | Whisper already requires ffmpeg |
| Packaging | `uv` for dev, `PyInstaller` for distribution | Fast dev loop, single-folder ship |

Dependencies:

```toml
[project]
name = "tp-transcriber"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "PySide6>=6.6",
  "openai-whisper>=20231117",
  "torch>=2.1",
  "platformdirs>=4.0",
  "mutagen>=1.47",
  "numpy>=1.26",
]
```

System prerequisite: `ffmpeg` on PATH. Phase 1 documents this. Phase 7 bundles it.

---

## 3. Project Layout

```
TP Transcriber/
├── PLAN.md                       <- this file
├── README.md
├── pyproject.toml
├── main.py                       <- python -m tp_transcriber entry
├── assets/
│   ├── fonts/                    <- Inter, JetBrains Mono
│   └── icons/                    <- SVGs (waveform, mic, folder, x)
└── tp_transcriber/
    ├── __init__.py
    ├── app.py                    <- QApplication + theme bootstrap
    ├── config.py                 <- paths, constants, defaults
    ├── models/
    │   ├── entry.py              <- TranscriptionEntry dataclass
    │   └── db.py                 <- SQLite layer
    ├── services/
    │   ├── audio_scanner.py      <- walks directory for .wav, reads metadata
    │   ├── whisper_service.py    <- loads + caches Whisper model
    │   ├── waveform.py           <- generates downsampled peaks
    │   └── reconciler.py         <- links entries ↔ files, detects missing
    ├── workers/
    │   └── transcription_worker.py  <- QThread, streams segments via signals
    └── ui/
        ├── main_window.py        <- QMainWindow shell
        ├── theme/
        │   ├── palette.py
        │   ├── style.qss         <- the master stylesheet
        │   └── icons.py
        └── widgets/
            ├── titlebar.py       <- custom frameless title bar
            ├── sidebar.py        <- directory + file list + entry list
            ├── file_card.py
            ├── entry_card.py
            ├── waveform_widget.py
            ├── transcript_view.py
            ├── action_bar.py
            └── status_bar.py
```

---

## 4. Data Model

### 4.1 SQLite schema

```sql
CREATE TABLE entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,            -- user-given display name
    source_filename TEXT NOT NULL,            -- "recording_03.wav"
    source_dir      TEXT NOT NULL,            -- directory at time of transcribe
    file_hash       TEXT,                     -- SHA256, used to re-link on rename
    duration_sec    REAL,
    language        TEXT,
    model_size      TEXT,                     -- tiny|base|small|medium|large
    word_count      INTEGER,
    transcript_path TEXT NOT NULL,            -- relative path to .txt sidecar
    status          TEXT NOT NULL DEFAULT 'linked',  -- linked|missing|modified
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_source_filename ON entries(source_filename);
CREATE INDEX idx_file_hash       ON entries(file_hash);
```

### 4.2 On-disk layout

Stored in `platformdirs.user_data_dir("TPTranscriber")`:

```
<app_data>/
├── db/entries.sqlite
├── transcripts/{id}.txt          <- raw transcript text
└── waveforms/{id}.png            <- cached waveform preview
```

A future migration column is reserved for `segments_json` if we ever want word-level timestamps.

---

## 5. Aesthetic System

### 5.1 Color tokens (`palette.py`)

```python
BG_DEEP     = "#0A0A0F"   # window background
BG_SURFACE  = "#12121A"   # cards, sidebar
BG_ELEVATED = "#1A1A24"   # focused card, modal
BORDER      = "#2A2A3A"   # 1px hairlines
BORDER_HOT  = "#3A3A55"   # hover
ACCENT      = "#00F0FF"   # primary cyan — active state, focus, progress
ACCENT_DIM  = "#0099A8"   # pressed
WARN        = "#FFB800"   # modified-source state
ERROR       = "#FF006E"   # missing source, fatal errors
TEXT        = "#E4E4ED"
TEXT_DIM    = "#8B8B9E"
TEXT_MUTE   = "#5A5A6E"
```

### 5.2 Typography

- **Display / headers** — Inter, weight 200–300, uppercase with 0.15em tracking.
- **Body** — Inter Regular 13–14px.
- **Mono** — JetBrains Mono 12–13px, for filenames, durations, timestamps, transcript text.

### 5.3 Layout rules

- `border-radius: 0` everywhere.
- 1px borders only — never 2px.
- 16px outer padding, 12px inner padding, 8px gap units.
- Hover: border color shifts to `BORDER_HOT`; no fills.
- Focus / selected: 1px `ACCENT` left bar on cards, never a full-color background.
- Motion: 150ms ease-out. No bouncy easings.
- No drop shadows. No gradients. Optional 1px scanline backdrop in the title bar area.

### 5.4 Window chrome

Frameless `QMainWindow` with a custom title bar (Windows + macOS; on Linux we'll fall back to native frame if the WM doesn't cooperate). The title bar is 36px tall, draggable, contains `─ TP TRANSCRIBER` in tracked uppercase plus three square min / max / close buttons.

---

## 6. UI Layout

```
┌────────────────────────────────────────────────────────────────────┐
│  ─ TP TRANSCRIBER ───────────────────────────────   _   ☐   ✕     │
├─────────────────────────┬──────────────────────────────────────────┤
│ DIRECTORY               │  ENTRY ▸ Q4 Strategy Meeting             │
│ ~/Recordings/2026/05    │  source: recording_03.wav · 12:43 · en   │
│ [ BROWSE ]              │                                          │
│                         │  ▓░▓▓░░▓░░▓▓▓░░░▓░░▓▓░░▓░░░▓▓░░▓░▓░░    │
│ ── FILES (12) ──────    │                                          │
│ │ recording_01.wav      │  [ TRANSCRIBE ]  [ PLAY ]  [ RENAME ]    │
│ │   00:42 · 4.1 MB      │                                          │
│ ▌ recording_02.wav  ▣   │  ──── TRANSCRIPT ──────────────────────  │
│ │ recording_03.wav  ▣   │                                          │
│ │ recording_04.wav      │  Yeah so on Q4, the priority is going    │
│ │ ...                   │  to be retention. We're seeing churn at  │
│                         │  about 4.2% which is honestly higher     │
│ ── ENTRIES (5) ─────    │  than the model predicted...             │
│ │ Q4 Strategy Meeting   │                                          │
│ │   ▣ recording_03.wav  │                                          │
│ ▌ Daily Standup 05-12   │                                          │
│ │ ◇ MISSING SOURCE      │                                          │
│ │   was: standup.wav    │                                          │
├─────────────────────────┴──────────────────────────────────────────┤
│ ● READY      model: base      lang: auto      00:00 / 12:43       │
└────────────────────────────────────────────────────────────────────┘
```

### 6.1 Sidebar (280px wide, fixed)

Three stacked sections, each with a tracked uppercase header and a thin divider line.

- **DIRECTORY** — current path (truncated middle-ellipsis if long) and a `[ BROWSE ]` button.
- **FILES (n)** — every `.wav` in the directory rendered as a FileCard:
  - Filename in mono, duration `mm:ss`, size in MB.
  - Right-side glyph: `▣` if a transcript exists for this file, `□` if not.
  - 1px left bar in `ACCENT` when selected.
- **ENTRIES (n)** — every transcription stored in the DB rendered as an EntryCard:
  - Custom name on top in body sans, source filename below in dim mono.
  - State indicator: `▣` linked, `◇` missing, `△` modified.

### 6.2 Main pane

- **Header** — entry/file name (click to edit inline), metadata pills (`12:43`, `en`, `base`).
- **Waveform** — 80px tall, vertical lines, no smoothing. Scrub bar on click when audio is playing.
- **Action bar** — `[ TRANSCRIBE ]` / `[ RE-TRANSCRIBE ]` / `[ PLAY ]` / `[ RENAME ]` / `[ DELETE ENTRY ]`. Buttons are 32px tall sharp rectangles with 1px borders.
- **Transcript view** — `QTextEdit`, monospace, read-only by default; double-click to enter edit mode; Cmd/Ctrl+S to save edits back to the `.txt`.

### 6.3 Status bar

`● READY` / `● TRANSCRIBING…` / `● ERROR` indicator, current model, current language, playback position. The dot color shifts: dim cyan for ready, pulsing cyan during transcription, magenta on error.

---

## 7. Whisper Integration

### 7.1 Service singleton

`WhisperService` lazy-loads the model on first transcribe call. The chosen model size is sticky in settings.

```python
class WhisperService:
    def __init__(self):
        self._model = None
        self._model_size = "base"

    def ensure_loaded(self, size: str):
        if self._model is None or size != self._model_size:
            self._model = whisper.load_model(size)
            self._model_size = size
        return self._model
```

### 7.2 Threading

openai-whisper is blocking. We wrap each transcription in a `QThread` so the UI stays alive.

```python
class TranscriptionWorker(QThread):
    progress  = Signal(int)        # 0–100
    segment   = Signal(dict)       # {start, end, text}
    finished_ = Signal(dict)       # final entry dict
    failed    = Signal(str)

    def run(self):
        try:
            model = whisper_service.ensure_loaded(self.model_size)
            # whisper.transcribe yields segments via a callback hook we monkeypatch,
            # OR we run it once and emit segments after the fact.
            result = model.transcribe(
                self.path,
                language=self.language or None,
                fp16=False,
                verbose=False,
            )
            for seg in result["segments"]:
                self.segment.emit(seg)
            self.finished_.emit({
                "text": result["text"],
                "language": result["language"],
                "segments": result["segments"],
            })
        except Exception as exc:
            self.failed.emit(str(exc))
```

For true streaming progress we'll later swap in a custom segment-by-segment loop that calls `model.transcribe` on audio chunks — but v1 ships with whole-file transcription and a determinate-after-load progress bar driven by audio-position vs total duration.

### 7.3 Model UX

- Model picker in Settings: `tiny` (~40MB) / `base` (~140MB) / `small` (~460MB) / `medium` (~1.5GB) / `large` (~3GB).
- First use of a model triggers a download. We show a modal with a determinate progress bar.
- Warning ribbon if `medium`/`large` selected on a machine without CUDA.

---

## 8. Core Workflows

### 8.1 Select directory
1. User clicks `[ BROWSE ]`.
2. `QFileDialog.getExistingDirectory` opens.
3. `audio_scanner.scan(path)` returns a list of `WavFile(path, duration, size_bytes)`.
4. Sidebar repopulates FileCards.
5. `reconciler.reconcile(entries, files)` updates entry statuses (linked/missing/modified).

### 8.2 Transcribe
1. User selects a FileCard, clicks `[ TRANSCRIBE ]`.
2. Dialog asks for a name (default: filename without extension).
3. `TranscriptionWorker` starts; status bar switches to `● TRANSCRIBING…`.
4. Transcript view streams text as `segment` signals fire.
5. On `finished_`: write `<app_data>/transcripts/{id}.txt`, insert DB row, refresh sidebar.
6. FileCard now shows `▣`, new EntryCard appears in the entries list.

### 8.3 Open an existing entry
1. User clicks an EntryCard.
2. Load the `.txt` and DB row.
3. If `status == linked` → show full controls.
4. If `status == missing` → show `◇ MISSING SOURCE` banner, hide `[ RE-TRANSCRIBE ]` and `[ PLAY ]`, keep `[ RENAME ]` and `[ DELETE ]`. The transcript text is still fully visible.
5. If `status == modified` → show `△ SOURCE MODIFIED` warning, allow re-transcribe.

### 8.4 Rename
- Click the entry name in the main header → it becomes a `QLineEdit`. Enter commits. Updates DB.

### 8.5 Reconciliation (the "missing file" magic)
Run every time the directory changes or the app starts:

```python
for entry in db.all_entries():
    candidate = Path(current_dir) / entry.source_filename
    if not candidate.exists():
        entry.status = "missing"
    else:
        if entry.file_hash and hash_file(candidate) != entry.file_hash:
            entry.status = "modified"
        else:
            entry.status = "linked"
db.upsert_all(entries)
```

Hashing is opportunistic — we only hash when the file is small enough or when the user explicitly asks for an integrity check. For v1, name-match alone is enough to call something `linked`.

---

## 9. Waveform Rendering

- Read the WAV with the stdlib `wave` module, downsample to ~500 peak buckets.
- Render in a custom `QWidget.paintEvent` using `QPainter` with `Antialiasing=False` so the bars stay crisp.
- Cache PNG keyed on `file_hash` (or `mtime+size` if we haven't hashed yet) under `<app_data>/waveforms/`.

---

## 10. Phased Roadmap

### Phase 0 — Scaffolding (this PR)
- pyproject.toml, package structure, `main.py`, empty `QMainWindow` with QSS loaded.
- Palette and base stylesheet in place; window opens dark with sharp corners.

### Phase 1 — Directory + file list
- BROWSE button, directory scan, FileCard widgets.
- No transcription yet; cards show real durations.

### Phase 2 — Database layer
- SQLite migrations, `TranscriptionEntry` dataclass, CRUD helpers.
- App boots, opens DB, reads zero entries.

### Phase 3 — Whisper end-to-end (rough)
- `WhisperService` + `TranscriptionWorker`.
- Single button transcribes selected file, dumps text into a `QTextEdit`.
- Save to `.txt` and DB on completion.

### Phase 4 — Polish & EntryCards
- Sidebar entries section, click-to-load.
- Inline rename, transcript view styling, action bar.
- Custom frameless title bar.
- Waveform widget.

### Phase 5 — Missing-file handling
- Reconciler runs on directory change.
- Missing / modified banners.
- Delete entry confirmation.

### Phase 6 — Settings + shortcuts
- Settings modal (model size, language, accent color variant).
- Keyboard shortcuts: `Cmd/Ctrl+O` open directory, `Cmd/Ctrl+T` transcribe selected, `Space` play, `Cmd/Ctrl+R` rename.
- First-run model download UX.

### Phase 7 — Distribution
- PyInstaller `--onedir` build.
- Bundle ffmpeg.
- Optional auto-update via a JSON manifest check on launch.

---

## 11. Risks & Open Questions

- **CPU speed.** openai-whisper on CPU can take 1× audio duration on `base`, 3–5× on `medium`. Set user expectations in the UI ("transcribing 12:43 of audio… typically takes 5–10 minutes on this machine").
- **First-run model download** is 140MB–3GB depending on size. We need a clean download modal.
- **ffmpeg dependency** must be installed; document loudly in Phase 1, bundle in Phase 7.
- **Frameless windows on Linux** misbehave under some tiling WMs. Fallback to native frame if `QGuiApplication.platformName()` reports a problematic platform.
- **Memory** — large model + 30-minute audio peaks around 4–5GB RSS. Document minimum specs.
- **WAV playback** — `QMediaPlayer` uses native backends and can be flaky for `.wav`; we may switch to `sounddevice` for the PLAY button.
- **Re-link by hash** — if a user renames a source file, name-match alone misses the link. Hash-match catches it but costs read time. v1 uses name-match; hash re-link is a stretch goal.

---

## 12. v1.0 Acceptance Criteria

1. Open the app to a dark, sharp-cornered window with the TP TRANSCRIBER title bar.
2. Click BROWSE, pick a folder, see every `.wav` inside listed as a minimalist card with duration and size.
3. Click a file → see metadata + waveform in the main pane.
4. Click TRANSCRIBE → name the entry → watch the transcript stream in.
5. Close and re-open the app → the entry is still there, the transcript is still readable.
6. Move or delete the source WAV → re-open the directory → the entry is flagged `◇ MISSING SOURCE` and the transcript is still readable and renameable.
7. The whole experience feels like a piece of equipment, not a web form.

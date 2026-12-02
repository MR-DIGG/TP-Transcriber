# TP Transcriber — Feature Implementation Agent Prompts

This document orchestrates 12 features into **three sequential waves** of work.
Inside each wave the prompts are **safe to run in parallel** — file ownership
is disjoint by design, so two agents running at the same time will never
edit the same file.

## Orchestration overview

| Wave | Agents | Parallel? | Why this wave |
|------|--------|-----------|---------------|
| 1 — Foundation | 7 | **Yes** — all new files | Build self-contained modules and widgets that don't touch any existing file |
| 2 — Existing-widget upgrades | 4 | **Yes** — one big existing file per agent | Each agent owns one major existing file completely |
| 3 — Integration | 1 | Sequential | Wire everything together inside `main_window.py` |

**Run order:** finish Wave 1 in parallel → wait for all 7 → start Wave 2 in
parallel → wait for all 4 → run Wave 3. Total wall-clock ≈ slowest agent in
Wave 1 + slowest in Wave 2 + Wave 3.

**Why not all 12 at once:** several features touch the same existing file
(`transcript_view.py`, `sidebar.py`, `main_pane.py`, `main_window.py`).
Multiple agents on one file produces merge conflicts. Sequencing into
waves where each agent owns one file solves this without serialising the
whole thing.

---

## Shared context (paste at the top of EVERY agent prompt)

```
You are working on TP Transcriber, a local Python app that transcribes .wav
files using OpenAI Whisper and lets the user manage them as named entries.

Stack: Python 3.11+, PySide6 (Qt 6), openai-whisper, SQLite, platformdirs.
Project root: C:\Users\iguth\Documents\Claude\Projects\TP Transcriber.

READ FIRST: PLAN.md and PLAYER_PLAN.md in the project root for the existing
design and aesthetic. AGENT_PROMPTS.md shows the parallel-agent pattern this
codebase already uses. Read these before touching anything.

AESTHETIC CONTRACT (non-negotiable):
- Dark mode.  Background #0A0A0F.  Surface #12121A.  Border #2A2A3A.
- Accent cyan #00F0FF.  Error magenta #FF006E.  Warn amber #FFB800.
- Sharp 90-degree corners EVERYWHERE.  border-radius: 0 always.
- 1px borders only.  No 2px, no shadows, no gradients (gradient OK inside
  custom QPainter paint events; never via QSS).
- Inter for sans-serif, JetBrains Mono for filenames/timestamps/transcripts.
- Uppercase headers with 1.5-3px letter spacing, weight 200-300.
- Colour tokens live in tp_transcriber/ui/theme/palette.py — IMPORT them,
  do not hard-code hex codes in Python.  The QSS file may repeat them.
- Motion: 150ms ease-out max.  No bouncy easings.

RULES OF ENGAGEMENT:
- Only edit files in your OWNED list (specified below).  Read-only access
  to every other file in the project.
- If you need an interface that another wave will produce, mock it inline
  and document the assumed contract in a HANDOFF note at the bottom of
  your owned file.
- Use type hints. Use dataclasses. Keep heavy imports (torch, whisper,
  pyannote) LOCAL to the methods that need them so app boot stays fast
  in environments where they aren't installed.
- Do NOT touch main_window.py unless explicitly listed in your owned
  files — the Wave 3 integration agent owns that file exclusively.
- Do NOT add new top-level dependencies without flagging them in your
  agent's HANDOFF note.

EXISTING ARCHITECTURE QUICK REFERENCE:
- tp_transcriber/app.py — QApplication bootstrap
- tp_transcriber/config.py — paths and defaults (APP_DATA_DIR, TRANSCRIPTS_DIR,
  DEFAULT_MODEL_SIZE, DEFAULT_LANGUAGE, etc.)
- tp_transcriber/models/db.py — SQLite EntryStore
- tp_transcriber/models/entry.py — TranscriptionEntry dataclass
- tp_transcriber/services/whisper_service.py — WhisperService singleton
- tp_transcriber/workers/transcription_worker.py — QThread that runs whisper
- tp_transcriber/services/audio_player.py — QMediaPlayer wrapper
- tp_transcriber/ui/main_window.py — top-level integration glue (Wave 3 only)
- tp_transcriber/ui/widgets/{sidebar,main_pane,transcript_view,header_bar,
  action_bar,audio_player_widget,waveform_widget,file_card,entry_card,
  titlebar,window_chrome,section_header,accent_line,sidebar}.py
- tp_transcriber/ui/theme/{palette.py,style.qss}

Transcripts persist as:
  <APP_DATA_DIR>/transcripts/{id}.txt           — plain text
  <APP_DATA_DIR>/transcripts/{id}.segments.json — segment timing data
       schema: [{"start": float, "end": float, "text": str,
                 "words"?: [{"start": float, "end": float, "text": str}]}]

When you finish, append a section to a HANDOFF.md file in the folder of
your owned files (create one if it doesn't exist) listing: files touched,
public symbols added, contracts you assumed about other agents, and
anything Wave 3 needs to know.
```

---

# WAVE 1 — Foundation modules (7 parallel agents)

All seven agents in this wave create **new files only**. They do not modify
any existing source file. Run them in any order, in parallel.

---

## Prompt W1-A — Settings system

**Owns:**
- `tp_transcriber/settings.py` (NEW)
- `tp_transcriber/ui/widgets/settings_dialog.py` (NEW)

**Goal.** Build the persistent settings layer plus a polished Settings
dialog. Settings is the foundation other features (keyboard shortcuts,
model picker, accent colour) hang off; it must land before Wave 3 can
wire menu items to it.

**What to build:**

`settings.py`:
- `Settings` dataclass (frozen=False) with these fields, each with the
  current `config.py` constant as default:
    - `model_size: str = "base"`        # one of "tiny"|"base"|"small"|"medium"|"large"
    - `language: Optional[str] = None`  # None = whisper auto-detect
    - `accent_color: str = "cyan"`      # one of "cyan"|"magenta"|"amber"|"lime"
    - `default_name_format: str = "{stem}"`   # see below
    - `keybinds: dict[str, str]`        # action_name → QKeySequence string
- Default `keybinds` table (8 actions — pick reasonable defaults):
    `transcribe_selected`, `play_pause`, `seek_back_5s`, `seek_forward_5s`,
    `rename_entry`, `delete_entry`, `focus_search`, `open_settings`
- `load() -> Settings` / `save(Settings) -> None`, persisting to
  `<APP_DATA_DIR>/settings.json` via stdlib json. Tolerate missing keys
  and corrupt files by falling back to defaults and logging a warning.
- Module-level `current_settings()` accessor that lazy-loads once and
  caches; `update_settings(Settings)` writes and refreshes the cache.

`settings_dialog.py`:
- `SettingsDialog(QDialog)` with a tabbed layout: **General**,
  **Keyboard shortcuts**, **About**.
- General tab:
    - Model picker — radio buttons OR a combo. Label each option with
      "(default)" beside `base`, plus a short helper line under each
      explaining trade-offs compared to the default. EXACT WORDING the
      user asked for:
        - `tiny`  — "smallest and fastest; lower accuracy than base"
        - `base` — "(default) good balance for English on CPU"
        - `small` — "better accuracy than base; about 3× slower"
        - `medium` — "much better accuracy; needs a GPU for reasonable speed"
        - `large` — "best accuracy; multilingual; very slow on CPU"
    - Language combo (auto + common ISO codes; auto is default).
    - Accent colour — four-button row (cyan / magenta / amber / lime).
      "(default)" tag on cyan. Changing it shouldn't restyle the app
      live — just persists; Wave 3 will apply on next launch.
    - Default name format — single-line text field with a hint label
      explaining the available placeholders: `{stem}`, `{date}`,
      `{time}`. Default is `{stem}`.
- Keyboard shortcuts tab:
    - One row per action. Left column: action label
      ("Transcribe selected"). Middle column: `QKeySequenceEdit`
      pre-filled with the current binding. Right column: a small
      "Reset" link that restores the default for that row.
    - Bottom: "Restore all defaults" button.
- About tab: app name, version (read from `pyproject.toml` if easy,
  else hardcode "0.1.0"), short blurb.
- Dialog footer: standard Save / Cancel buttons. Save persists via
  `update_settings`; Cancel discards.

**Aesthetic tweaks:** the dialog must follow the existing aesthetic — 1px
borders, sharp corners, no rounded buttons, Inter for labels, mono for
shortcuts. Reuse QSS classes from style.qss where they exist; add new
selectors only if necessary and keep them additive.

**Interface contract for Wave 3:** Wave 3 will import
`from tp_transcriber.settings import current_settings, update_settings`,
read settings on app launch (to size models, set language, restyle), open
the dialog from a "Settings" menu, and apply keybinds. So your public
surface MUST be: `Settings` dataclass, `current_settings() -> Settings`,
`update_settings(Settings) -> None`, and `SettingsDialog(parent).exec()`.

**Done when:** the dialog opens standalone via a `__main__` harness at
the bottom of `settings_dialog.py`, all tabs render, Save round-trips to
disk and back.

---

## Prompt W1-B — Export service

**Owns:**
- `tp_transcriber/services/export.py` (NEW)

**Goal.** Single small module with pure functions for converting an
entry's text + segments into export formats. Zero UI; Wave 3 will wire
these into a menu.

**What to build:**

```python
def export_txt(text: str, path: Path) -> None
def export_md(entry: TranscriptionEntry, text: str, path: Path) -> None
def export_srt(segments: list[dict], path: Path) -> None
def export_vtt(segments: list[dict], path: Path) -> None
def export_docx(entry: TranscriptionEntry, text: str, path: Path) -> None  # OPTIONAL — see below
```

- TXT — write `text` verbatim, UTF-8.
- MD — write a markdown document with a front-matter-ish header: entry
  name as `# H1`, then bullets for `source file`, `duration`, `language`,
  `model`, `date`, then a blank line, then the transcript text. Plain
  monospace block formatting fine.
- SRT — standard SubRip format. Index counter starting at 1. Timestamps
  `HH:MM:SS,mmm` (comma decimal separator). Use `segments[i]["start"]`
  and `["end"]` (floats, seconds).
- VTT — WebVTT format. Starts with `WEBVTT\n\n`. Timestamps
  `HH:MM:SS.mmm` (dot decimal separator). Same segment loop as SRT.
- DOCX — OPTIONAL. If `python-docx` is already a dep (check
  `pyproject.toml`), implement it. If not, skip and document in HANDOFF
  that adding it is a stretch goal.

**Edge cases:**
- Segments may be `None` or empty. SRT/VTT should write a valid empty
  file (just the header for VTT, empty for SRT). MD should still work
  with no segments.
- Path is the FULL destination including extension; do not append your
  own extension.
- Always overwrite existing files at the target path; the caller is
  responsible for confirmation.
- Use `pathlib.Path.write_text(content, encoding="utf-8")` everywhere.

**Interface contract for Wave 3:** five free functions, all pure (no
side effects beyond writing to the given path), each raising on failure
so the caller can show an error.

**Done when:** a `__main__` block at the bottom of `export.py` exports
a synthetic entry to a tmpdir in each format and prints the resulting
file paths.

---

## Prompt W1-C — File watcher service

**Owns:**
- `tp_transcriber/services/file_watcher.py` (NEW)

**Goal.** Wrap `QFileSystemWatcher` in a small Qt service that emits a
single signal when the currently-watched directory's wav files change.
Decouples Wave 3 from the Qt detail.

**What to build:**

```python
class WavFolderWatcher(QObject):
    """Watches one directory for .wav file additions/removals/renames.

    Coalesces rapid bursts of filesystem events (Finder copy of 20 wavs
    can fire 60+ events in a few ms) into a single ``changed`` emission
    via a 200 ms debounce timer.
    """

    changed = Signal()   # emitted after a debounced filesystem event burst

    def __init__(self, parent: QObject | None = None) -> None: ...
    def set_directory(self, path: Path | None) -> None: ...
    def directory(self) -> Path | None: ...
```

**Implementation notes:**
- Use `QFileSystemWatcher.addPath` for the directory; do NOT add every
  wav file individually (that hits OS file-descriptor limits fast).
- Subscribe to `directoryChanged`; on each fire, restart a 200 ms
  single-shot `QTimer`; when the timer fires, emit `changed`.
- `set_directory(None)` clears the watcher cleanly. `set_directory(p)`
  removes any previously watched directory before adding `p`.
- Tolerate the directory being removed mid-watch: emit `changed` so the
  consumer can re-scan and discover the gone state.

**Interface contract for Wave 3:** Wave 3 will instantiate one watcher
per `MainWindow`, call `set_directory()` from `_open_directory`, and
connect `changed → _open_directory(current_dir)` (effectively a re-scan
on filesystem change).

**Done when:** small pytest at `tests/test_file_watcher.py` (NEW) that
creates a tmpdir, points a watcher at it, touches a `.wav` inside, and
asserts `changed` fired exactly once within 500 ms.

---

## Prompt W1-D — Library stats widget

**Owns:**
- `tp_transcriber/ui/widgets/library_stats.py` (NEW)

**Goal.** Small panel that summarises the library. Will be embedded into
the sidebar's DIRECTORY section by Wave 2-C; you do not touch sidebar.py.

**What to build:**

```python
class LibraryStats(QWidget):
    """Compact stats badge: '73 ENTRIES · 41H · 287K WORDS · 4.2GB'."""

    def __init__(self, parent: QWidget | None = None) -> None: ...
    def refresh(self, store: "EntryStore") -> None: ...   # recompute + repaint
```

**Visual:** a single-line label inside a 1px-bordered rectangle, padded
8px horizontal × 4px vertical. JetBrains Mono 10px, TEXT_DIM colour.
Stats separated by `·` middots. Truncate huge numbers (e.g. 1,234,567 →
"1.2M"); use raw count below 10k.

**Stats computed in `refresh`:**
- Total entry count: `len(store.list_all())`
- Total audio hours: sum of `entry.duration_sec` over linked entries;
  format as `4H 12M` if ≥ 1h else `42M`.
- Total word count: sum of `entry.word_count`; format with K/M suffixes.
- Disk usage: sum of file sizes under `TRANSCRIPTS_DIR/*.txt` and
  `*.segments.json`. Format as MB/GB.

**Performance:** `refresh` is called any time entries change. Disk
usage scan is O(n_files); cap at 1000 files for v1 (acceptable). Do not
re-walk on every UI event — only when called.

**Interface contract for Wave 2-C:** Wave 2-C will import
`LibraryStats`, instantiate one in the sidebar's DIRECTORY section
beneath the BROWSE button, and call `refresh(self._store)` after every
sidebar refresh.

**Done when:** `__main__` harness builds a fake `EntryStore`-shaped
mock with synthetic data and renders the widget.

---

## Prompt W1-E — Sidebar controls (sort + group)

**Owns:**
- `tp_transcriber/ui/widgets/sidebar_controls.py` (NEW)

**Goal.** Build the two small dropdowns the sidebar will use to sort
and group the entries list. You build them as a self-contained widget;
Wave 2-C will embed them in the sidebar.

**What to build:**

```python
class SidebarControls(QWidget):
    """A 2-row strip of small dropdowns: 'SORT BY: ▾'  'GROUP BY: ▾'."""

    sort_changed = Signal(str)   # one of "date" | "name" | "duration" | "language"
    group_changed = Signal(str)  # one of "none" | "month" | "language"

    def __init__(self, parent: QWidget | None = None) -> None: ...
    def set_sort(self, key: str) -> None: ...          # programmatically update
    def set_group(self, key: str) -> None: ...
```

**Visual:** two horizontal rows, each: a small tracked-uppercase label
("SORT BY"), then a flat-styled `QComboBox` with the choices. Combo
should be the existing dark-mode style — sharp corners, 1px border,
ACCENT on hover. Defaults: sort=date, group=none.

**Interface contract for Wave 2-C:** import `SidebarControls`, instance
between the SectionHeader for NAMED FILES and its scrollable card list,
connect the two signals to a re-render helper inside the sidebar.

**Done when:** `__main__` harness shows the strip in a dark window;
changing either combo prints the new value to stdout.

---

## Prompt W1-F — Search bar widgets

**Owns:**
- `tp_transcriber/ui/widgets/search_bar.py` (NEW)

**Goal.** Two small search-input widgets — one for the sidebar (global)
and one for the transcript view (local). They share so much UI it's
worth one file with two classes.

**What to build:**

```python
class GlobalSearchBar(QWidget):
    """Compact search input + clear button, lives above the FILES list."""

    query_changed = Signal(str)   # emits on every keystroke (debounced 150ms)
    cleared = Signal()            # emits when user hits the X
    submitted = Signal(str)       # emits on Enter

    def __init__(self, parent: QWidget | None = None) -> None: ...
    def set_query(self, q: str) -> None: ...
    def query(self) -> str: ...


class LocalSearchBar(QWidget):
    """Same widget shape, with extra Prev/Next buttons and a 'N of M' label.

    Used inside the transcript pane.  When opened with Ctrl+F, takes
    focus immediately; when closed (X or Escape), emits ``closed``.
    """

    query_changed = Signal(str)        # debounced 100ms
    next_clicked = Signal()
    prev_clicked = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None: ...
    def set_match_info(self, current: int, total: int) -> None: ...
    def open_and_focus(self) -> None: ...    # show + focus + select-all
    def close_bar(self) -> None: ...
```

**Visual:** thin horizontal strip, 1px border on bottom only, mono
JetBrains font, ACCENT focus border. Clear button as a unicode "✕" on
the right. Local bar adds "<" ">" prev/next buttons and a "3 of 12"
label in TEXT_DIM mono.

**Aesthetic:** Both widgets stay inside the contract — no rounded
corners, no shadows. Focus state: 1px ACCENT border replaces the dim
one. Disabled state: TEXT_MUTE on the placeholder.

**Interface contract:**
- Wave 2-C embeds `GlobalSearchBar` in the sidebar above UNKNOWN FILES.
- Wave 2-D embeds `LocalSearchBar` inside the MainPane, above the
  transcript view, initially hidden.

**Done when:** `__main__` harness shows both bars in a dark window.

---

## Prompt W1-G — Speaker diarisation service

**Owns:**
- `tp_transcriber/services/diarisation.py` (NEW)
- `tests/test_diarisation_smoke.py` (NEW, OPTIONAL — skip when pyannote not installed)

**Goal.** Headless service that takes a wav path and the whisper
segments, runs pyannote.audio to identify speakers, and returns the
segments enriched with per-segment speaker labels.

**Dependency:** `pyannote.audio>=3.1` and a HuggingFace token. Document
in HANDOFF that:
- User must `pip install pyannote.audio`.
- User must accept the license at
  https://huggingface.co/pyannote/speaker-diarization-3.1 and
  https://huggingface.co/pyannote/segmentation-3.0.
- User must export an `HF_TOKEN` env var (or place it in settings).
- Without these, the service degrades to a no-op and returns the
  segments unchanged.

**What to build:**

```python
class DiarisationService:
    """Lazy-loads the pyannote pipeline once and caches it."""

    def __init__(self) -> None: ...

    def is_available(self) -> bool: ...
        # True iff pyannote is importable AND a token is present

    def diarise(
        self,
        wav_path: Path,
        segments: list[dict],
        *,
        hf_token: Optional[str] = None,
        progress_callback: Callable[[float], None] = lambda f: None,
    ) -> list[dict]:
        # Returns a new list of segment dicts, each augmented with a
        # "speaker" key holding a label like "SPEAKER_00".  Original
        # input is not mutated.  If diarisation fails, returns the
        # input list unchanged and logs a warning.


diarisation_service = DiarisationService()   # module singleton
```

**Implementation notes:**
- Import pyannote LOCALLY in `diarise`, never at module top.
- Token resolution order: explicit kwarg → `settings.current_settings()`
  (if your Wave 1-A counterpart has shipped) → `os.environ["HF_TOKEN"]`.
- Assignment rule: for each whisper segment, pick the diarisation speaker
  whose [start, end] interval has the largest overlap with the
  segment's [start, end]. If no overlap, default to `"SPEAKER_?"`.
- Cache the loaded pipeline on `self._pipeline`. Reloading is expensive
  (several seconds).

**Interface contract for Wave 2-A:** the worker will optionally call
`diarisation_service.diarise(wav_path, segments)` after whisper returns,
gated by a settings flag, and persist the resulting speaker labels into
the segments JSON.

**Done when:** the module imports cleanly with or without pyannote
installed, `is_available()` returns the correct boolean for both cases,
and the optional smoke test (if you write it) is `pytest.importorskip`'d.

---

# WAVE 2 — Existing-widget upgrades (4 parallel agents)

Each agent in Wave 2 owns exactly one major existing file. Within the
wave they can run in parallel because their owned files are disjoint.
They depend on Wave 1's outputs (imports), so do not start Wave 2 until
all 7 Wave 1 prompts have completed.

---

## Prompt W2-A — Whisper service + transcription worker

**Owns:**
- `tp_transcriber/services/whisper_service.py` (MODIFY)
- `tp_transcriber/workers/transcription_worker.py` (MODIFY)

**Goal.** Add three things to the transcription pipeline:
1. Word-level timestamps in the result.
2. Elapsed-time progress emission so the UI can show a live timer.
3. An optional diarisation hook that, when enabled in settings, calls
   the Wave 1-G `diarisation_service` after whisper finishes.

**What to change in `whisper_service.py`:**

- Add `word_timestamps: bool = True` parameter to `transcribe()`, pass
  it through to `model.transcribe(..., word_timestamps=True)`. When
  True, whisper populates `segment["words"]` with per-word timing.
- Default to `True` because Wave 2-B needs it for the smooth wave; the
  cost is a small inference-time increase, which is acceptable.

**What to change in `transcription_worker.py`:**

- Add a new signal: `progress_elapsed = Signal(int)  # seconds elapsed
  since transcription started`.
- Drive it from a `QTimer` started in `run()`'s try block (set up before
  calling `whisper_service.transcribe`), interval 1000 ms. Stop the
  timer in a `finally` block so it always shuts down.
- After whisper returns and before emitting `finished_`, optionally run
  diarisation:

```python
from tp_transcriber.settings import current_settings    # may not exist yet — see note
try:
    if current_settings().enable_diarisation:
        from tp_transcriber.services.diarisation import diarisation_service
        if diarisation_service.is_available():
            result["segments"] = diarisation_service.diarise(
                self.path, result["segments"]
            )
except Exception as exc:
    log.warning("Diarisation step skipped: %s", exc)
```

If the `enable_diarisation` settings field doesn't exist yet, mock the
check (defensive `getattr(s, "enable_diarisation", False)`).

- The `finished_` payload now must include `words` data inside each
  segment, AND speaker labels (when present). Update the worker's
  docstring's "payload shape" section accordingly.

**No new signals beyond `progress_elapsed`.** Existing `segment`,
`progress`, `finished_`, `failed`, `started_` keep their signatures.

**Interface contract for Wave 3:** Wave 3 will connect
`worker.progress_elapsed.connect(self._update_elapsed_label)` to drive
a "TRANSCRIBING · 00:34" status bar label.

**Persistence:** Wave 3 owns the segments JSON write path in
`main_window.py`. You do NOT change that. But you must ensure the
segments coming out of `finished_` carry the words-and-speaker shape
intact so Wave 3 can persist them without further processing.

**Done when:** the existing smoke tests still pass, AND a brief manual
test (you may add a one-off check in a `__main__` block) confirms
`result["segments"][0]` now has both `"words"` (list) and — when
diarisation is enabled and `is_available` — `"speaker"` (str) keys.

---

## Prompt W2-B — Transcript view rewrite

**Owns:**
- `tp_transcriber/ui/widgets/transcript_view.py` (MODIFY — substantial rewrite)

**Goal.** This is the biggest agent in Wave 2. Five capabilities land
together because they all share the per-segment / per-word data model
and the overlay paint surface:

1. **Word-level smooth wave with momentum** — replace the segment-time
   interpolation with word-time interpolation. The wave's target
   position is the centre of the current word; an animation timer
   eases the actual painted position toward the target every 16 ms
   (60 Hz) with a damping factor ≈ 0.18 so the motion has perceptible
   inertia. Fade-in still applies at segment start.

2. **Inline edits in neon orange** — preserve the original transcript
   exactly. The user can (a) strike out a word/span, and (b) insert a
   neon-orange addition between/over text. Both edit types are stored
   externally in `<TRANSCRIPTS_DIR>/{id}.edits.json` so the original
   .txt is never modified. The transcript view renders strikeouts with
   `setFontStrikeOut(True)` in TEXT_DIM colour, and additions in
   neon-orange (`#FF8800` — define this in palette.py as `EDIT_ORANGE`
   and tell Wave 3 about the addition).

3. **Search highlight** — given a query string, find all occurrences in
   the document and paint them with a yellow-ish ACCENT background.
   Cycle through matches with prev/next; emit `match_count_changed`
   so the LocalSearchBar can show "3 of 12".

4. **Click-to-seek hover mode** — when "seek mode" is toggled ON, the
   cursor becomes a special icon (a small crosshair / target glyph),
   hovering a segment highlights its entire range with a thin ACCENT
   underline, clicking emits `seek_requested(int ms)` with the
   segment's start time. Audio MUST NOT auto-play.

5. **Speaker labels** — when segments carry a `"speaker"` field,
   prefix each segment's text with the speaker label (e.g.
   "SPEAKER_00:") in a distinctive mono colour (TEXT_DIM, bold). The
   labels are part of the rendered document but NOT part of the
   "search" or "edit" surfaces — they are decorative.

**New / expanded public API:**

```python
# content
def set_segments(self, segments: list[dict]) -> None      # now reads "words" and "speaker"
def append_segment(self, text: str) -> None
def set_full_text(self, text: str) -> None

# playback highlight
def set_playhead_ms(self, ms: int) -> None
def clear_highlight(self) -> None

# search
def begin_search(self, query: str) -> None
def search_next(self) -> None
def search_prev(self) -> None
def end_search(self) -> None
match_count_changed = Signal(int, int)   # (current_1based, total)

# click-to-seek mode
def set_seek_mode(self, on: bool) -> None
seek_requested = Signal(int)   # ms within the source

# inline edits
def set_edits(self, edits: list[dict]) -> None
edits_changed = Signal(list)   # full edits list — Wave 3 persists
# Edit dict shape:
#   {"type": "strikeout", "char_start": int, "char_end": int}
#   {"type": "addition",  "anchor_char": int, "text": str}
```

**Word-smooth wave implementation:**
- Internally track `self._words: list[(time_start, time_end, char_start, char_end)]`
  built from the segments' words arrays at `set_segments` time.
- `set_playhead_ms` finds the *word* that contains the playhead time
  (fallback to segment-level if no words available).
- `_target_x`, `_target_y` are the centre of that word's cursor rect.
- A 16 ms QTimer lerps `_paint_x, _paint_y` toward
  `(_target_x, _target_y)` by 18 % each tick: `paint += (target - paint) * 0.18`.
- The overlay paints the wave at `(_paint_x, _paint_y)`, not the target.
  This gives the "almost momentum" feel the user asked for.
- The horizontal rectangle wave shape from the current implementation
  stays — keep the QLinearGradient and the fade-in behaviour. Only the
  position-update mechanism changes.

**Edit overlay implementation:**
- Apply strikeouts via a `QTextCharFormat` with `setFontStrikeOut(True)`
  on the char range; apply additions by inserting the orange text in a
  separate document layer. Simplest approach: just insert the addition
  text into the QTextEdit at the anchor character, formatted with
  `setForeground(QColor(palette.EDIT_ORANGE))`. Track which characters
  are "addition" chars in a parallel set so re-render is possible.
- Edits round-trip via `set_edits` / `edits_changed`.

**Search highlight implementation:**
- Use `QTextDocument.find` to walk all matches; record their cursor
  positions; paint each with a `QTextCharFormat.setBackground` of
  `ACCENT_DIM`. The *active* match (current_idx) gets a brighter
  `ACCENT` background. prev/next moves the active match and scrolls.

**Seek-mode cursor:**
- On `set_seek_mode(True)`: `self.viewport().setCursor(Qt.CrossCursor)`,
  install a hover tracker via `setMouseTracking(True)`, paint a thin
  1px ACCENT underline beneath the segment currently under the mouse.
- On click: find the segment whose char range contains the click point,
  emit `seek_requested(segment.time_start * 1000)`.
- On `set_seek_mode(False)`: restore the default IBeam cursor and
  cancel any hover highlight.

**Interface contract for Wave 3:** Wave 3 will:
- Pass settings-derived data into the segments via existing
  `set_segments`.
- Connect `seek_requested → AudioPlayer.seek(...)` WITHOUT triggering
  `play()`.
- Persist `edits_changed` to `{id}.edits.json` and load it on entry
  open.
- Drive `begin_search` / `search_next` / `search_prev` from the local
  search bar in MainPane.

**Done when:** the existing playback highlight still works with the new
word-smooth animation, all five new APIs are exposed, and a `__main__`
harness exercises each (you can hand-craft fake segments with words
arrays for the demo).

**Add to palette.py** (yes you may touch this one line):
```python
EDIT_ORANGE = "#FF8800"   # neon orange for user-added text overlays
```

---

## Prompt W2-C — Sidebar upgrades

**Owns:**
- `tp_transcriber/ui/widgets/sidebar.py` (MODIFY — substantial)

**Goal.** Three integrations and one new capability:

1. **Global search filter** — embed Wave 1-F's `GlobalSearchBar` at the
   very top of the sidebar (above DIRECTORY). When the query changes,
   filter the visible UNKNOWN FILES and NAMED FILES cards so only those
   whose name (entry name or filename) contains the query (case-
   insensitive) remain visible. Empty query = show all. The user
   tweaked: when they click a filtered result, the main pane should
   automatically jump to and highlight it — emit a new
   `search_result_chosen(WavFile | TranscriptionEntry)` signal that
   carries the chosen item, plus the existing `file_selected` /
   `entry_selected` signal so the existing handlers also fire.

2. **Sort + group dropdowns** — embed Wave 1-E's `SidebarControls`
   between the NAMED FILES section header and its scroll area. On
   `sort_changed` or `group_changed`, rebuild the entries list with
   the new ordering / grouping. Implement these sort keys:
   - `date` (default): `created_at` descending (newest first)
   - `name`: `name` ascending (case-insensitive)
   - `duration`: `duration_sec` descending
   - `language`: `language` ascending (entries with no language last)

   Group keys:
   - `none` (default): one flat list
   - `month`: insert thin section headers between groups like "2026-05",
     formatted from `created_at`
   - `language`: section headers like "EN", "FR", or "—" for unknown

3. **Library stats badge** — embed Wave 1-D's `LibraryStats` widget
   beneath the BROWSE button in the DIRECTORY section. Call
   `refresh(self._store)` whenever `set_entries` is called. (You will
   need a reference to the store; the cleanest way is to accept
   `store` as a `set_entries(entries, store=None)` keyword and cache
   the last-passed store, OR have Wave 3 hand the store to the sidebar
   in `set_store(store)` at construction time. Pick one and document
   it in HANDOFF.)

4. **Multi-select for batch transcription** — UNKNOWN FILES cards get a
   checkbox in their top-right corner. When at least one card is
   checked, a thin selection action strip appears at the bottom of the
   UNKNOWN FILES section: `[ SELECT ALL ]  [ CLEAR ]  [ TRANSCRIBE
   SELECTED (n) ]`. Selecting all = check every visible card.
   "Transcribe selected" emits a new
   `batch_transcribe_requested(list[WavFile])` signal — Wave 3
   handles the actual queue.

**New / expanded public API (additive — don't break existing signals):**

```python
# new signals
search_result_chosen = Signal(object)            # WavFile | TranscriptionEntry
batch_transcribe_requested = Signal(list)        # list[WavFile]

# new method
def set_store(self, store: "EntryStore") -> None: ...   # call once at app launch
```

**Aesthetic notes:**
- The checkbox on each FileCard should be small, square, no rounded
  corners, 1px border, ACCENT fill when checked. You'll need to extend
  `file_card.py` — BUT you do NOT own it. Add a HANDOFF note asking
  Wave 3 (or a follow-up) to extend FileCard with a `set_selectable(on)`
  / `set_checked(bool)` / `toggled = Signal(bool)` interface, and mock
  the behaviour for now (use a separate QCheckBox overlaid in the card
  layout if you must). Document the assumed contract clearly.

**Interface contract for Wave 3:** Wave 3 will:
- Call `sidebar.set_store(store)` once during app init.
- Connect `search_result_chosen → handle_search_jump` which opens the
  entry and (for entries) tells the transcript view to highlight the
  matching text.
- Connect `batch_transcribe_requested → batch_transcribe_queue_start`.

**Done when:** the sidebar still works for the existing single-file and
single-entry flows, plus search filtering visibly hides non-matching
cards, sort/group rebuilds the list correctly, and the batch strip
appears when ≥1 box is checked.

---

## Prompt W2-D — Main pane upgrades

**Owns:**
- `tp_transcriber/ui/widgets/main_pane.py` (MODIFY)

**Goal.** Two integrations and one new UI element:

1. **Local search bar** above the transcript view. Use Wave 1-F's
   `LocalSearchBar`. Initially hidden. Opens via Ctrl+F (Wave 3 will
   call `main_pane.open_local_search()`). Hooks:
   - `LocalSearchBar.query_changed → transcript_view.begin_search(q)`
   - `LocalSearchBar.next_clicked → transcript_view.search_next()`
   - `LocalSearchBar.prev_clicked → transcript_view.search_prev()`
   - `LocalSearchBar.closed → transcript_view.end_search()` and hide bar
   - `transcript_view.match_count_changed → local_bar.set_match_info`

2. **Click-to-seek button** as a small icon-button at the right edge of
   the transcript area's header / above the transcript. When clicked,
   toggles seek mode on the transcript view (`set_seek_mode(True/False)`).
   Connect `transcript_view.seek_requested → playback_source_missing?
   no — a new MainPane signal:`

   ```python
   seek_to_ms = Signal(int)   # forwarded; Wave 3 connects to AudioPlayer.seek
   ```

   The audio player must NOT auto-play after the seek (the user tweak
   was explicit about this). Wave 3 will just call `seek` without
   `play`.

3. **Batch action notification space** — a thin slot above the action
   bar where Wave 3 can drop transient messages like "Batch in progress:
   3 of 8 complete." Expose:

   ```python
   def set_batch_status(self, text: str | None) -> None: ...
   ```

   Empty / None hides the slot.

**Public API additions:**

```python
def open_local_search(self) -> None: ...
def close_local_search(self) -> None: ...
seek_to_ms = Signal(int)
def set_batch_status(self, text: str | None) -> None: ...
```

**Interface contract for Wave 3:** Wave 3 will:
- Bind Ctrl+F to `main_pane.open_local_search()`.
- Connect `main_pane.seek_to_ms` to `audio_player.seek` (and ONLY seek;
  do not play).
- Call `set_batch_status` during batch transcription.

**Done when:** the existing show_empty / show_file / show_entry flows
still work, plus the search bar opens/closes cleanly, the seek-mode
toggle visibly changes the transcript cursor, and the batch slot
appears/disappears on demand.

---

# WAVE 3 — Integration (single sequential agent)

This is the only agent that touches `main_window.py`. It wires every
Wave 1 and Wave 2 output into the application controller.

---

## Prompt W3-A — Main window integration

**Owns:**
- `tp_transcriber/ui/main_window.py` (MODIFY — substantial integration)
- `tp_transcriber/app.py` (MODIFY — apply settings on launch)
- `assets/ding.wav` (NEW — see notes)

**Goal.** Wire every Wave 1 / Wave 2 output into the app shell.

**Read these HANDOFF.md files FIRST** (Wave 1 + Wave 2 agents will have
written them):
- `tp_transcriber/HANDOFF.md` (settings)
- `tp_transcriber/services/HANDOFF.md` (export, file_watcher, diarisation,
  whisper)
- `tp_transcriber/ui/widgets/HANDOFF.md` (all widget changes)

**Wiring checklist:**

### Settings integration
- On app launch (in `app.py`), call `settings.current_settings()` and
  use its values to seed `WhisperService` model size and language
  defaults.
- Add a top menu bar with a "Settings…" item that opens
  `SettingsDialog`. On save, re-apply: rebind keyboard shortcuts,
  re-style accent colour (defer to next launch with a toast — runtime
  re-styling is fragile), update the WhisperService default size.

### Export menu
- Add an Export submenu under File: TXT / SRT / VTT / MD (and DOCX if
  Wave 1-B delivered it). Disabled when no entry is selected. Opens a
  Save dialog, calls the appropriate `services.export.export_*`.

### File watcher
- Instantiate one `WavFolderWatcher`. Call `set_directory` from
  `_open_directory`. Connect `changed → self._open_directory(self._current_dir)`.

### Batch transcription
- Connect `sidebar.batch_transcribe_requested → _start_batch(files)`.
- Implement a queue: a `list[Path]` of pending wavs, kick off the first,
  on `worker.finished_` start the next, on completion of the LAST one
  play the ding sound (see below). Show progress via
  `main_pane.set_batch_status("3 of 8 complete: filename.wav")`.
- Persist segments JSON exactly as the existing single-file flow does
  (you already own that code path).

### Search jump
- Connect `sidebar.search_result_chosen → _on_search_jump(item)` which:
  - For a WavFile: behaves like a file click.
  - For a TranscriptionEntry: opens the entry, then once the transcript
    is loaded, calls `main_pane.transcript_view.begin_search(query)`
    using the current global search query. This satisfies the user's
    tweak: "when you click the file it should automatically highlight
    and jump to it."

### Click-to-seek wiring
- Connect `main_pane.seek_to_ms → audio_player.seek` directly. Do NOT
  call `play()` afterwards. The user was explicit about this.

### Inline-edit persistence
- New helper functions next to `_read_segments`:
  - `_segments_path_for(id) -> Path` (already exists)
  - `_edits_path_for(id) -> Path  =  TRANSCRIPTS_DIR / f"{id}.edits.json"`
  - `_read_edits(entry) -> list[dict]`
  - `_write_edits(entry_id, edits) -> None`
- On `show_entry`, pass `edits=_read_edits(entry)` and call
  `main_pane.transcript_view.set_edits(edits)` after `set_segments`.
- Connect `transcript_view.edits_changed → _write_edits(current_entry.id, edits)`.

### Word-level segments JSON
- The new segments shape (with `"words"` and optionally `"speaker"`) is
  a strict superset of the old one. `_write_segments_json` should
  preserve those keys when persisting. Reading is already tolerant.

### Better progress UX
- Connect `worker.progress_elapsed → _on_progress_elapsed(sec)`.
- Update status bar text: `f"◌ TRANSCRIBING · elapsed {fmt_mmss(sec)}"`.
- When `worker.progress(done, total)` fires AND `total > 0`, also show a
  percentage: `f"◌ TRANSCRIBING · {pct}% · elapsed {fmt_mmss(sec)}"`.

### Keyboard shortcuts
- Read `settings.keybinds` and create `QShortcut` for each action,
  re-applying whenever settings are saved.
- Action handlers:
  - `transcribe_selected` → `_on_transcribe()`
  - `play_pause` → `main_pane.player._on_toggle_clicked()` (or expose
    a `toggle_play` on AudioPlayerWidget if cleaner)
  - `seek_back_5s` / `seek_forward_5s` → adjust `audio_player.seek`
    relative to current position
  - `rename_entry` → `_on_rename_button_clicked`
  - `delete_entry` → `_on_delete`
  - `focus_search` → focus the sidebar's GlobalSearchBar
  - `open_settings` → open SettingsDialog

### Library stats
- Wave 2-C will call `sidebar.set_store(self._store)` — make sure you
  do that in `__init__`. Also call `sidebar.set_entries(...)` after
  every refresh so stats stay current.

### Sort + group
- Wave 2-C handles this internally; no glue needed beyond ensuring
  `set_entries` is invoked after data changes.

### Ding sound
- Place a short (≤0.5s) `ding.wav` in `assets/`. If you can't find one
  online during this task, use Qt's built-in `QApplication.beep()` as a
  fallback. Wave 3 only plays the ding on:
  - Single-file transcription completion (only if window is NOT focused
    — don't beep at the user when they're staring at it)
  - End of a batch transcription (always, focused or not)

### Diarisation toggle
- Add an `enable_diarisation: bool = False` field to `Settings` (you'll
  need to extend the dataclass — Wave 1-A already left an opening for
  this kind of addition).
- Add a "Speaker labels (experimental)" checkbox to the Settings
  General tab. When enabled, the worker (Wave 2-A) reads
  `current_settings().enable_diarisation` and calls the diarisation
  service. If `diarisation_service.is_available()` is False, show a
  one-time info toast directing the user to install pyannote and set
  HF_TOKEN.

**Done when:**
- Every feature in the prompt collection has at least one user-visible
  manifestation: settings dialog opens; export menu writes a file;
  ding plays on completion; Ctrl+F opens the search bar; click-to-seek
  cursor changes when the toggle is clicked; new wavs dropped into the
  watched folder appear in the sidebar within ~250 ms; batch button
  appears with selections; word-smooth wave moves between words; etc.
- The existing single-file transcribe flow still works end to end.
- All pre-existing tests still pass.

---

# Practical run order

Open separate Claude sessions for the 7 Wave 1 prompts and run them in
parallel. They are guaranteed not to conflict because each produces
new files only. When all 7 say "done", read each agent's HANDOFF note
to confirm contracts.

Then open 4 sessions for Wave 2. They are also parallel-safe because
each owns one file completely. Wait for all 4 to finish.

Finally run Wave 3 sequentially. It depends on every other agent's
output and is the only one that touches `main_window.py`.

If any Wave 2 agent reports a contract mismatch with what a Wave 1
agent actually produced, reconcile by adjusting the Wave 1 module
before launching Wave 3 — fixing at the source is always cleaner than
papering over in main_window.py.

Total wall-clock estimate: roughly the time of (slowest Wave 1 agent)
+ (slowest Wave 2 agent) + (Wave 3 integration). Vs. doing all 12
sequentially, this saves something like 60-70 %.

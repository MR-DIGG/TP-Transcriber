# TP Transcriber — Parallel Agent Prompts

Hand each of these to a separate agent, in parallel. They have non-overlapping
file ownership and well-defined interfaces, so they won't collide. After all
five finish, run the **Integration prompt** at the bottom (serially) to rewrite
`main_window.py` and wire everything together.

**Shared context every agent needs.** Each prompt below opens with the shared
context block — keep it. It tells the agent the project vision, the aesthetic
contract, and the rules of engagement. Then the agent-specific block tells it
exactly what to build and what NOT to touch.

Project root: `C:\Users\iguth\Documents\Claude\Projects\TP Transcriber`

The authoritative design doc is `PLAN.md`. Tell each agent to read it before starting.

---

## Shared context (paste at the top of every agent prompt)

```
You are working on TP Transcriber, a local Python app that transcribes .wav
files using OpenAI Whisper. Stack: Python 3.11+, PySide6, openai-whisper,
SQLite. Project root: C:\Users\iguth\Documents\Claude\Projects\TP Transcriber.

READ FIRST: PLAN.md in the project root. That is the source of truth for
architecture, data model, aesthetic, and workflows. Do not deviate from it.

AESTHETIC CONTRACT (non-negotiable):
- Dark mode. Background #0A0A0F. Surface #12121A. Border #2A2A3A.
- Accent cyan #00F0FF. Error magenta #FF006E. Warn amber #FFB800.
- Sharp 90-degree corners EVERYWHERE. border-radius: 0 always.
- 1px borders only. No 2px, no shadows, no gradients.
- Inter for sans-serif, JetBrains Mono for filenames/timestamps/transcripts.
- Uppercase headers with 1.5-3px letter spacing, weight 200-300.
- Color tokens live in tp_transcriber/ui/theme/palette.py — IMPORT them, do
  not hard-code hex codes in Python. The QSS file is allowed to repeat them.
- Motion: 150ms ease-out max. No bouncy easings.

RULES OF ENGAGEMENT:
- Only edit files in your OWNED list. Read-only access to everything else.
- If you need an interface that another agent owns, assume the contract
  documented below and mock it for your tests.
- Write small unit tests for non-UI logic. UI widgets ship with a
  __main__ block that opens a single window showing the widget against a
  dark backdrop so you can eyeball it.
- Use type hints. Use dataclasses. Keep imports inside functions only when
  needed to avoid heavy startup cost (e.g. importing whisper).
- Do NOT modify main_window.py — integration is a separate, serial pass.
- Do NOT add new top-level dependencies without flagging them.

PUBLISHED INTERFACES (treat as fixed contracts):

  models.entry.TranscriptionEntry — see file. id, name, source_filename,
    source_dir, transcript_path, file_hash, duration_sec, language,
    model_size, word_count, status ("linked"|"missing"|"modified"),
    created_at, updated_at.

  services.audio_scanner.WavFile — path: Path, duration_sec: float,
    size_bytes: int. .filename property returns path.name.

  services.audio_scanner.scan(directory: Path) -> list[WavFile]

When you finish, write a brief HANDOFF.md inside your owned folder (or
append to one if it exists) listing: files touched, public symbols added,
any assumptions you made about other agents' interfaces, anything the
integration pass should know.
```

---

## Agent A — Data layer & reconciliation

**Owns:**
- `tp_transcriber/models/db.py`
- `tp_transcriber/models/entry.py`
- `tp_transcriber/services/reconciler.py` (new)
- `tp_transcriber/services/hashing.py` (new)
- `tests/test_db.py` (new)
- `tests/test_reconciler.py` (new)

**Prompt body (paste after shared context):**

```
You own the persistence and reconciliation layer.

GOALS:
1. Harden the existing db.py:
   - Add init_db() call to be idempotent and safe to run on every startup.
   - Add find_by_source(filename, directory) -> Optional[TranscriptionEntry]
   - Add find_by_hash(file_hash) -> Optional[TranscriptionEntry]
   - Add update_entry(entry) for general updates (not just status/rename).
   - Add a small EntryStore class that wraps the module functions and
     exposes them as methods, so the UI can hold a single object.

2. Build services/hashing.py:
   - sha256_of_file(path: Path, chunk_size=1MB) -> str
   - Fast, streaming, doesn't load full file into memory.
   - Optional: include a quick_hash(path) that hashes only the first +
     last 64KB plus file size, for use when full hashing is too slow.

3. Build services/reconciler.py:
   - reconcile(entries: list[TranscriptionEntry], directory: Path,
               *, hash_check: bool = False) -> list[TranscriptionEntry]
   - For each entry:
       a) If <directory>/<source_filename> does not exist  -> status="missing"
       b) Else, if hash_check is True and stored file_hash exists and
          differs from current file's hash                  -> status="modified"
       c) Otherwise                                          -> status="linked"
   - Pure function — does NOT write to DB. Caller decides what to persist.
   - Companion: persist_reconciliation(store, reconciled) updates the DB.

4. Tests:
   - test_db.py: insert, list, rename, delete, find_by_source, find_by_hash.
     Use a tempfile for DB_PATH (monkeypatch config.DB_PATH).
   - test_reconciler.py: linked / missing / modified cases with a tempdir
     of dummy .wav files (use small valid WAV headers or empty files —
     hashing.py must tolerate empty files).

DELIVERABLES:
- All files above with full implementations and docstrings.
- HANDOFF.md in tp_transcriber/models/ describing the EntryStore API and
  noting any reconciler behavior the UI agents should care about.

DO NOT TOUCH:
- Anything in tp_transcriber/ui/
- whisper_service.py, transcription_worker.py, audio_scanner.py
- main_window.py, app.py, config.py
```

---

## Agent B — Whisper pipeline

**Owns:**
- `tp_transcriber/services/whisper_service.py`
- `tp_transcriber/workers/transcription_worker.py`
- `tp_transcriber/cli.py` (new)
- `tests/test_whisper_smoke.py` (new, optional — skip if whisper not installed)

**Prompt body (paste after shared context):**

```
You own the transcription pipeline. The user runs openai-whisper locally;
this code must call it correctly, report progress, and stay off the UI thread.

GOALS:
1. Polish services/whisper_service.py:
   - Lazy-load on first use. Cache by model size. Swap models in place when
     a different size is requested.
   - Add model_is_downloaded(size) -> bool by checking the standard whisper
     cache directory (~/.cache/whisper on POSIX, %USERPROFILE%\.cache\whisper
     on Windows). Use whisper._MODELS or whisper._download internals if
     necessary, but degrade gracefully if the API changes.
   - Add download_model(size, progress_callback=lambda done, total: ...).
     Wrap whisper.load_model so we can show a download progress bar in the UI.
   - Keep the import of whisper LOCAL to methods so the rest of the app can
     boot in an environment where whisper isn't installed yet.

2. Improve workers/transcription_worker.py:
   - Signals: started(), segment(dict), progress(int, int)  # done_sec, total_sec
              finished_(dict), failed(str).
   - Take options: path, model_size, language (optional).
   - Emit progress() per segment using segment["end"] vs known total duration.
     Total duration: probe via services.audio_scanner._wav_duration (it's
     OK to import the private helper since it's stable; coordinate with
     agent owning audio_scanner if you'd rather promote it to public).
   - On finish, do NOT write to disk — emit finished_() with the raw result
     plus computed word_count and a suggested filename, and let the
     integration layer persist.

3. Build tp_transcriber/cli.py:
   - `python -m tp_transcriber.cli transcribe <wav_path> [--model base]
     [--language en]`
   - Prints segments to stdout as they come in (use the service directly,
     no QThread needed in CLI).
   - This is your smoke-test harness — verifies whisper works end to end
     without any GUI dependency.

4. Optional tests:
   - test_whisper_smoke.py — skip with pytest.importorskip("whisper").
     Generate a 1-second silent WAV in memory, write to tempfile, run
     whisper "tiny" model, assert result has "text" and "segments" keys.

DELIVERABLES:
- All files above with full implementations.
- HANDOFF.md in tp_transcriber/services/ noting:
  - Exact signal signatures the integration pass should connect.
  - Whether you used whisper internals (so we know what to monitor for breakage).

DO NOT TOUCH:
- Anything in tp_transcriber/ui/
- db.py, entry.py, reconciler.py, hashing.py
- main_window.py, app.py
```

---

## Agent C — Sidebar widgets

**Owns:**
- `tp_transcriber/ui/widgets/__init__.py` (create if needed)
- `tp_transcriber/ui/widgets/sidebar.py` (new)
- `tp_transcriber/ui/widgets/file_card.py` (new)
- `tp_transcriber/ui/widgets/entry_card.py` (new)
- `tp_transcriber/ui/widgets/section_header.py` (new)

**Prompt body (paste after shared context):**

```
You own the left sidebar — three sections (DIRECTORY, FILES, ENTRIES)
stacked in a 280px-wide panel.

DESIGN REFERENCE: See "UI Layout" in PLAN.md. The mock shows exactly
what these widgets should look like.

GOALS:
1. SectionHeader widget (tracked uppercase label + count + thin divider).

2. FileCard widget — represents one WavFile:
   - Filename in JetBrains Mono.
   - Duration mm:ss and size in MB on a second line in TEXT_MUTE.
   - Right-side glyph: ▣ if entry exists for this file, □ if not.
   - 1px ACCENT left bar when selected.
   - Signal: clicked() — emitted on mousePressEvent.
   - Property "selected" toggles the QSS [selected="true"] state.
   - Constructor: FileCard(wav: WavFile, has_entry: bool)

3. EntryCard widget — represents one TranscriptionEntry:
   - Entry name (entry.name) on top in Inter regular.
   - Source filename on second line in mono TEXT_MUTE.
   - State glyph: ▣ linked (TEXT_DIM), ◇ missing (ERROR magenta),
     △ modified (WARN amber).
   - Signal: clicked() and renamed(str).
   - Constructor: EntryCard(entry: TranscriptionEntry)

4. Sidebar widget — the whole left panel:
   - Fixed width 280, full height.
   - Top: DIRECTORY section with path label and BROWSE button.
   - Middle: scrollable FILES section (use QScrollArea with no horizontal bar).
   - Bottom: scrollable ENTRIES section.
   - Signals:
       directory_browse_requested()
       file_selected(WavFile)
       entry_selected(TranscriptionEntry)
       entry_renamed(int /* entry id */, str /* new name */)
   - Methods:
       set_directory(path: Path | None)
       set_files(files: list[WavFile], entries_by_filename: dict[str, int])
         # second arg lets you draw the ▣ glyph correctly
       set_entries(entries: list[TranscriptionEntry])
       set_selected_file(filename: str | None)
       set_selected_entry(entry_id: int | None)

5. __main__ harness in sidebar.py:
   - if __name__ == "__main__": opens a window with the sidebar and
     synthetic WavFile + TranscriptionEntry data so you can eyeball it.

STYLING:
- Import palette tokens, but the actual styling should live in
  the global QSS (style.qss). If you need new QSS rules, ADD them to
  style.qss — don't override locally with setStyleSheet on widgets.
- Card hover state: border becomes BORDER_HOT. Card selected: 1px ACCENT
  left bar + BG_ELEVATED background. These rules already exist in
  style.qss as QFrame.Card and .Card[selected="true"] — reuse them.

DELIVERABLES:
- All five files above with full implementations.
- HANDOFF.md in tp_transcriber/ui/widgets/ documenting every signal,
  method, and constructor argument.

DO NOT TOUCH:
- main_window.py
- Anything outside ui/widgets/ except read access to palette.py,
  audio_scanner.py, and entry.py.
- The main pane widgets (those are agent D's territory).
```

---

## Agent D — Main pane widgets

**Owns:**
- `tp_transcriber/ui/widgets/main_pane.py` (new)
- `tp_transcriber/ui/widgets/header_bar.py` (new)
- `tp_transcriber/ui/widgets/action_bar.py` (new)
- `tp_transcriber/ui/widgets/transcript_view.py` (new)
- `tp_transcriber/ui/widgets/waveform_widget.py` (new)
- `tp_transcriber/services/waveform.py` (new)

**Prompt body (paste after shared context):**

```
You own the right-hand main pane — the area that displays a selected file
or entry: header, waveform, action bar, transcript text.

DESIGN REFERENCE: See "UI Layout" and "Waveform Rendering" in PLAN.md.

GOALS:
1. services/waveform.py — pure audio processing:
   - compute_peaks(wav_path: Path, buckets: int = 500) -> list[float]
   - Reads the WAV with stdlib `wave`, downsamples to N peak values
     (each in [0.0, 1.0]).
   - Handles mono and stereo (average channels for stereo).
   - Tolerates non-16-bit WAVs (use struct unpacking based on sampwidth).

2. WaveformWidget — QWidget subclass:
   - Fixed height 80.
   - paintEvent: thin vertical lines (1px wide, gap 1px) at ACCENT color,
     antialiasing OFF for crisp edges.
   - Methods: set_peaks(list[float]), set_progress(0.0..1.0), clear().
   - Progress indicator: a 1px vertical cyan line drawn over the bars
     at the current position. The bars left of the line are at full opacity,
     right of the line at ~40% opacity.

3. HeaderBar — top of the main pane:
   - Large name label (entry.name or file.path.stem) in Inter weight 300.
   - Click to enter inline edit mode (QStackedWidget swap to QLineEdit).
   - Meta pills row below: duration, language, model, source filename.
     Each pill is a sharp 1px-border rectangle with padded mono text.
   - Signals: rename_requested(str), name: set_name(str), set_meta(dict).

4. ActionBar:
   - Buttons: TRANSCRIBE / RE-TRANSCRIBE / PLAY / RENAME / DELETE.
   - Buttons are 32px tall, all-caps tracked, 1px border.
   - Mode switches: in "file mode" show TRANSCRIBE+PLAY+RENAME (no entry yet),
     in "entry mode" show RE-TRANSCRIBE+PLAY+RENAME+DELETE,
     in "missing-source mode" hide TRANSCRIBE/RE-TRANSCRIBE/PLAY but keep
     RENAME and DELETE, and show a 1px ERROR-magenta banner above the row
     saying "◇ MISSING SOURCE".
   - Signals: transcribe_clicked(), play_clicked(), rename_clicked(),
              delete_clicked().
   - Method: set_mode("file"|"entry"|"missing"|"empty")

5. TranscriptView — wraps QTextEdit:
   - Monospace, read-only by default, line spacing comfortable.
   - Method: append_segment(text) — appends, scrolls to bottom.
   - Method: set_full_text(text) — replaces content.
   - Method: set_editable(bool) — toggles read-only.
   - Signal: edited_text(str) — fires when user saves edits (Ctrl/Cmd+S).

6. MainPane — composes the four above:
   - Vertical layout: HeaderBar, WaveformWidget, ActionBar, TranscriptView.
   - Forwards signals from children up.
   - Methods: show_empty() (the "no entry selected" placeholder),
              show_file(wav: WavFile),
              show_entry(entry: TranscriptionEntry, transcript_text: str).

7. __main__ harness in main_pane.py:
   - Opens a window with the main pane populated with synthetic data so
     you can eyeball each mode.

STYLING:
- Same rule as agent C: add QSS rules to style.qss, don't inline-style
  widgets except for the waveform painting (which is QPainter, not QSS).

DELIVERABLES:
- All six files with full implementations.
- HANDOFF.md in tp_transcriber/ui/widgets/ (append, don't overwrite —
  coordinate with agent C's HANDOFF if it already exists).

DO NOT TOUCH:
- main_window.py
- The sidebar widgets (agent C territory).
- Anything outside ui/widgets/ and services/waveform.py.
```

---

## Agent E — Frameless title bar & window chrome

**Owns:**
- `tp_transcriber/ui/widgets/titlebar.py` (new)
- `tp_transcriber/ui/widgets/window_chrome.py` (new)

**Prompt body (paste after shared context):**

```
You own the custom window chrome — frameless main window + draggable
custom title bar. This is what makes the app feel like equipment instead
of a generic Qt window.

DESIGN REFERENCE: See "Window chrome" and "Aesthetic System" in PLAN.md.

GOALS:
1. TitleBar widget:
   - 36px tall, full width.
   - Left: thin uppercase label "─ TP TRANSCRIBER" in Inter weight 300,
     letter-spacing 3px, padded 14px from left.
   - Right: three 36x36 square buttons (min/max/close) with no border,
     no background. Hover: text color becomes ACCENT (close button:
     ERROR magenta).
   - Mouse press + drag anywhere in the title bar's empty area should
     move the parent window (track press position, deliver
     window.move(globalPos - offset) on mouseMove).
   - Double-click in empty area toggles maximize/restore.
   - Signals: minimize_clicked(), maximize_toggle_clicked(), close_clicked().

2. FramelessWindow helper — make this composable:
   - apply_frameless(window: QMainWindow) function that:
       a) Sets Qt.FramelessWindowHint and Qt.WindowSystemMenuHint.
       b) Enables resizing via custom edge-detection: install an
          eventFilter that on mouseMove near a window edge changes the
          cursor and on mousePress + drag resizes the window.
       c) Returns a small object with methods minimize(), toggle_max(),
          close_().
   - Linux fallback: if QGuiApplication.platformName() returns "wayland"
     or detected tiling WM is hostile, leave the native frame in place
     and return a no-op chrome object. Log a warning.

3. __main__ harness in titlebar.py:
   - Opens an empty frameless QMainWindow with just the title bar and a
     dark central widget, so you can verify drag/resize/close work on
     your OS.

CROSS-PLATFORM NOTES:
- Windows: frameless works well but may lose the native shadow. That's
  acceptable for our aesthetic.
- macOS: traffic-light buttons are usually expected on the left. Our
  custom buttons go on the right. That's a deliberate design choice;
  don't add the native traffic lights back.
- Linux: see Wayland note above.

DELIVERABLES:
- titlebar.py and window_chrome.py with full implementations.
- HANDOFF.md in tp_transcriber/ui/widgets/ noting any platform-specific
  caveats observed during your __main__ smoke test.

DO NOT TOUCH:
- main_window.py
- Any other widgets.
- app.py, config.py.
```

---

## Integration prompt — run AFTER agents A-E finish

This is a single serial pass. Give it to one agent (or run it yourself) once
the five parallel agents have all written their HANDOFF.md files.

```
You are doing the integration pass for TP Transcriber. Five parallel agents
just finished building:
  A: data layer + reconciler (tp_transcriber/models, tp_transcriber/services/{reconciler,hashing}.py)
  B: whisper pipeline (whisper_service.py, transcription_worker.py, cli.py)
  C: sidebar widgets (Sidebar, FileCard, EntryCard, SectionHeader)
  D: main pane widgets (MainPane, HeaderBar, ActionBar, TranscriptView, WaveformWidget, services/waveform.py)
  E: frameless window chrome (TitleBar, FramelessWindow helper)

START by reading every HANDOFF.md file under tp_transcriber/. Those are
the source of truth for the interfaces you're wiring.

THEN rewrite tp_transcriber/ui/main_window.py to:
1. Apply frameless chrome (via apply_frameless from agent E).
2. Compose TitleBar + (Sidebar | MainPane) + StatusBar in the existing
   QVBoxLayout-of-QHBoxLayout structure.
3. Hold a single EntryStore instance (agent A) and a single
   WhisperService reference (singleton from agent B).
4. Connect all signals:
     sidebar.directory_browse_requested -> open QFileDialog ->
       audio_scanner.scan -> reconciler.reconcile against current entries ->
       persist status changes -> sidebar.set_files / set_entries
     sidebar.file_selected      -> main_pane.show_file(wav)
     sidebar.entry_selected     -> main_pane.show_entry(entry, transcript_text)
     sidebar.entry_renamed      -> store.rename(id, name) -> refresh
     main_pane.transcribe_clicked -> spawn TranscriptionWorker ->
       wire its segment signal to main_pane's transcript_view.append_segment ->
       on finished_, write .txt under config.TRANSCRIPTS_DIR / f"{id}.txt",
       insert entry via store, refresh sidebar.
5. Persist + restore last-used directory across launches (QSettings).
6. Update status bar on state changes (READY / TRANSCRIBING / ERROR).

TESTS:
- Manual smoke: open the app, browse to a folder of .wavs, click one,
  hit TRANSCRIBE, watch text stream in, close the app, reopen, verify
  the entry is still there and selectable.
- Move the source .wav out of the folder, reopen the directory, verify
  the entry now shows ◇ MISSING SOURCE.

DO NOT regress any of the contracts in the HANDOFF.md files. If something
is genuinely impossible to integrate, fix it at the source rather than
papering over it in main_window.py.
```

---

## How to actually run this

1. **Verify the install works first.** Run `python -c "import whisper; whisper.load_model('tiny')"` once before launching agents — if Whisper isn't importable, agents B and the integration pass will burn cycles on the wrong problem.

2. **Open 5 agent sessions side-by-side**, each pointed at the same project root. Paste shared-context + one agent-specific block into each.

3. **When they all report done**, read each `HANDOFF.md`. If two agents made conflicting assumptions about an interface (rare given the contracts above, but possible), reconcile manually before the integration pass.

4. **Run the integration prompt** in a fresh agent session.

5. **You verify end to end** — launch the app, transcribe a real `.wav`, kill the app, reopen, confirm persistence and missing-file behavior.

The five parallel slices should take roughly the same wall-clock time as the slowest single one (Agent D, the main pane, is the biggest). Net: ~5× speedup over doing them serially.

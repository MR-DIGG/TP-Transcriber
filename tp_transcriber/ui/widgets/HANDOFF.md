# Sidebar Widgets — Handoff Notes

Agent: Sidebar / left-panel  
Files owned: `tp_transcriber/ui/widgets/`

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/__init__.py` | Created |
| `tp_transcriber/ui/widgets/section_header.py` | Created |
| `tp_transcriber/ui/widgets/file_card.py` | Created |
| `tp_transcriber/ui/widgets/entry_card.py` | Created |
| `tp_transcriber/ui/widgets/sidebar.py` | Created |
| `tp_transcriber/ui/theme/style.qss` | Extended (appended new rules) |

Files read but **not modified**: `palette.py`, `audio_scanner.py`, `entry.py`, `main_window.py`.

---

## Public Symbols

### `SectionHeader(title, count=None, parent=None)`
`QWidget` — tracked uppercase section label with an expanding 1px divider.

| Method | Signature | Notes |
|---|---|---|
| `set_count` | `(count: int \| None) -> None` | Updates the `(n)` badge in the label |

QSS classes used: `SectionHeader` (label), `SectionDivider` (divider line).

---

### `FileCard(wav, has_entry, parent=None)`
`QFrame` — one card in the FILES list.

| Item | Type | Notes |
|---|---|---|
| `clicked` | `Signal()` | Emitted on `mousePressEvent` |
| `selected` | `bool` property | Getter/setter; toggling triggers QSS `[selected="true"]` repaint |
| `wav()` | `-> WavFile` | Returns the WavFile this card represents |

Constructor args:
- `wav: WavFile` — the file this card represents  
- `has_entry: bool` — drives the ▣ / □ right-side glyph

QSS classes used: `Card` (frame), `CardTitle` (filename label), `CardMeta` (duration/size label), `CardGlyph` (glyph label).

---

### `EntryCard(entry, parent=None)`
`QFrame` — one card in the ENTRIES list.

| Item | Type | Notes |
|---|---|---|
| `clicked` | `Signal()` | Emitted on single click (not while editing) |
| `renamed` | `Signal(str)` | Emitted with the new name after inline edit commits |
| `selected` | `bool` property | Getter/setter; triggers QSS repaint |
| `entry()` | `-> TranscriptionEntry` | Returns the current entry (name may be updated after rename) |
| `update_entry(entry)` | `(TranscriptionEntry) -> None` | Refresh card after external state change |

Inline rename: double-click the name label → QLineEdit appears, Enter commits, Escape cancels.

State glyph colours (set via inline `styleSheet` on the glyph label since they vary per entry):
- `linked` → `▣` in `TEXT_DIM` (#8B8B9E)  
- `missing` → `◇` in `ERROR` (#FF006E)  
- `modified` → `△` in `WARN` (#FFB800)

QSS classes used: `Card`, `CardEntryName`, `CardMeta`, `CardGlyph`.

---

### `Sidebar(parent=None)`
`QFrame#Sidebar` — the full 280px fixed-width left panel.

**Signals**

| Signal | Emitted when |
|---|---|
| `directory_browse_requested()` | BROWSE button clicked |
| `file_selected(WavFile)` | A FileCard is clicked |
| `entry_selected(TranscriptionEntry)` | An EntryCard is clicked |
| `entry_renamed(int, str)` | An EntryCard rename commits; args are entry id and new name |

**Methods**

| Method | Signature | Notes |
|---|---|---|
| `set_directory` | `(path: Path \| None) -> None` | Updates path label; None shows "—" |
| `set_files` | `(files: list[WavFile], entries_by_filename: dict[str, int]) -> None` | Rebuilds the FILES section; second arg maps filename → entry id for the ▣ glyph |
| `set_entries` | `(entries: list[TranscriptionEntry]) -> None` | Rebuilds the ENTRIES section |
| `set_selected_file` | `(filename: str \| None) -> None` | Highlights matching FileCard; deselects all others |
| `set_selected_entry` | `(entry_id: int \| None) -> None` | Highlights matching EntryCard; deselects all others |

**Layout internals** (integration pass should not rely on these):
- FILES and ENTRIES are each wrapped in a `QScrollArea` (no horizontal bar).  
- Section headers use `SectionHeader`.  
- Separators are `QFrame.SidebarSeparator` (1px horizontal lines).

---

## Assumptions About Other Agents' Interfaces

1. **`WavFile`** — used exactly as documented: `path: Path`, `duration_sec: float`, `size_bytes: int`, `.filename` property.  No other fields assumed.

2. **`TranscriptionEntry`** — all fields used as per `models/entry.py`.  The `id` field is assumed to be non-`None` for any entry that should appear in the list; cards with `id=None` are silently skipped in `set_entries`.

3. **`style.qss`** — assumed to be loaded globally by `app.py` before any widget is shown.  The sidebar does **not** call `setStyleSheet` on itself or its children, with the sole exception of the entry glyph label (which must vary its colour per status and cannot be expressed as a simple class selector).

4. **`main_window.py`** — not read or modified.  The integration pass should add the `Sidebar` instance to the main window layout and wire its signals to the controller/view model.  Recommended wiring:
   ```python
   sidebar.directory_browse_requested.connect(controller.on_browse)
   sidebar.file_selected.connect(controller.on_file_selected)
   sidebar.entry_selected.connect(controller.on_entry_selected)
   sidebar.entry_renamed.connect(controller.on_entry_renamed)
   ```

---

## Notes for Integration Pass

- Call `set_files` **after** `set_directory` so the section can be populated with the correct ▣ glyphs.  
- Call `set_selected_file` / `set_selected_entry` after populating the lists if you want to restore persisted selection on startup.  
- `entry_renamed` carries the entry **id**, not the entry object — the controller should use this to update the DB and then call `set_entries` to refresh the list.  
- The `__main__` harness in `sidebar.py` is a standalone visual test; run it with `python -m tp_transcriber.ui.widgets.sidebar` from the project root (requires PySide6 on the path).

---

# Main Pane Widgets — Handoff Notes

Agent: Main pane / right-hand content area
Files owned: `tp_transcriber/services/waveform.py`, `tp_transcriber/ui/widgets/waveform_widget.py`, `tp_transcriber/ui/widgets/header_bar.py`, `tp_transcriber/ui/widgets/action_bar.py`, `tp_transcriber/ui/widgets/transcript_view.py`, `tp_transcriber/ui/widgets/main_pane.py`

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/services/waveform.py` | Created |
| `tp_transcriber/ui/widgets/waveform_widget.py` | Created |
| `tp_transcriber/ui/widgets/header_bar.py` | Created |
| `tp_transcriber/ui/widgets/action_bar.py` | Created |
| `tp_transcriber/ui/widgets/transcript_view.py` | Created |
| `tp_transcriber/ui/widgets/main_pane.py` | Created |
| `tp_transcriber/ui/theme/style.qss` | Extended (appended MAIN PANE section) |

Files read but **not modified**: `palette.py`, `audio_scanner.py`, `entry.py`, `main_window.py`, `config.py`.

---

## Public Symbols

### `services.waveform.compute_peaks(wav_path, buckets=500) -> list[float]`
Reads a WAV with stdlib `wave`, downsamples to N peak buckets (each 0.0–1.0).
Handles mono and stereo (channels averaged). Tolerates sampwidth 1, 2, 3, 4.

---

### `WaveformWidget(parent=None)` — `QWidget`, fixed height 80px

| Method | Notes |
|---|---|
| `set_peaks(peaks: list[float])` | Supply compute_peaks() output |
| `set_progress(fraction: float)` | 0.0–1.0; dims bars right of the progress line |
| `clear()` | Resets to blank state |

Painted with QPainter, Antialiasing=OFF. 1px bars, 1px gaps, ACCENT color.
QSS class: `WaveformWidget`.

---

### `HeaderBar(parent=None)` — `QWidget`

| Signal / Method | Notes |
|---|---|
| `rename_requested: Signal(str)` | Emitted when user commits inline rename (Enter) |
| `set_name(name: str)` | Updates label without emitting |
| `set_meta(meta: dict)` | Keys: `"duration"`, `"language"`, `"model_size"`, `"source_filename"` |

Click the name label to enter inline edit. Enter commits, Escape cancels.
QSS IDs: `HeaderBar`, `HeaderNameLabel`, `HeaderNameEdit`. QSS class: `MetaPill`.

---

### `ActionBar(parent=None)` — `QWidget`

| Signal | Emitted when |
|---|---|
| `transcribe_clicked()` | TRANSCRIBE button |
| `re_transcribe_clicked()` | RE-TRANSCRIBE button |
| `play_clicked()` | PLAY button |
| `rename_clicked()` | RENAME button |
| `delete_clicked()` | DELETE button |

| Method | Notes |
|---|---|
| `set_mode(mode: str)` | `"empty"` / `"file"` / `"entry"` / `"missing"` |

Mode visibility table:

| Mode | TRANSCRIBE | RE-TRANSCRIBE | PLAY | RENAME | DELETE | Banner |
|---|---|---|---|---|---|---|
| empty | — | — | — | — | — | — |
| file | ✓ | — | ✓ | ✓ | — | — |
| entry | — | ✓ | ✓ | ✓ | ✓ | — |
| missing | — | — | — | ✓ | ✓ | ◇ MISSING SOURCE |

QSS IDs: `ActionBar`. QSS classes: `MissingBanner`.

---

### `TranscriptView(parent=None)` — subclasses `QTextEdit`

| Signal / Method | Notes |
|---|---|
| `edited_text: Signal(str)` | Fires on Ctrl/Cmd+S while editable; payload = full text |
| `append_segment(text: str)` | Appends text, auto-scrolls to bottom |
| `set_full_text(text: str)` | Replaces entire document content |
| `set_editable(editable: bool)` | Toggles read-only flag |

Double-click enters edit mode. QSS ID: `TranscriptView`.

---

### `MainPane(parent=None)` — `QWidget`

Composes all four sub-widgets. Forwards all child signals.

| Method | Notes |
|---|---|
| `show_empty()` | "No selection" placeholder |
| `show_file(wav: WavFile)` | File mode; waveform loads in background thread |
| `show_entry(entry, transcript_text)` | Entry mode; mode follows entry.status |

Property accessors: `.header`, `.waveform`, `.action_bar`, `.transcript`.

`__main__` harness: `python -m tp_transcriber.ui.widgets.main_pane`

---

## Assumptions About Other Agents' Interfaces

1. **`WavFile`** and **`TranscriptionEntry`** — used exactly as documented.
2. **`style.qss`** loaded globally by `app.py`; no inline styles except waveform bars.
3. **`widgets/__init__.py`** is agent C's file — integration pass must add exports for our new widgets.

---

## Integration Notes for Wiring Pass

1. **Replace `_build_main_pane()` in `main_window.py`** with a `MainPane()` instance.
2. Wire sidebar signals → `main_pane.show_file()` / `main_pane.show_entry()`.
3. Wire `transcribe_clicked` / `re_transcribe_clicked` → `TranscriptionWorker`.
4. Stream segments: `worker.segment` → `main_pane.transcript.append_segment(text)`.
5. Wire playback position → `main_pane.waveform.set_progress(pos_ms / dur_ms)`.
6. `modified` entry status currently maps to `"entry"` mode. A WARN amber banner can be added to `ActionBar` later without changing the API.
7. Add to `widgets/__init__.py`:
   ```python
   from .waveform_widget import WaveformWidget
   from .header_bar import HeaderBar
   from .action_bar import ActionBar
   from .transcript_view import TranscriptView
   from .main_pane import MainPane
   ```

## Known Limitations / TODOs

- Waveform PNG cache (PLAN §4.2) not yet implemented; peaks are recomputed on every `show_file` call.
- 24-bit WAV decoding uses a Python loop; fine for typical voice recordings, can be replaced with numpy for large files.
- `set_progress()` wiring to `QMediaPlayer` is a job for the integration pass.

---

# Window Chrome — Handoff Notes

Agent: Custom title bar + frameless window chrome  
Files owned: `tp_transcriber/ui/widgets/titlebar.py`, `tp_transcriber/ui/widgets/window_chrome.py`

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/titlebar.py` | Created |
| `tp_transcriber/ui/widgets/window_chrome.py` | Created |

No other files were modified.

---

## Public Symbols

### `titlebar.py`

```python
class TitleBar(QFrame)
    minimize_clicked          = Signal()   # minimize button pressed
    maximize_toggle_clicked   = Signal()   # max button OR double-click on empty area
    close_clicked             = Signal()   # close button pressed
```

**QSS hooks required** (already present in `style.qss`):
- `QFrame#TitleBar` — 36px bar, dark background, bottom border
- `QLabel#TitleLabel` — Inter weight 300, letter-spacing 3px, padded 14px left
- `QPushButton.TitleBarButton` — 36×36, no border, dim text
- `QPushButton.TitleBarButton#MinBtn / #MaxBtn / #CloseBtn`
- `QPushButton.TitleBarButton#CloseBtn:hover` — ERROR magenta on hover

### `window_chrome.py`

```python
def apply_frameless(
    window: QMainWindow,
    title_bar_height: int = 36,
) -> ChromeController | _NoOpChromeController

class ChromeController
    def minimize(self) -> None
    def toggle_max(self) -> None
    def close_(self) -> None

class _NoOpChromeController   # identical interface; all methods are no-ops (Wayland)
```

---

## Integration recipe (for the integration pass)

```python
# In MainWindow.__init__ — BEFORE window.show()

from tp_transcriber.ui.widgets.titlebar import TitleBar
from tp_transcriber.ui.widgets.window_chrome import apply_frameless

# 1. Replace the _build_title_bar() placeholder with TitleBar
bar = TitleBar(parent=central_widget)
root_layout.insertWidget(0, bar)   # index 0 = top of the VBox

# 2. Make the window frameless (must be before show())
chrome = apply_frameless(self)

# 3. Wire signals
bar.minimize_clicked.connect(chrome.minimize)
bar.maximize_toggle_clicked.connect(chrome.toggle_max)
bar.close_clicked.connect(chrome.close_)

# 4. Show
self.show()
```

**Critical ordering:** `apply_frameless` → then `show()`.  
If called on an already-visible window, call `self.hide()` first, apply, then `self.show()`.

---

## Architecture decisions

### System move / resize

Uses `QWindow.startSystemMove()` / `QWindow.startSystemResize()` (Qt 6 API) rather
than manual pixel-delta tracking. This gives correct behaviour on all platforms:
snap zones, HiDPI, multi-monitor, macOS animation. A manual-tracking fallback
covers the edge case where `windowHandle()` is None.

### Resize handles

Five invisible 6px `QWidget` strips are direct children of the `QMainWindow`
(outside its layout), positioned via `setGeometry` and kept on top via `raise_()`.
A `_ResizeManager` (QObject) listens for `Resize`, `WindowStateChange`, and `Show`
events on the window to reposition handles; handles auto-hide when maximized.

| Handle | Edges | Cursor |
|--------|-------|--------|
| Left strip | LeftEdge | SizeHorCursor |
| Right strip | RightEdge | SizeHorCursor |
| Bottom strip | BottomEdge | SizeVerCursor |
| Bottom-left | LeftEdge\|BottomEdge | SizeBDiagCursor |
| Bottom-right | RightEdge\|BottomEdge | SizeFDiagCursor |

The **top edge** and **top corners** are handled inside `TitleBar` (top 6px zone)
to avoid competition with its drag area.

### Wayland fallback

`apply_frameless` checks `QGuiApplication.platformName()` for `"wayland"`. On match:
logs a `WARNING`, skips `FramelessWindowHint`, returns `_NoOpChromeController`.
Callers never need to branch. Users can force X11 with `QT_QPA_PLATFORM=xcb`.

---

## Platform-specific caveats

- **Windows** — Native Aero drop-shadow is lost. Intentional (flat aesthetic). `startSystemMove` / `startSystemResize` work correctly via Qt's internal `WM_NCLBUTTONDOWN` dispatch.
- **macOS** — Traffic-light buttons suppressed by `FramelessWindowHint`. Custom buttons on the RIGHT is a deliberate design choice; do not restore native buttons.
- **Linux / X11** — Works on GNOME Mutter and KDE KWin. Some tiling WMs may intercept `startSystemResize`; cursor shape will still update correctly.
- **XWayland** — Platform name is `"xcb"`, so frameless mode applies. Behaviour depends on the compositor.

---

## Smoke-test note

The shell workspace was unavailable during build. The `__main__` harness in
`titlebar.py` was reviewed manually for correctness. Run it to verify on your OS:

```
python -m tp_transcriber.ui.widgets.titlebar
```

Expected: 700×420 dark frameless window with title bar, drag-to-move,
double-click-to-maximize, cursor changes at top/left/right/bottom edges,
functional min/max/close buttons.

---

# LibraryStats Widget — Handoff Notes (W1-D)

Agent: W1-D — Library stats widget  
Files owned: `tp_transcriber/ui/widgets/library_stats.py` (new)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/library_stats.py` | Created |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

No other files were modified.

---

## Public Symbols

### `LibraryStats(parent=None)` — `QWidget`

Compact single-line stats badge. Displays:

```
73 ENTRIES · 41H 12M · 287K WORDS · 4.2GB
```

| Method | Signature | Notes |
|---|---|---|
| `refresh` | `(store: EntryStore) -> None` | Recomputes all four stats and repaints the label. Safe to call from the main thread. |

**Visual spec:**
- 1px border in `BORDER` (`#2A2A3A`), `border-radius: 0`, `background: transparent`.
- `QLabel` inside: JetBrains Mono 10px, `TEXT_DIM` (`#8B8B9E`).
- Layout margins: 8px H × 4px V.
- Stats separated by `·` (U+00B7).
- `objectName`: `"LibraryStats"` (for QSS overrides if needed).

**Number formatting:**
- Count / word count: raw below 10 000; e.g. `1.2K`, `287K`, `1.2M`.
- Duration: `"4H 12M"` if ≥ 1 h, else `"42M"`. Always integer minutes.
- Disk: `"320MB"` / `"4.2GB"`. Below 10 units: one decimal place; above: integer.

---

## Contracts Assumed About Other Agents

1. **`EntryStore.list_all()`** returns a `list[TranscriptionEntry]`. Each entry has:
   - `duration_sec: float | None`
   - `word_count: int | None`
   Any `None` values are silently skipped in summation.

2. **`TRANSCRIPTS_DIR`** (from `tp_transcriber.config`) is the directory holding
   `{id}.txt` and `{id}.segments.json` sidecar files. The disk-usage scan globs
   these two patterns. Cap is 1 000 files for v1.

3. **`style.qss`** is loaded globally by `app.py` before widgets are shown.
   `LibraryStats` sets only its own `objectName`-scoped border style inline.

---

## Notes for Wave 2-C (Sidebar)

```python
from tp_transcriber.ui.widgets.library_stats import LibraryStats

# In Sidebar.__init__:
self._stats = LibraryStats(parent=self)
directory_section_layout.addWidget(self._stats)   # below BROWSE button

# In Sidebar.refresh() / set_entries() / set_files():
self._stats.refresh(self._store)
```

Wave 2-C must pass a real `EntryStore` instance (not just a list).

---

## Visual Test

```
python -m tp_transcriber.ui.widgets.library_stats
```

Expected: 600×80 dark window; single-line widget showing synthetic stats for
73 fake entries, e.g. `73 ENTRIES · 2H 05M · 204.0K WORDS · 0MB` (disk is 0
in harness since no real files exist under TRANSCRIPTS_DIR).

---

# SidebarControls — Handoff Notes (W1-E)

Agent: W1-E — Sidebar sort + group dropdowns
Files owned: `tp_transcriber/ui/widgets/sidebar_controls.py` (new)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/sidebar_controls.py` | Created |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

No other files were modified.

---

## Public Symbols

### `SidebarControls(parent=None)` — `QWidget`

Two-row strip of labelled dropdowns (SORT BY / GROUP BY).

| Item | Type | Notes |
|---|---|---|
| `sort_changed` | `Signal(str)` | Emitted on user change; values: `"date" \| "name" \| "duration" \| "language"` |
| `group_changed` | `Signal(str)` | Emitted on user change; values: `"none" \| "month" \| "language"` |
| `set_sort(key)` | `(str) -> None` | Silent programmatic update (no signal emitted) |
| `set_group(key)` | `(str) -> None` | Silent programmatic update (no signal emitted) |

Defaults on construction: `sort = "date"`, `group = "none"`.

`set_sort` / `set_group` block signals while updating, so they are safe
to call from re-render callbacks without causing infinite loops.

**Styling:** all colours resolved from `palette.py` at import time and
injected into inline QSS. No changes to `style.qss` required.

---

## Contracts Assumed About Wave 2-C (Sidebar)

Wave 2-C should:
1. Import `SidebarControls` and add one instance to the **NAMED FILES section**,
   placed between `SectionHeader("NAMED FILES", ...)` and the `entries_scroll`
   `QScrollArea`.
2. Connect both signals to a private re-render helper that re-orders /
   re-groups the `EntryCard` list in-place.
3. Pass `self` (the sidebar) as the `parent` argument.

Suggested wiring sketch:
```python
from tp_transcriber.ui.widgets.sidebar_controls import SidebarControls

# in _build_ui():
self._controls = SidebarControls(parent=entries_section)
entries_section_layout.addWidget(self._controls)  # before entries_scroll

self._controls.sort_changed.connect(self._rerender_entries)
self._controls.group_changed.connect(self._rerender_entries)
```

---

## Notes for Wave 3

- No new top-level dependencies.
- `SidebarControls` has zero DB / service dependencies; safe to construct
  before any store or worker is initialized.

---

## Visual Test

```
python -m tp_transcriber.ui.widgets.sidebar_controls
```

Expected: 280×180 dark window; two compact rows labelled SORT BY and
GROUP BY, each with a JetBrains Mono combo.  Changing either combo
prints to stdout, e.g.:

```
sort_changed  → 'name'
group_changed → 'month'
```

---

# Search Bar Widgets — Handoff Notes (W1-F)

Agent: W1-F — Search bar widgets
Files owned: `tp_transcriber/ui/widgets/search_bar.py` (new)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/search_bar.py` | Created |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

No other files were modified. All palette references are imported from
`tp_transcriber.ui.theme.palette`; no hex codes are hard-coded in the module.

---

## Public Symbols

### `GlobalSearchBar(parent=None)` — `QWidget`

Compact horizontal search strip for embedding above the UNKNOWN FILES list in the sidebar.

| Item | Type | Notes |
|---|---|---|
| `query_changed` | `Signal(str)` | Debounced 150 ms; fires on every keystroke |
| `cleared` | `Signal()` | Fires when user clicks ✕ |
| `submitted` | `Signal(str)` | Fires on Enter key |
| `set_query(q)` | `(str) -> None` | Programmatic text update; does NOT emit signals |
| `query()` | `() -> str` | Returns current input text |

Fixed height: 32 px. Bottom border only (1px BORDER). JetBrains Mono 12px input.

---

### `LocalSearchBar(parent=None)` — `QWidget`

In-transcript search strip with Prev / Next navigation and a match counter.
Starts **hidden**; call `open_and_focus()` to show it.

| Item | Type | Notes |
|---|---|---|
| `query_changed` | `Signal(str)` | Debounced 100 ms; fires on every keystroke |
| `next_clicked` | `Signal()` | Fires on `>` button click or Enter key |
| `prev_clicked` | `Signal()` | Fires on `<` button click or Shift+Enter |
| `closed` | `Signal()` | Fires when bar is dismissed (✕ or Escape) |
| `set_match_info(current, total)` | `(int, int) -> None` | Updates `"N of M"` label; pass `(0, 0)` to show `"—"` |
| `open_and_focus()` | `() -> None` | Shows bar, raises it, gives focus, selects all text |
| `close_bar()` | `() -> None` | Hides bar and emits `closed` |

Fixed height: 32 px. Button order (left→right): input · ‹ · › · `"N of M"` label · ✕.

---

## Aesthetic Details

Both widgets apply inline QSS self-contained within the file; the global `style.qss`
does NOT need to be updated. Key rules:

- Strip background: `BG_SURFACE`; 1px `BORDER` bottom edge only; no top/side borders.
- Input field: `border: 1px solid BORDER`; on focus → `border: 1px solid ACCENT`.
- Placeholder text colour: `TEXT_MUTE` (via `QLineEdit::placeholder` in inline QSS).
- All buttons: `border-radius: 0`; no shadows; hover → `ACCENT` colour + border.
- Match-info label: JetBrains Mono 11px, `TEXT_DIM`, right-aligned, fixed 68px width.

---

## Contracts Assumed About Other Agents

1. **Wave 2-C (Sidebar)** will embed `GlobalSearchBar` above the UNKNOWN FILES
   scroll area. Suggested placement (in `_build_ui`):
   ```python
   from tp_transcriber.ui.widgets.search_bar import GlobalSearchBar
   self._search_bar = GlobalSearchBar(parent=files_section)
   files_section_layout.insertWidget(1, self._search_bar)  # after SectionHeader
   ```
   Connect `query_changed` to a filter callback that hides non-matching `FileCard`s.

2. **Wave 2-D (MainPane / TranscriptView)** will embed `LocalSearchBar` inside
   the transcript pane, initially hidden:
   ```python
   from tp_transcriber.ui.widgets.search_bar import LocalSearchBar
   self._local_search = LocalSearchBar(parent=self)
   transcript_layout.insertWidget(0, self._local_search)  # above transcript view
   ```
   Connect Ctrl+F in the transcript view to `self._local_search.open_and_focus()`.
   Connect `closed` to return focus to the `TranscriptView`.
   Connect `query_changed` / `next_clicked` / `prev_clicked` to highlight logic
   and call `set_match_info(current, total)` in response.

3. **`style.qss`** — read but not modified. `GlobalSearchBar` and `LocalSearchBar`
   are fully self-styling via inline QSS (imported palette tokens only).

---

## Notes for Wave 3 (Integration Pass)

- No new top-level dependencies.
- Both widgets are safe to construct before any DB or worker is initialised.
- Ctrl+F shortcut: define a `QShortcut` in `MainPane` (or `TranscriptView`) rather
  than inside `LocalSearchBar` itself — that way the shortcut only fires when the
  main pane has focus.
- `GlobalSearchBar.query_changed` carries the debounced string; Wave 2-C should
  filter the file list in-place rather than rebuilding it from scratch to avoid
  flickering on every keystroke.

---

## Visual Test

```
python -m tp_transcriber.ui.widgets.search_bar
```

Expected: 480×200 dark window; `GlobalSearchBar` on top (with label), then
a "OPEN LOCAL BAR" button, then `LocalSearchBar` (initially hidden). Clicking
the button shows the local bar pre-loaded with "3 of 12". All interactions
print to stdout.

---

# Sidebar Upgrades — Handoff Notes (W2-C)

Agent: W2-C — Sidebar upgrades (search, sort/group, stats, multi-select)
File owned: `tp_transcriber/ui/widgets/sidebar.py` (modified)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/sidebar.py` | Modified — substantial rewrite |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

Files read (not modified): `file_card.py`, `entry_card.py`, `section_header.py`,
`search_bar.py`, `sidebar_controls.py`, `library_stats.py`, `palette.py`,
`entry.py`, `audio_scanner.py`, `db.py`.

---

## New Public API (additive — existing signals/methods unchanged)

### New signals

| Signal | Payload | Emitted when |
|---|---|---|
| `search_result_chosen(object)` | `WavFile \| TranscriptionEntry` | Any sidebar card is clicked; Wave 3 uses the active search query to decide whether to highlight in the transcript view |
| `batch_transcribe_requested(list)` | `list[WavFile]` | User clicks TRANSCRIBE SELECTED in the multi-select strip |

### New method

```python
def set_store(self, store: EntryStore) -> None:
    """Register the EntryStore instance.  Call once at app launch."""
```

Wave 3 should call `sidebar.set_store(store)` once before the first
`set_entries()` call so that `LibraryStats.refresh()` always has a valid store.

### Modified method (backward-compatible)

`set_entries(entries)` — signature unchanged.  Internally now caches the full
list for sort/group rebuilds and calls `self._library_stats.refresh(self._store)`
after updating the list.

---

## Feature Summary

### 1. Global search filter
`GlobalSearchBar` is embedded at the very top of the sidebar (above DIRECTORY).

- `query_changed` → `_on_search_query_changed(query)` which:
  - Calls `_apply_file_search_filter(query)` — shows/hides `_SelectableFileCard`
    widgets in UNKNOWN FILES and updates the section header count.
  - Calls `_rebuild_entries_list()` — re-applies filter, sort, and group on the
    full `_all_entries` list in NAMED FILES.
- `cleared` fires `_on_search_query_changed("")` (equivalent to clearing the query).
- `search_result_chosen` is emitted on every card click (file or entry), carrying
  the clicked item.  Wave 3 should inspect the current search query to decide
  whether to scroll/highlight the main pane.

### 2. Sort + group dropdowns
`SidebarControls` is embedded between the NAMED FILES `SectionHeader` and its
`QScrollArea`.

Sort keys implemented:
- `date`: `created_at` descending (newest first); `None` → epoch (last).
- `name`: `name` case-insensitive ascending.
- `duration`: `duration_sec` descending; `None` → 0.
- `language`: known languages A→Z, `None`/unknown last.

Group keys implemented (section dividers use `_GroupHeader`, a dim mono `QLabel`):
- `none`: flat list.
- `month`: groups by `created_at.strftime("%Y-%m")` label; `None` → "—".
- `language`: groups by `(language or "—").upper()`.

When grouping is active, the sort key still applies within each group (since
entries are globally sorted before groups are formed, same-group entries are
sorted by the current sort key).

### 3. Library stats badge
`LibraryStats` is embedded in the DIRECTORY section, beneath the BROWSE button.

`refresh(store)` is called at the end of every `set_entries()` call, provided
`set_store()` has been called first.  If no store has been registered, the badge
shows its initial blank state.

### 4. Multi-select for batch transcription
UNKNOWN FILES cards are wrapped in `_SelectableFileCard` (see below).  Checkboxes
are always visible (per spec).

- Checking a card adds its filename to `_checked_files`.
- `_SelectionStrip` is embedded at the bottom of the UNKNOWN FILES section and
  shows itself only when `≥1` visible card is checked.
- Strip buttons:
  - SELECT ALL — calls `set_checked(True)` on all *visible* cards.
  - CLEAR — unchecks all cards and clears `_checked_files`.
  - TRANSCRIBE SELECTED (n) — emits `batch_transcribe_requested(list[WavFile])`
    with the currently checked and visible WAV files; does NOT start transcription.

---

## FileCard Extension Contract (HANDOFF for Wave 3 / Follow-up)

`_SelectableFileCard` in `sidebar.py` is a **temporary mock** that wraps
`FileCard` to add checkbox support without modifying `file_card.py`.

**Wave 3 or a follow-up agent should extend `FileCard` directly** with:

```python
class FileCard(QFrame):
    # NEW:
    toggled = Signal(bool)           # emitted when checkbox is checked/unchecked

    def set_selectable(self, on: bool) -> None:
        """Show or hide the internal checkbox."""

    def set_checked(self, val: bool) -> None:
        """Set checked state without emitting toggled."""

    @property
    def checked(self) -> bool:
        """Whether the checkbox is currently checked."""
```

Once `FileCard` is extended, `sidebar.py` can:
1. Replace `_SelectableFileCard` with `FileCard` everywhere.
2. Delete the `_SelectableFileCard` class.
3. Change `_file_cards: dict[str, _SelectableFileCard]` to
   `dict[str, FileCard]`.

The checkbox aesthetic:
- 13×13 px indicator; `border: 1px solid BORDER`; `border-radius: 0`.
- Hover: `border: 1px solid BORDER_HOT`.
- Checked: `background: ACCENT`; `border: 1px solid ACCENT`.
- No checkmark image — solid fill is the indicator.

---

## Store Reference Strategy

`set_store(store)` is the chosen mechanism (Wave 3 calls it once at app launch).
`set_entries()` does **not** accept a `store` keyword — the store is cached at
init and reused on every `set_entries()` call.

Rationale: keeps the `set_entries` signature clean and avoids accidentally
changing the store mid-session.

---

## Assumptions About Other Agents

1. `GlobalSearchBar.query_changed(str)` — debounced 150 ms; signal carries the
   current query string.  Cleared signal emits no payload; wired to emit `""`.
2. `SidebarControls` — defaults on construction: `sort = "date"`, `group = "none"`.
   `sort_changed` / `group_changed` emit the key string; sidebar re-renders on
   every change.
3. `LibraryStats.refresh(store)` — safe to call from main thread; synchronous.
   `store.list_all()` returns `list[TranscriptionEntry]`.
4. `EntryStore.list_all()` returns a `list[TranscriptionEntry]`.  Each entry has
   `id`, `name`, `source_filename`, `created_at`, `duration_sec`, `language`,
   `word_count`.  `None` values are tolerated in sort keys and stats.

---

## Notes for Wave 3 (Integration Pass)

1. Call `sidebar.set_store(store)` **once**, before the first `set_entries()`.
2. Connect new signals:
   ```python
   sidebar.search_result_chosen.connect(handle_search_jump)
   sidebar.batch_transcribe_requested.connect(batch_transcribe_queue_start)
   ```
3. `handle_search_jump(item)` receives a `WavFile` or `TranscriptionEntry`.
   Wave 3 should open the item (same as `file_selected` / `entry_selected`) AND,
   if `sidebar._search_query` is non-empty, tell the transcript view to highlight
   the matching text.
4. `batch_transcribe_queue_start(wavs)` receives `list[WavFile]`.  Wave 3 is
   responsible for queuing/scheduling the actual transcription.
5. No new top-level dependencies added by this wave.

---

## Visual Test

```
python -m tp_transcriber.ui.widgets.sidebar
```

Expected:
- Dark 380×700 window with GlobalSearchBar at top.
- Typing in the search bar hides non-matching cards in both sections.
- NAMED FILES section has SORT BY / GROUP BY dropdowns; changing them re-renders
  the entry list (with month/language group headers when applicable).
- UNKNOWN FILES cards show small checkboxes in their top-right corners.
- Checking ≥1 card reveals the SELECT ALL / CLEAR / TRANSCRIBE SELECTED (n)
  strip at the bottom of the UNKNOWN FILES section.
- All interactions print to stdout.

---

# Main Pane Upgrades — Handoff Notes (W2-D)

Agent: W2-D — Main pane upgrades (local search, seek mode, batch status)
File owned: `tp_transcriber/ui/widgets/main_pane.py` (modified)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/main_pane.py` | Modified |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

Files read (not modified): `transcript_view.py`, `search_bar.py`,
`action_bar.py`, `audio_player_widget.py`, `header_bar.py`,
`waveform_widget.py`, `palette.py`, `entry.py`, `audio_scanner.py`.

---

## New Public API

### New signal

```python
seek_to_ms = Signal(int)   # forwarded from TranscriptView.seek_requested
```

Wave 3 must connect this to `AudioPlayer.seek(ms)` — and ONLY seek, not
auto-play.  The user already made an explicit click to jump; auto-play
would be a surprise.

### New methods

```python
def open_local_search(self) -> None:
    """Show the LocalSearchBar above the transcript and give it focus.

    Wave 3 should bind Ctrl+F to this.  No-op when the entry page is not
    currently displayed (so Ctrl+F doesn't fire on empty/file pages).
    """

def close_local_search(self) -> None:
    """Programmatically close the LocalSearchBar (e.g. on entry change)."""

def set_batch_status(self, text: str | None) -> None:
    """Show/hide the batch-progress slot above the action bar.

    Pass None or '' to hide; pass a non-empty string to show.
    E.g.: pane.set_batch_status('BATCH: 3 OF 8 COMPLETE')
    """
```

### New property

```python
@property
def local_search(self) -> LocalSearchBar:
    """The LocalSearchBar instance (rarely needed; prefer open_local_search)."""
```

---

## Layout Changes

The lower half of the vertical splitter changed from a bare `TranscriptView`
to a new `_transcript_area` QWidget wrapper.  Internal layout (top → bottom):

```
_transcript_hdr  [QWidget, 28 px fixed, object-name "TranscriptHeader"]
    └── "TRANSCRIPT" label (left)  +  _seek_toggle QPushButton (right)
_local_search    [LocalSearchBar, hidden until open_local_search()]
_transcript      [TranscriptView, stretch=1]
```

The batch-status slot was inserted into the existing `_top_stack` between
`_player` and `_action_bar`:

```
_top_stack
    _header
    _player
    _batch_bar   ← NEW (hidden when empty)
    _action_bar
```

---

## TranscriptView Interface Contract (Wave 1-F dependency)

The following methods and signals **must be added to `TranscriptView`** by
a future wave (originally scoped to Wave 1-F).  Until they exist, all
MainPane connections degrade gracefully (no-op / silent AttributeError):

### Methods TranscriptView must implement

```python
def begin_search(self, query: str) -> None:
    """Start an in-document search for *query*.

    Highlight all matches and emit match_count_changed with the total
    count and the current (first) match index.
    """

def search_next(self) -> None:
    """Advance to the next match and emit match_count_changed."""

def search_prev(self) -> None:
    """Go back to the previous match and emit match_count_changed."""

def end_search(self) -> None:
    """Clear all search highlights and reset state."""

def set_seek_mode(self, enabled: bool) -> None:
    """Toggle click-to-seek mode.

    When enabled=True, a click anywhere in the transcript emits
    seek_requested(ms) instead of moving the text cursor.  The cursor
    shape should change to Qt.CursorShape.PointingHandCursor while
    seek mode is active.
    """
```

### Signals TranscriptView must add

```python
match_count_changed = Signal(int, int)
# (current_match_index: int, total_matches: int)
# current is 1-based; 0 means "no results".
# Connected by MainPane to LocalSearchBar.set_match_info.

seek_requested = Signal(int)
# (position_ms: int)
# Emitted when the user clicks a segment in seek mode.
# Connected by MainPane to MainPane.seek_to_ms (and thence to Wave 3).
```

### How MainPane connects them

MainPane connects these in `__init__` inside `try/except AttributeError`
blocks so the app boots even if the Wave 1-F additions are absent:

```python
try:
    self._transcript.match_count_changed.connect(self._local_search.set_match_info)
except AttributeError:
    pass

try:
    self._transcript.seek_requested.connect(self.seek_to_ms)
except AttributeError:
    pass
```

Method calls (`begin_search`, `search_next`, etc.) go through private
helpers that use `getattr(..., None)` so they also degrade silently.

---

## Wave 3 Integration Recipe

```python
# 1. Bind Ctrl+F to open the local search bar.
from PySide6.QtGui import QKeySequence, QShortcut
_search_sc = QShortcut(QKeySequence("Ctrl+F"), main_pane)
_search_sc.activated.connect(main_pane.open_local_search)

# 2. Connect seek-to-ms to the audio player (seek only — no auto-play).
main_pane.seek_to_ms.connect(audio_player.seek)   # seek(ms: int), not play

# 3. Update batch status during batch transcription.
batch_worker.progress_update.connect(
    lambda done, total: main_pane.set_batch_status(
        f"BATCH: {done} OF {total} COMPLETE" if done < total else None
    )
)
# Clear on completion:
batch_worker.finished.connect(lambda: main_pane.set_batch_status(None))
```

---

## Aesthetic Notes

All new elements use palette tokens imported from `palette.py` — no
hard-coded hex codes in the module.  Inline QSS is scoped to
`QWidget#TranscriptHeader`, `QLabel#BatchStatusBar`, and
`QPushButton#SeekToggleButton` so there is no risk of leaking styles
into other widgets.

- `_transcript_hdr`: BG_SURFACE background, 1px BORDER bottom edge.
- `_seek_toggle`: 24×24 px, border-radius 0, TEXT_DIM/BORDER when off,
  ACCENT/ACCENT when checked.
- `_batch_bar`: 24 px fixed height, BG_ELEVATED background, 1px BORDER
  all sides, TEXT_DIM JetBrains Mono 11px with 1px letter spacing.
- `_local_search`: unchanged from Wave 1-F; no style overrides added here.

---

## Visual Test

```
python -m tp_transcriber.ui.widgets.main_pane
```

Expected (W2-D additions):
- "Ctrl+F" button in the overlay opens the LocalSearchBar between the
  transcript header and the transcript view.
- The transcript header row ("TRANSCRIPT" + ⊙ button) is visible above
  the transcript in ENTRY (linked) and ENTRY (missing) modes.
- Clicking ⊙ toggles the button to ACCENT colour; clicking again resets.
- "BATCH" button toggles the amber batch-status slot above the action bar
  on and off.
- show_empty() and show_file() close the search bar and deactivate seek.
- All seek_to_ms signals print to stdout.

---

# TranscriptView Rewrite — Handoff Notes (W2-B)

Agent: W2-B — TranscriptView substantial rewrite  
File owned: `tp_transcriber/ui/widgets/transcript_view.py` (rewritten)  
Palette touched: `tp_transcriber/ui/theme/palette.py` (one line added)

---

## Files Touched

| File | Status |
|---|---|
| `tp_transcriber/ui/widgets/transcript_view.py` | Rewritten |
| `tp_transcriber/ui/theme/palette.py` | Added `EDIT_ORANGE = "#FF8800"` |
| `tp_transcriber/ui/widgets/HANDOFF.md` | Appended (this section) |

No other files were modified.

---

## New / Expanded Public API

### Signals

| Signal | Payload | Purpose |
|---|---|---|
| `edited_text` | `str` | Ctrl/Cmd+S in editable mode → full text (unchanged from before) |
| `match_count_changed` | `(int, int)` | `(current_1based, total)` — drive `LocalSearchBar.set_match_info` |
| `seek_requested` | `int` | ms within the source — connect to `AudioPlayer.seek(ms)` **not** play |
| `edits_changed` | `list` | Full edits list — Wave 3 persists this to `{id}.edits.json` |

### Content methods

```python
def set_segments(self, segments: list[dict]) -> None
    # Now reads "words" list and "speaker" field in addition to start/end/text.
    # Clears existing edits on each call. Call set_edits() afterward to re-apply.

def append_segment(self, text: str) -> None   # unchanged
def set_full_text(self, text: str) -> None    # unchanged
```

### Playback highlight

```python
def set_playhead_ms(self, ms: int) -> None    # unchanged signature; now word-level
def clear_highlight(self) -> None             # unchanged
```

### Search

```python
def begin_search(self, query: str) -> None
def search_next(self) -> None
def search_prev(self) -> None
def end_search(self) -> None
```

### Seek mode

```python
def set_seek_mode(self, on: bool) -> None
```

### Inline edits

```python
def set_edits(self, edits: list[dict]) -> None
# Edit dict schema:
#   {"type": "strikeout", "char_start": int, "char_end": int}
#   {"type": "addition",  "anchor_char": int, "text": str}
# Char positions are in "base doc space" — after speaker labels, before additions.
```

### Legacy / compat (unchanged)

```python
def set_editable(self, editable: bool) -> None
```

---

## Architectural Notes for Wave 3

### 1. Word-smooth wave animation

The overlay widget (`_GlowOverlay`) now reads `_paint_x, _paint_y` from the
owner instead of computing a position from the playhead time directly.  A 16 ms
`QTimer` in `TranscriptView` lerps `_paint_x/_paint_y` toward `_target_x/_target_y`
at 18 % per tick, giving the "inertia" feel.  The glow shape (horizontal rectangle
with QLinearGradient) is preserved from the previous implementation.

### 2. set_segments / set_edits ordering

```
Wave 3 flow on entry open:
  1. tv.set_segments(segments)          ← clears edits, rebuilds doc
  2. tv.set_edits(saved_edits)          ← re-applies saved edits from .edits.json
  3. tv.set_playhead_ms(player.pos_ms)  ← restore playhead position if needed
```

`set_segments` always clears edits; Wave 3 MUST call `set_edits` afterward if
there are saved edits.  This is intentional: the base document is rebuilt fresh
from the segment data, so edit char positions are always valid in the new doc.

### 3. edits_changed signal

`edits_changed` is declared on `TranscriptView` but is **not emitted internally**
by this wave.  Wave 3 owns the edit-creation UX (toolbar buttons, right-click
menu, etc.).  When the user creates or removes an edit via Wave 3's UI, Wave 3
should:
1. Mutate its own `edits: list[dict]` list.
2. Call `tv.set_edits(edits)` to re-render.
3. Persist the edits list (save to `{id}.edits.json`).

If Wave 3 wishes to notify other subscribers that edits changed, it can emit
`tv.edits_changed.emit(edits)` after step 2.

### 4. Seek mode wiring

```python
# Wave 3 connect pattern — seek ONLY, no auto-play:
tv.seek_requested.connect(audio_player.seek)    # audio_player.seek(ms: int)
# DO NOT connect to audio_player.play() here
```

### 5. Search integration with LocalSearchBar (W1-F)

```python
# In MainPane or wherever LocalSearchBar is wired:
local_search.query_changed.connect(tv.begin_search)
local_search.next_clicked.connect(tv.search_next)
local_search.prev_clicked.connect(tv.search_prev)
local_search.closed.connect(tv.end_search)
tv.match_count_changed.connect(local_search.set_match_info)
```

### 6. Speaker labels

Labels are rendered in `TEXT_DIM`, bold, using the "SPEAKER_XX: " prefix drawn
from the `"speaker"` field of each segment dict.  They are excluded from:
- The search surface (`begin_search` skips matches in label ranges).
- The edit surface (edit char positions are in "base doc space" which starts
  *after* the label; labels cannot be struck out or have additions anchored
  inside them).

Speaker labels are purely decorative. If a segment has no `"speaker"` key, no
prefix is shown.

### 7. Edit char positions — important subtlety

`char_start`, `char_end`, `anchor_char` in edit dicts are in **base doc space**:
positions in the document *after* speaker labels have been inserted, but *before*
any addition text has been inserted.

This means:
- Position 0 = first char of the first segment's text (or first char of the
  first speaker label if that segment has one).
- The same positions are stable across repeated `set_edits` calls (they always
  refer to the base doc, not the post-edit doc).
- Positions shift if the user changes the segments (different recording, retranscription).
  Wave 3 must clear edits when re-transcribing an entry.

---

## New Palette Token

```python
# tp_transcriber/ui/theme/palette.py
EDIT_ORANGE = "#FF8800"   # neon orange for user-added text overlays
```

Use `palette.EDIT_ORANGE` wherever addition text colour is needed.

---

## New Top-Level Dependencies

None.  All functionality uses PySide6 primitives already required by the project.

---

## Demo / Visual Test

```
python -m tp_transcriber.ui.widgets.transcript_view
```

Expected:
- Dark window with monospace transcript showing two speaker-labelled segments.
- "Load Segments" pre-loads DEMO_SEGMENTS on startup.
- "Simulate Playhead" button starts a timer that advances the playhead; the wave
  animation glides word-to-word with visible inertia.
- "Apply Edits" strikes out a word range (TEXT_DIM + strikethrough) and inserts
  orange addition text.
- "Search 'is'" highlights all occurrences (ACCENT_DIM background); active match
  gets full ACCENT background; Prev/Next cycle through.
- "Seek Mode: OFF" toggles seek mode; hovering over a segment draws a 1px ACCENT
  underline; clicking prints the segment's start time in ms to the status label.
- Speaker labels are in TEXT_DIM bold; search skips them.


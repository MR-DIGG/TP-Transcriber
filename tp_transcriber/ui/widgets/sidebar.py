"""Sidebar — the full 280px left panel for TP Transcriber.

Two tabs, each filling the panel below the GlobalSearchBar:

  ┌──────────────────────────┐
  │  [ SEARCH… ]         [✕] │   ← GlobalSearchBar  (always visible)
  │  [DIRECTORY] [LIBRARY]   │   ← tab bar
  ├──────────────────────────┤
  │  DIRECTORY tab:          │
  │    path + BROWSE + stats │
  │    ── UNKNOWN FILES (n) ─│   ← scrollable _SelectableFileCards
  │    multi-select strip    │     (visible when ≥1 checked)
  ├──────────────────────────┤
  │  LIBRARY tab:            │
  │    sort/group controls   │
  │    ── LIBRARY (n) ───────│   ← SidebarControls + EntryCards
  └──────────────────────────┘

Only ONE item across both sections may be selected at a time.
Selecting a file switches to DIRECTORY; selecting an entry switches to LIBRARY.

Public signals (additive — does not break original API):
    directory_browse_requested()
    file_selected(WavFile)
    entry_selected(TranscriptionEntry)
    entry_renamed(int, str)          # entry id, new name
    search_result_chosen(object)     # WavFile | TranscriptionEntry — carry item on click
    batch_transcribe_requested(list) # list[WavFile]

Public methods (original API preserved):
    set_directory(path: Path | None)
    set_files(files, entries_by_filename)
    set_entries(entries)
    set_selected_file(filename: str | None)
    set_selected_entry(entry_id: int | None)

New methods (W2-C):
    set_store(store: EntryStore)     # call once at app launch

FileCard extension contract (HANDOFF):
    This module wraps FileCard in _SelectableFileCard to add checkbox support
    without modifying file_card.py.  See HANDOFF.md note for the proper
    interface Wave 3 / follow-up should build into FileCard directly.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.models.tag import Tag, TagGroup
from tp_transcriber.services.audio_scanner import WavFile
from tp_transcriber.ui.theme import palette
from tp_transcriber.ui.widgets.entry_card import EntryCard
from tp_transcriber.ui.widgets.file_card import FileCard
from tp_transcriber.ui.widgets.library_stats import DirectoryStats, LibraryStats
from tp_transcriber.ui.widgets.search_bar import GlobalSearchBar
from tp_transcriber.ui.widgets.section_header import SectionHeader
from tp_transcriber.ui.widgets.sidebar_controls import (
    DIRECTORY_GROUP_OPTIONS,
    DIRECTORY_SORT_OPTIONS,
    LIBRARY_GROUP_OPTIONS,
    SidebarControls,
)

if TYPE_CHECKING:
    from tp_transcriber.models.db import EntryStore


# ---------------------------------------------------------------------------
# QSS snippets — self-contained, palette-token-based
# ---------------------------------------------------------------------------

_CHECKBOX_QSS = f"""
QCheckBox {{
    spacing: 0;
    background: transparent;
    border: none;
    padding: 0;
    margin: 0;
}}
QCheckBox::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    background: transparent;
}}
QCheckBox::indicator:hover {{
    border: 1px solid {palette.BORDER_HOT};
}}
QCheckBox::indicator:checked {{
    background-color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}
QCheckBox::indicator:checked:hover {{
    background-color: {palette.ACCENT_DIM};
    border: 1px solid {palette.ACCENT_DIM};
}}
"""

_STRIP_BTN_QSS = f"""
QPushButton {{
    background: transparent;
    color: {palette.TEXT_DIM};
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    padding: 0 8px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 1px;
    min-height: 22px;
    max-height: 22px;
}}
QPushButton:hover {{
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}
QPushButton#TranscribeSelectedBtn {{
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}
QPushButton#TranscribeSelectedBtn:hover {{
    background: {palette.ACCENT};
    color: {palette.BG_DEEP};
}}
"""

_GROUP_HEADER_QSS = f"""
QLabel#GroupHeader {{
    color: {palette.TEXT_MUTE};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    font-weight: 400;
    letter-spacing: 2px;
    padding: 8px 12px 4px 16px;
    border-bottom: 1px solid {palette.BORDER};
    background: transparent;
}}
"""

_TAB_BAR_QSS = f"""
QWidget#SidebarTabBar {{
    background: {palette.BG_SURFACE};
    border-bottom: 1px solid {palette.BORDER};
}}
"""

_TAB_BTN_QSS = f"""
QPushButton {{
    background: transparent;
    color: {palette.TEXT_MUTE};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 8px 20px 6px 20px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    font-weight: 400;
    letter-spacing: 2px;
    min-height: 30px;
}}
QPushButton:hover {{
    color: {palette.TEXT_DIM};
    border-bottom: 2px solid {palette.BORDER_HOT};
}}
QPushButton[active="true"] {{
    color: {palette.ACCENT};
    border-bottom: 2px solid {palette.ACCENT};
}}
"""


# ---------------------------------------------------------------------------
# _GroupHeader — thin label inserted between entry groups
# ---------------------------------------------------------------------------

class _GroupHeader(QLabel):
    """A dim mono section divider inserted between grouped entry sets."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text.upper(), parent)
        self.setObjectName("GroupHeader")
        self.setStyleSheet(_GROUP_HEADER_QSS)


# ---------------------------------------------------------------------------
# _SelectionStrip — action bar for multi-select mode
# ---------------------------------------------------------------------------

class _SelectionStrip(QWidget):
    """Thin action strip at the bottom of UNKNOWN FILES (visible when ≥1 card checked).

    Buttons:  [ SELECT ALL ]  [ CLEAR ]  ·····  [ TRANSCRIBE (n) ]

    The transcribe button intentionally reads just "TRANSCRIBE" rather
    than "TRANSCRIBE SELECTED" — the strip itself is only visible when
    one or more cards are checked, so the word "SELECTED" is already
    implicit from context and adds noise.

    Signals:
        select_all_clicked()
        clear_clicked()
        transcribe_clicked()

    Methods:
        set_count(n): Updates the TRANSCRIBE button label; hides strip if n == 0.
    """

    select_all_clicked = Signal()
    clear_clicked = Signal()
    transcribe_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SelectionStrip")
        self.setStyleSheet(
            f"#SelectionStrip {{"
            f"  background: {palette.BG_SURFACE};"
            f"  border-top: 1px solid {palette.BORDER};"
            f"}}"
        )
        self.hide()
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self._select_all_btn = QPushButton("SELECT ALL", self)
        self._select_all_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._select_all_btn.clicked.connect(self.select_all_clicked)

        self._clear_btn = QPushButton("CLEAR", self)
        self._clear_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._clear_btn.clicked.connect(self.clear_clicked)

        self._transcribe_btn = QPushButton("TRANSCRIBE (0)", self)
        self._transcribe_btn.setObjectName("TranscribeSelectedBtn")
        self._transcribe_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._transcribe_btn.clicked.connect(self.transcribe_clicked)

        layout.addWidget(self._select_all_btn)
        layout.addWidget(self._clear_btn)
        layout.addStretch(1)
        layout.addWidget(self._transcribe_btn)

    def set_count(self, n: int) -> None:
        """Update the button label and show/hide the strip based on count."""
        self._transcribe_btn.setText(f"TRANSCRIBE ({n})")
        self.setVisible(n > 0)


# ---------------------------------------------------------------------------
# _SelectableFileCard — FileCard wrapper with checkbox overlay
#
# HANDOFF NOTE FOR WAVE 3 / FOLLOW-UP:
#   This is a temporary mock.  The proper fix is to extend FileCard directly:
#
#       class FileCard(QFrame):
#           toggled = Signal(bool)          # new
#           def set_selectable(self, on: bool) -> None: ...   # new
#           def set_checked(self, val: bool) -> None: ...     # new
#
#   Once FileCard exposes that interface, this wrapper class can be deleted
#   and sidebar.py can use FileCard directly everywhere it uses
#   _SelectableFileCard.  The public contract this wrapper provides:
#       .wav() -> WavFile
#       .selected (bool property, read/write)
#       .clicked  Signal()
#       .toggled  Signal(bool)
#       .set_selectable(on: bool) -> None
#       .set_checked(val: bool) -> None
#       .checked  (bool property, read-only)
# ---------------------------------------------------------------------------

class _SelectableFileCard(QWidget):
    """Wraps FileCard and overlays a small QCheckBox in the top-right corner.

    The checkbox is always visible (per spec: UNKNOWN FILES cards get a
    checkbox in their top-right corner).  Clicking the card still emits
    ``clicked``; toggling the checkbox emits ``toggled(bool)``.
    """

    clicked = Signal()
    toggled = Signal(bool)

    def __init__(
        self,
        wav: WavFile,
        has_entry: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._card = FileCard(wav, has_entry, self)

        # Checkbox — overlaid absolutely in top-right corner
        self._checkbox = QCheckBox(self)
        self._checkbox.setStyleSheet(_CHECKBOX_QSS)
        self._checkbox.setVisible(False)
        self._checkbox.setFixedSize(20, 20)
        self._checkbox.toggled.connect(self.toggled)

        # Forward card clicks
        self._card.clicked.connect(self.clicked)

        # Layout: card fills the wrapper
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._card)

        self._checkbox.raise_()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        # Keep checkbox pinned to top-right; 6px inset from each edge
        cb = self._checkbox
        cb.move(self.width() - cb.width() - 6, 6)
        cb.raise_()

    # ------------------------------------------------------------------
    # Selectable mock interface (mirrors the intended FileCard extension)
    # ------------------------------------------------------------------

    def set_selectable(self, on: bool) -> None:
        """Show or hide the checkbox.  When hidden, clears the checked state."""
        self._checkbox.setVisible(on)
        if not on:
            self._checkbox.blockSignals(True)
            self._checkbox.setChecked(False)
            self._checkbox.blockSignals(False)

    @property
    def checked(self) -> bool:
        """Whether the checkbox is currently checked."""
        return self._checkbox.isChecked()

    def set_checked(self, val: bool) -> None:
        """Set checked state without emitting ``toggled``."""
        self._checkbox.blockSignals(True)
        self._checkbox.setChecked(val)
        self._checkbox.blockSignals(False)

    # ------------------------------------------------------------------
    # Delegate to inner FileCard
    # ------------------------------------------------------------------

    def wav(self) -> WavFile:
        return self._card.wav()

    @property
    def selected(self) -> bool:
        return self._card.selected

    @selected.setter
    def selected(self, value: bool) -> None:
        self._card.selected = value


# ---------------------------------------------------------------------------
# _SelectableEntryCard — EntryCard wrapper with checkbox overlay
#
# Mirrors the _SelectableFileCard pattern used in the DIRECTORY tab so that
# the LIBRARY tab provides an identical multi-select experience.
# ---------------------------------------------------------------------------

class _SelectableEntryCard(QWidget):
    """Wraps EntryCard and overlays a small QCheckBox in the top-right corner.

    The checkbox is always visible when the LIBRARY tab is in select-mode.
    Clicking the card still emits ``clicked``; toggling the checkbox emits
    ``toggled(bool)``; inline rename still emits ``renamed(str)``.
    """

    clicked = Signal()
    renamed = Signal(str)
    toggled = Signal(bool)

    def __init__(
        self,
        entry: TranscriptionEntry,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._card = EntryCard(entry, self)

        # Checkbox — overlaid absolutely in top-right corner
        self._checkbox = QCheckBox(self)
        self._checkbox.setStyleSheet(_CHECKBOX_QSS)
        self._checkbox.setVisible(False)
        self._checkbox.setFixedSize(20, 20)
        self._checkbox.toggled.connect(self.toggled)

        # Forward card signals
        self._card.clicked.connect(self.clicked)
        self._card.renamed.connect(self.renamed)

        # Layout: card fills the wrapper
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._card)

        self._checkbox.raise_()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        cb = self._checkbox
        cb.move(self.width() - cb.width() - 6, 6)
        cb.raise_()

    # ------------------------------------------------------------------
    # Selectable interface (mirrors _SelectableFileCard contract)
    # ------------------------------------------------------------------

    def set_selectable(self, on: bool) -> None:
        """Show or hide the checkbox.  When hidden, clears the checked state."""
        self._checkbox.setVisible(on)
        if not on:
            self._checkbox.blockSignals(True)
            self._checkbox.setChecked(False)
            self._checkbox.blockSignals(False)

    @property
    def checked(self) -> bool:
        return self._checkbox.isChecked()

    def set_checked(self, val: bool) -> None:
        """Set checked state without emitting ``toggled``."""
        self._checkbox.blockSignals(True)
        self._checkbox.setChecked(val)
        self._checkbox.blockSignals(False)

    # ------------------------------------------------------------------
    # Delegate to inner EntryCard
    # ------------------------------------------------------------------

    def entry(self) -> TranscriptionEntry:
        return self._card.entry()

    def update_entry(self, entry: TranscriptionEntry) -> None:
        self._card.update_entry(entry)

    @property
    def selected(self) -> bool:
        return self._card.selected

    @selected.setter
    def selected(self, value: bool) -> None:
        self._card.selected = value


# ---------------------------------------------------------------------------
# _LibrarySelectionStrip — action bar for library multi-select mode
# ---------------------------------------------------------------------------

class _LibrarySelectionStrip(QWidget):
    """Thin action strip at the bottom of LIBRARY (visible when ≥1 card checked).

    Buttons:  [ SELECT ALL ]  [ CLEAR ]  ·····  [ RE-TRANSCRIBE SELECTED (n) ]

    Signals:
        select_all_clicked()
        clear_clicked()
        re_transcribe_clicked()

    Methods:
        set_count(n): Updates the RE-TRANSCRIBE button label; hides strip if n == 0.
    """

    select_all_clicked = Signal()
    clear_clicked = Signal()
    re_transcribe_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LibrarySelectionStrip")
        self.setStyleSheet(
            f"#LibrarySelectionStrip {{"
            f"  background: {palette.BG_SURFACE};"
            f"  border-top: 1px solid {palette.BORDER};"
            f"}}"
        )
        self.hide()
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self._select_all_btn = QPushButton("SELECT ALL", self)
        self._select_all_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._select_all_btn.clicked.connect(self.select_all_clicked)

        self._clear_btn = QPushButton("CLEAR", self)
        self._clear_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._clear_btn.clicked.connect(self.clear_clicked)

        self._re_transcribe_btn = QPushButton("RE-TRANSCRIBE SELECTED (0)", self)
        self._re_transcribe_btn.setObjectName("TranscribeSelectedBtn")
        self._re_transcribe_btn.setStyleSheet(_STRIP_BTN_QSS)
        self._re_transcribe_btn.clicked.connect(self.re_transcribe_clicked)

        layout.addWidget(self._select_all_btn)
        layout.addWidget(self._clear_btn)
        layout.addStretch(1)
        layout.addWidget(self._re_transcribe_btn)

    def set_count(self, n: int) -> None:
        """Update the button label and show/hide the strip based on count."""
        self._re_transcribe_btn.setText(f"RE-TRANSCRIBE SELECTED ({n})")
        self.setVisible(n > 0)


# ---------------------------------------------------------------------------
# Sort / group helpers
# ---------------------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1)


def _sort_files(
    files: list[WavFile],
    sort_key: str,
) -> list[WavFile]:
    """Return a new list of WavFiles sorted by *sort_key*."""
    if sort_key == "name":
        return sorted(files, key=lambda f: f.filename.lower())
    if sort_key == "duration":
        return sorted(files, key=lambda f: f.duration_sec or 0.0, reverse=True)
    if sort_key == "size":
        return sorted(files, key=lambda f: f.size_bytes or 0, reverse=True)
    return list(files)


def _sort_entries(
    entries: list[TranscriptionEntry],
    sort_key: str,
) -> list[TranscriptionEntry]:
    """Return a new list sorted by *sort_key*."""
    if sort_key == "date":
        return sorted(
            entries,
            key=lambda e: e.created_at or _EPOCH,
            reverse=True,
        )
    if sort_key == "name":
        return sorted(entries, key=lambda e: e.name.lower())
    if sort_key == "duration":
        return sorted(
            entries,
            key=lambda e: e.duration_sec or 0.0,
            reverse=True,
        )
    if sort_key == "language":
        # Known languages first (A→Z), entries with no language last
        return sorted(
            entries,
            key=lambda e: (not e.language, (e.language or "").upper()),
        )
    return list(entries)


def _group_label(entry: TranscriptionEntry, group_key: str) -> str:
    """Return the group label for *entry* under *group_key*."""
    if group_key == "month":
        return entry.created_at.strftime("%Y-%m") if entry.created_at else "—"
    if group_key == "language":
        return (entry.language or "—").upper()
    return ""


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

class Sidebar(QFrame):
    """Left sidebar panel: GlobalSearchBar → [DIRECTORY | LIBRARY] tab bar → content.

    DIRECTORY tab: directory path + BROWSE + LibraryStats + UNKNOWN FILES list.
    LIBRARY tab:   sort/group controls + LIBRARY entry list (formerly NAMED FILES).

    Selecting a file auto-switches to the DIRECTORY tab; selecting an entry
    auto-switches to the LIBRARY tab so the card is always visible.

    New signals (W2-C additive):
        search_result_chosen(object):        WavFile | TranscriptionEntry; emitted
                                             alongside file_selected / entry_selected
                                             so Wave 3 can jump to and highlight the
                                             chosen item when a search is active.
        batch_transcribe_requested(list):    list[WavFile]; emitted when the user
                                             clicks TRANSCRIBE in the
                                             multi-select strip.

    Existing signals (preserved):
        directory_browse_requested()
        file_selected(WavFile)
        entry_selected(TranscriptionEntry)
        entry_renamed(int, str)

    New methods (W2-C):
        set_store(store)   — call once at app launch with the EntryStore instance.

    Existing methods (preserved):
        set_directory(path)
        set_files(files, entries_by_filename)
        set_entries(entries)
        set_selected_file(filename)
        set_selected_entry(entry_id)
    """

    # ── Original signals ──────────────────────────────────────────────
    directory_browse_requested = Signal()
    file_selected = Signal(object)      # WavFile
    entry_selected = Signal(object)     # TranscriptionEntry
    entry_renamed = Signal(int, str)    # entry id, new name

    # ── New signals (W2-C) ────────────────────────────────────────────
    search_result_chosen = Signal(object)   # WavFile | TranscriptionEntry
    batch_transcribe_requested = Signal(list)  # list[WavFile]

    # ── Library multi-select signals (File-Management patch) ──────────
    batch_re_transcribe_requested = Signal(list)  # list[TranscriptionEntry]

    _SIDEBAR_WIDTH = 280
    _SIDEBAR_MIN_WIDTH = 220
    _SIDEBAR_MAX_WIDTH = 520

    # Tab indices
    _TAB_DIRECTORY = 0
    _TAB_LIBRARY = 1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setMinimumWidth(self._SIDEBAR_MIN_WIDTH)
        self.setMaximumWidth(self._SIDEBAR_MAX_WIDTH)
        self.resize(self._SIDEBAR_WIDTH, self.height())
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        # ── State ─────────────────────────────────────────────────────
        # Dict maps filename → _SelectableFileCard
        self._file_cards: dict[str, _SelectableFileCard] = {}
        # Dict maps entry id → _SelectableEntryCard
        self._entry_cards: dict[int, _SelectableEntryCard] = {}

        self._selected_file: str | None = None
        self._selected_entry: int | None = None

        # Full unsorted/unfiltered entry list (kept for rebuild on sort/group change)
        self._all_entries: list[TranscriptionEntry] = []

        # Full raw file list (all wavs, including already-named ones)
        self._all_files_raw: list[WavFile] = []
        # Map from filename → entry id (used to filter unknown files)
        self._entries_by_filename: dict[str, int] = {}

        # Store reference (set via set_store); used for LibraryStats refresh
        self._store: EntryStore | None = None

        # Search state
        self._search_query: str = ""

        # Sort / group state — library entries
        self._current_sort: str = "date"
        self._current_group: str = "none"

        # Tag cache — populated by refresh_tag_options(); used by
        # _rebuild_entries_list() for tag-based filter modes.
        self._all_tags: list[Tag] = []
        self._all_groups: list[TagGroup] = []
        self._tags_by_id: dict[int, Tag] = {}
        self._groups_by_id: dict[int, TagGroup] = {}

        # Global content-search state — populated by apply_content_search().
        # Independent from the sidebar's GlobalSearchBar (which does a
        # live name-only filter); this is the result-set cache for the
        # File → Search dialog's transcript-text search.
        self._content_search_query: str = ""
        self._content_search_ids: set[int] = set()

        # Sort state — directory files
        self._dir_sort: str = "name"

        # Checked filenames for multi-select (DIRECTORY tab)
        self._checked_files: set[str] = set()
        # Checked entry ids for library multi-select (LIBRARY tab)
        self._checked_entries: set[int] = set()

        # Active tab index (0=DIRECTORY, 1=LIBRARY)
        self._active_tab: int = self._TAB_DIRECTORY

        self._build_ui()

    # ------------------------------------------------------------------
    # Public API — new (W2-C)
    # ------------------------------------------------------------------

    def set_store(self, store: "EntryStore") -> None:
        """Register the EntryStore instance.  Call once at app launch.

        The sidebar uses this to keep the LibraryStats badge current AND
        to populate the LIBRARY group dropdown with tag-based filters.
        Call before any set_entries() call so the first refresh sees a
        valid store.
        """
        self._store = store
        # Seed the group dropdown immediately so a fresh launch already
        # offers MONTH / LANGUAGE / TAGS entries (the latter empty until
        # the user adds some).
        self.refresh_tag_options()

    def refresh_tag_options(self) -> None:
        """Rebuild the LIBRARY group dropdown from the current tag set.

        The dropdown carries three classes of options:

            NONE / MONTH / LANGUAGE     — built-in grouping modes
            tag:<id>                    — filter by a single tag
            taggroup:<id>               — filter by any tag in a group

        Headers (``__hdr__*`` keys) are inserted as disabled separators
        so users can visually distinguish the three sections.
        """
        if self._store is None:
            return
        try:
            tags = self._store.list_tags()
            groups = self._store.list_groups()
        except Exception:  # noqa: BLE001
            return

        # Cache for use during rebuilds (chip rendering on entries, etc.)
        self._all_tags = tags
        self._all_groups = groups
        self._groups_by_id = {g.id: g for g in groups if g.id is not None}
        self._tags_by_id = {t.id: t for t in tags if t.id is not None}

        opts: list[tuple[str, str]] = list(LIBRARY_GROUP_OPTIONS)

        # ── Global content-search result section ───────────────────
        # When the user runs File → Search and the search produced a
        # query (even if zero matches), surface the result-set as a
        # selectable option so they can come back to it without
        # re-running the search.  Label includes the query + hit count.
        if self._content_search_query:
            opts.append(("__hdr__search", "── SEARCH ──"))
            n = len(self._content_search_ids)
            label = f'SEARCH: "{self._content_search_query}" ({n})'
            opts.append(("search:current", label))

        # ── Tag groups section ──────────────────────────────────────
        if groups:
            opts.append(("__hdr__groups", "── TAG GROUPS ──"))
            for g in groups:
                if g.id is None:
                    continue
                opts.append((f"taggroup:{g.id}", g.name.upper()))

        # ── Individual tags section ─────────────────────────────────
        if tags:
            opts.append(("__hdr__tags", "── TAGS ──"))
            for t in tags:
                if t.id is None:
                    continue
                # Show "#name (group)" for grouped tags so the dropdown
                # still reads clearly without forcing the user to expand
                # a separate panel.
                if t.group_id and t.group_id in self._groups_by_id:
                    label = f"#{t.name}  ·  {self._groups_by_id[t.group_id].name}"
                else:
                    label = f"#{t.name}"
                opts.append((f"tag:{t.id}", label))

        self._sidebar_controls.set_group_options(opts)

    # ------------------------------------------------------------------
    # Public API — original (preserved)
    # ------------------------------------------------------------------

    def set_directory(self, path: Path | None) -> None:
        """Update the path label in the DIRECTORY section."""
        if path is None:
            self._dir_label.setText("—")
        else:
            self._dir_label.setText(_elide_path(str(path), max_chars=28))
            self._dir_label.setToolTip(str(path))

    def set_files(
        self,
        files: list[WavFile],
        entries_by_filename: dict[str, int],
    ) -> None:
        """Repopulate the UNKNOWN FILES section.

        Only files that do NOT have an existing entry are shown here.
        Files present in *entries_by_filename* are already named and appear
        in the LIBRARY tab.

        Args:
            files: All WavFiles in the directory (will be filtered).
            entries_by_filename: Maps filename → entry id; used to exclude
                already-named files from the UNKNOWN list.
        """
        # Store the full raw list and the entry map for rebuilds
        self._all_files_raw = list(files)
        self._entries_by_filename = dict(entries_by_filename)

        # Reset multi-select state on a full directory change
        self._checked_files.clear()
        self._checked_entries.clear()

        # Refresh the directory stats badge with ALL wav files in the directory
        self._dir_stats.refresh(files)

        # Rebuild the visible (unknown-only) file card list
        self._rebuild_files_list()

    def set_entries(self, entries: list[TranscriptionEntry]) -> None:
        """Repopulate the LIBRARY section.

        Stores the full list and rebuilds with current sort/group/filter.
        Also refreshes the LibraryStats badge if a store has been set via
        set_store().
        """
        self._all_entries = list(entries)
        self._rebuild_entries_list()

        if self._store is not None:
            self._library_stats.refresh(self._store)

    # ------------------------------------------------------------------
    # Public API — directory file rebuild
    # ------------------------------------------------------------------

    def _rebuild_files_list(self) -> None:
        """Clear and re-populate _files_layout with current sort/filter.

        Uses ``_all_files_raw`` and ``_entries_by_filename`` (stored in
        ``set_files``).  Preserves ``_checked_files`` across rebuilds so
        that toggling the sort order doesn't reset the selection.
        """
        _clear_layout(self._files_layout)
        self._file_cards.clear()

        # 1. Exclude files that already have entries
        unknown = [
            wav for wav in self._all_files_raw
            if wav.filename not in self._entries_by_filename
        ]

        # 2. Sort
        unknown = _sort_files(unknown, self._dir_sort)

        # 3. Apply search filter
        q = self._search_query.strip().lower()

        for wav in unknown:
            if q and q not in wav.filename.lower():
                continue
            card = _SelectableFileCard(wav, False, self)
            card.set_selectable(True)
            card.clicked.connect(self._on_file_card_clicked(card))
            card.toggled.connect(self._on_file_card_toggled(card))
            # Restore checked state if it was set before this rebuild
            if wav.filename in self._checked_files:
                card.set_checked(True)
            self._file_cards[wav.filename] = card
            self._files_layout.addWidget(card)

        self._files_layout.addStretch(1)
        self._files_header.set_count(len(self._file_cards))
        self._update_selection_strip()

        # Restore previous selection highlight
        if self._selected_file and self._selected_file in self._file_cards:
            self._file_cards[self._selected_file].selected = True

    def set_selected_file(self, filename: str | None) -> None:
        """Highlight the FileCard for *filename*; deselect all other items.

        Automatically switches to the DIRECTORY tab so the card is visible.
        """
        self._selected_file = filename
        for fname, card in self._file_cards.items():
            card.selected = fname == filename
        # Mutual exclusion
        self._selected_entry = None
        for card in self._entry_cards.values():
            card.selected = False
        # Bring the DIRECTORY tab forward so the highlighted card is visible.
        if filename is not None:
            self._switch_tab(self._TAB_DIRECTORY)

    def set_selected_entry(self, entry_id: int | None) -> None:
        """Highlight the EntryCard for *entry_id*; deselect all other items.

        Automatically switches to the LIBRARY tab so the card is visible.
        """
        self._selected_entry = entry_id
        for eid, card in self._entry_cards.items():
            card.selected = eid == entry_id
        # Mutual exclusion
        self._selected_file = None
        for card in self._file_cards.values():
            card.selected = False
        # Bring the LIBRARY tab forward so the highlighted card is visible.
        if entry_id is not None:
            self._switch_tab(self._TAB_LIBRARY)

    # ------------------------------------------------------------------
    # Internal — UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── GlobalSearchBar (always visible above the tab bar) ─────────
        self._search_bar = GlobalSearchBar(self)
        self._search_bar.query_changed.connect(self._on_search_query_changed)
        self._search_bar.cleared.connect(lambda: self._on_search_query_changed(""))
        root.addWidget(self._search_bar)

        # ── Tab bar ────────────────────────────────────────────────────
        tab_bar = QWidget(self)
        tab_bar.setObjectName("SidebarTabBar")
        tab_bar.setStyleSheet(_TAB_BAR_QSS)
        tab_bar_layout = QHBoxLayout(tab_bar)
        tab_bar_layout.setContentsMargins(0, 0, 0, 0)
        tab_bar_layout.setSpacing(0)

        self._tab_dir_btn = QPushButton("DIRECTORY", tab_bar)
        self._tab_dir_btn.setStyleSheet(_TAB_BTN_QSS)
        self._tab_dir_btn.setProperty("active", True)
        self._tab_dir_btn.clicked.connect(
            lambda: self._switch_tab(self._TAB_DIRECTORY)
        )

        self._tab_lib_btn = QPushButton("LIBRARY", tab_bar)
        self._tab_lib_btn.setStyleSheet(_TAB_BTN_QSS)
        self._tab_lib_btn.setProperty("active", False)
        self._tab_lib_btn.clicked.connect(
            lambda: self._switch_tab(self._TAB_LIBRARY)
        )

        tab_bar_layout.addWidget(self._tab_dir_btn)
        tab_bar_layout.addWidget(self._tab_lib_btn)
        tab_bar_layout.addStretch(1)
        root.addWidget(tab_bar)

        # ── Stacked content pages ──────────────────────────────────────
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._build_directory_page())   # index 0
        self._stack.addWidget(self._build_library_page())     # index 1
        root.addWidget(self._stack, stretch=1)

    # ------------------------------------------------------------------
    # Internal — page builders (called once from _build_ui)
    # ------------------------------------------------------------------

    def _build_directory_page(self) -> QWidget:
        """Build the DIRECTORY tab page.

        Layout (top → bottom):
          DIRECTORY header
          dir path label + BROWSE button
          DirectoryStats badge         ← new: file totals for this tab
          sort · group cycler strip    ← new: sleek inline sort for files
          ── separator ──
          UNKNOWN FILES (n) header
          scrollable file cards
          multi-select strip
        """
        page = QWidget()
        page.setObjectName("DirectoryPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── Directory info section ─────────────────────────────────────
        dir_widget = QWidget(page)
        dir_widget.setObjectName("DirectorySection")
        dir_layout = QVBoxLayout(dir_widget)
        dir_layout.setContentsMargins(0, 0, 0, 0)
        dir_layout.setSpacing(0)

        self._dir_header = SectionHeader("DIRECTORY", parent=dir_widget)
        dir_layout.addWidget(self._dir_header)

        dir_inner = QWidget(dir_widget)
        dir_inner_layout = QVBoxLayout(dir_inner)
        dir_inner_layout.setContentsMargins(16, 4, 16, 8)
        dir_inner_layout.setSpacing(6)

        self._dir_label = QLabel("—", dir_inner)
        self._dir_label.setProperty("class", "DirPathLabel")
        self._dir_label.setWordWrap(False)
        self._dir_label.setTextFormat(Qt.TextFormat.PlainText)

        self._browse_btn = QPushButton("BROWSE", dir_inner)
        self._browse_btn.setObjectName("BrowseButton")
        self._browse_btn.clicked.connect(self.directory_browse_requested)

        # DirectoryStats badge — shows totals for all wav files in the dir
        self._dir_stats = DirectoryStats(dir_inner)

        dir_inner_layout.addWidget(self._dir_label)
        dir_inner_layout.addWidget(self._browse_btn)
        dir_inner_layout.addWidget(self._dir_stats)
        dir_layout.addWidget(dir_inner)

        # Sort / group cycler strip for the directory (files)
        self._dir_controls = SidebarControls(
            sort_options=DIRECTORY_SORT_OPTIONS,
            group_options=DIRECTORY_GROUP_OPTIONS,
            parent=dir_widget,
        )
        self._dir_controls.sort_changed.connect(self._on_dir_sort_changed)
        dir_layout.addWidget(self._dir_controls)

        sep = _make_separator(dir_widget)
        dir_layout.addWidget(sep)

        layout.addWidget(dir_widget)

        # ── UNKNOWN FILES section ──────────────────────────────────────
        files_section = QWidget(page)
        files_section.setObjectName("FilesSection")
        files_section_layout = QVBoxLayout(files_section)
        files_section_layout.setContentsMargins(0, 0, 0, 0)
        files_section_layout.setSpacing(0)

        self._files_header = SectionHeader(
            "UNKNOWN FILES", count=0, parent=files_section
        )
        files_section_layout.addWidget(self._files_header)

        files_scroll = QScrollArea(files_section)
        files_scroll.setObjectName("FilesScroll")
        files_scroll.setWidgetResizable(True)
        files_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        files_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        files_scroll.setFrameShape(QFrame.Shape.NoFrame)

        files_container = QWidget()
        files_container.setObjectName("FilesContainer")
        self._files_layout = QVBoxLayout(files_container)
        self._files_layout.setContentsMargins(0, 0, 0, 0)
        self._files_layout.setSpacing(0)
        self._files_layout.addStretch(1)

        files_scroll.setWidget(files_container)
        files_section_layout.addWidget(files_scroll, stretch=1)

        # Multi-select action strip — at the bottom of the UNKNOWN FILES section
        self._selection_strip = _SelectionStrip(files_section)
        self._selection_strip.select_all_clicked.connect(self._on_select_all)
        self._selection_strip.clear_clicked.connect(self._on_clear_selection)
        self._selection_strip.transcribe_clicked.connect(
            self._on_transcribe_selected
        )
        files_section_layout.addWidget(self._selection_strip)

        layout.addWidget(files_section, stretch=1)
        return page

    def _build_library_page(self) -> QWidget:
        """Build the LIBRARY tab page.

        Layout (top → bottom) — mirrors the DIRECTORY page structure:
          LIBRARY (n) header
          LibraryStats badge           ← moved here from DIRECTORY page
          sort · group cycler strip    ← same widget type, entry options
          scrollable entry cards
          multi-select strip
        """
        page = QWidget()
        page.setObjectName("LibraryPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── LIBRARY section ────────────────────────────────────────────
        library_section = QWidget(page)
        library_section.setObjectName("LibrarySection")
        library_section_layout = QVBoxLayout(library_section)
        library_section_layout.setContentsMargins(0, 0, 0, 0)
        library_section_layout.setSpacing(0)

        self._entries_header = SectionHeader(
            "LIBRARY", count=0, parent=library_section
        )
        library_section_layout.addWidget(self._entries_header)

        # LibraryStats badge — entry totals for this tab (was on directory page)
        lib_stats_wrapper = QWidget(library_section)
        lib_stats_inner = QVBoxLayout(lib_stats_wrapper)
        lib_stats_inner.setContentsMargins(16, 6, 16, 0)
        lib_stats_inner.setSpacing(0)
        self._library_stats = LibraryStats(lib_stats_wrapper)
        lib_stats_inner.addWidget(self._library_stats)
        library_section_layout.addWidget(lib_stats_wrapper)

        # Sort + group cycler strip for the library (entries).
        # The group selector is rendered as a popup dropdown (not a cycler)
        # so it can carry a dynamically-growing list of tag-based filter
        # options without forcing the user to click-cycle through every
        # tag in their library.  See tagging-system patch notes.
        self._sidebar_controls = SidebarControls(
            parent=library_section,
            group_as_dropdown=True,
        )
        self._sidebar_controls.sort_changed.connect(self._on_sort_changed)
        self._sidebar_controls.group_changed.connect(self._on_group_changed)
        library_section_layout.addWidget(self._sidebar_controls)

        entries_scroll = QScrollArea(library_section)
        entries_scroll.setObjectName("EntriesScroll")
        entries_scroll.setWidgetResizable(True)
        entries_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        entries_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        entries_scroll.setFrameShape(QFrame.Shape.NoFrame)

        entries_container = QWidget()
        entries_container.setObjectName("EntriesContainer")
        self._entries_layout = QVBoxLayout(entries_container)
        self._entries_layout.setContentsMargins(0, 0, 0, 0)
        self._entries_layout.setSpacing(0)
        self._entries_layout.addStretch(1)

        entries_scroll.setWidget(entries_container)
        library_section_layout.addWidget(entries_scroll, stretch=1)

        # Library multi-select action strip — at the bottom of the LIBRARY section
        self._library_strip = _LibrarySelectionStrip(library_section)
        self._library_strip.select_all_clicked.connect(self._on_library_select_all)
        self._library_strip.clear_clicked.connect(self._on_library_clear_selection)
        self._library_strip.re_transcribe_clicked.connect(
            self._on_library_re_transcribe_selected
        )
        library_section_layout.addWidget(self._library_strip)

        layout.addWidget(library_section, stretch=1)
        return page

    # ------------------------------------------------------------------
    # Internal — tab switching
    # ------------------------------------------------------------------

    def _switch_tab(self, index: int) -> None:
        """Switch to the tab identified by *index* (0=DIRECTORY, 1=LIBRARY).

        Updates the tab button active properties and forces QSS re-evaluation
        so the underline indicator repaints immediately.
        """
        self._active_tab = index
        self._stack.setCurrentIndex(index)
        for btn, is_active in (
            (self._tab_dir_btn, index == self._TAB_DIRECTORY),
            (self._tab_lib_btn, index == self._TAB_LIBRARY),
        ):
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()

    # ------------------------------------------------------------------
    # Internal — entries list rebuild (sort + group + filter)
    # ------------------------------------------------------------------

    def _rebuild_entries_list(self) -> None:
        """Clear and re-populate _entries_layout with current sort/group/filter.

        Checked entry state (self._checked_entries) is preserved across rebuilds
        so that toggling sort/group does not accidentally lose the user's selection.

        The "group" selector carries dual semantics:

        * built-in keys (``none`` / ``month`` / ``language``) just group;
        * ``tag:<id>`` filters the list down to entries carrying that tag;
        * ``taggroup:<id>`` filters down to entries carrying any tag in that group.
        """
        _clear_layout(self._entries_layout)
        self._entry_cards.clear()

        # 1. Apply search filter
        q = self._search_query.strip().lower()
        visible = [
            e for e in self._all_entries
            if not q
            or q in e.name.lower()
            or q in e.source_filename.lower()
        ]

        # 1b. Apply tag- or search-based filter if the group key carries one.
        group = self._current_group
        if (
            group.startswith("tag:")
            or group.startswith("taggroup:")
            or group == "search:current"
        ):
            allowed_ids = self._allowed_entry_ids_for_filter(group)
            if allowed_ids is not None:
                visible = [e for e in visible if e.id in allowed_ids]

        # 2. Sort
        visible = _sort_entries(visible, self._current_sort)

        # 3. Render with optional built-in grouping (filter modes render flat)
        if (
            group == "none"
            or group.startswith("tag:")
            or group.startswith("taggroup:")
            or group == "search:current"
        ):
            for entry in visible:
                self._add_entry_card(entry)
        else:
            current_label: str | None = None
            for entry in visible:
                label = _group_label(entry, group)
                if label != current_label:
                    current_label = label
                    self._entries_layout.addWidget(_GroupHeader(label))
                self._add_entry_card(entry)

        self._entries_layout.addStretch(1)
        self._entries_header.set_count(len(visible))

        # Restore selection highlight
        if (
            self._selected_entry is not None
            and self._selected_entry in self._entry_cards
        ):
            self._entry_cards[self._selected_entry].selected = True

        # Update library selection strip count (checked entries may have changed
        # visibility due to search filter; strip should reflect visible count).
        self._update_library_strip()

    def _add_entry_card(self, entry: TranscriptionEntry) -> None:
        """Create and register a _SelectableEntryCard for *entry*."""
        if entry.id is None:
            return
        card = _SelectableEntryCard(entry, self)
        card.set_selectable(True)  # checkboxes always shown in library
        card.clicked.connect(self._on_entry_card_clicked(card))
        card.renamed.connect(self._on_entry_renamed(card))
        card.toggled.connect(self._on_entry_card_toggled(card))
        # Restore checked state if this entry was checked before a rebuild
        if entry.id in self._checked_entries:
            card.set_checked(True)
        self._entry_cards[entry.id] = card
        self._entries_layout.addWidget(card)

    # ------------------------------------------------------------------
    # Internal — search filter
    # ------------------------------------------------------------------

    def _on_search_query_changed(self, query: str) -> None:
        """React to GlobalSearchBar input — filter both sections."""
        self._search_query = query
        # Rebuild both lists; each applies the query internally
        self._rebuild_files_list()
        self._rebuild_entries_list()

    # ------------------------------------------------------------------
    # Internal — sort / group handlers (library)
    # ------------------------------------------------------------------

    def _on_sort_changed(self, key: str) -> None:
        self._current_sort = key
        self._rebuild_entries_list()

    def _on_group_changed(self, key: str) -> None:
        # Headers (__hdr__*) are non-selectable, but be defensive in case
        # one ever leaks through (e.g. via set_group).
        if key.startswith("__hdr__"):
            return
        self._current_group = key
        self._rebuild_entries_list()

    def _allowed_entry_ids_for_filter(self, group_key: str) -> set[int] | None:
        """Resolve a filter key to a concrete set of entry ids.

        Supported keys:
            ``tag:<id>``        — entries carrying that tag
            ``taggroup:<id>``   — entries carrying any tag in that group
            ``search:current``  — entries matching the most recent
                                  File → Search content query

        Returns ``None`` when the store is unavailable or the key is
        malformed — callers treat ``None`` as "no filter".  Returns an
        empty set when the filter is valid but matches no entries.
        """
        if group_key == "search:current":
            # The set was pre-computed by the controller and handed to
            # apply_content_search() — we just return the cache.  Returns
            # an empty set (not None) when the user's query had zero
            # hits, so the list correctly renders as empty rather than
            # falling through to "no filter".
            return set(self._content_search_ids)

        if self._store is None:
            return None
        try:
            if group_key.startswith("tag:"):
                tag_id = int(group_key.split(":", 1)[1])
                return set(self._store.list_entry_ids_for_tag(tag_id))
            if group_key.startswith("taggroup:"):
                grp_id = int(group_key.split(":", 1)[1])
                return set(self._store.list_entry_ids_for_group(grp_id))
        except (ValueError, IndexError, Exception):  # noqa: BLE001
            return None
        return None

    # ------------------------------------------------------------------
    # Public API — global content search (File → Search wiring)
    # ------------------------------------------------------------------

    def apply_content_search(
        self, query: str, matching_ids: set[int] | list[int]
    ) -> None:
        """Install a global-search result set and switch the view to it.

        Called by the controller after the SearchDialog emits
        ``search_submitted``.  Caches the result set, re-paints the
        group dropdown so the SEARCH option becomes visible, sets the
        dropdown selection to ``search:current``, and rebuilds the
        entries list.  Also auto-switches to the LIBRARY tab so the
        user immediately sees the filtered results.

        Args:
            query:         The user's exact search phrase (used as the
                           dropdown label).  Empty / whitespace strings
                           clear the active search.
            matching_ids:  Entry ids whose transcripts matched.  Iterable
                           of ints (list or set both fine).
        """
        clean = (query or "").strip()
        if not clean:
            self.clear_content_search()
            return

        self._content_search_query = clean
        self._content_search_ids = set(matching_ids)

        # Rebuild the dropdown so the SEARCH section / option appears,
        # then move the selection onto it.  set_group does NOT emit
        # group_changed (by design), so we set our own state field and
        # rebuild the list directly.
        self.refresh_tag_options()
        self._sidebar_controls.set_group("search:current")
        self._current_group = "search:current"
        self._rebuild_entries_list()

        # Surface the LIBRARY tab so the user immediately sees the
        # filtered entry list rather than staring at the DIRECTORY tab.
        self._switch_tab(self._TAB_LIBRARY)

    def clear_content_search(self) -> None:
        """Drop any active content-search filter and rebuild the dropdown."""
        if not self._content_search_query and not self._content_search_ids:
            return
        self._content_search_query = ""
        self._content_search_ids = set()
        # If the user was viewing search results, reset the dropdown to
        # NONE so the library re-expands to the full list.
        if self._current_group == "search:current":
            self._current_group = "none"
            self._sidebar_controls.set_group("none")
        self.refresh_tag_options()
        self._rebuild_entries_list()

    # ------------------------------------------------------------------
    # Internal — sort handler (directory)
    # ------------------------------------------------------------------

    def _on_dir_sort_changed(self, key: str) -> None:
        self._dir_sort = key
        self._rebuild_files_list()

    # ------------------------------------------------------------------
    # Internal — multi-select (checkboxes)
    # ------------------------------------------------------------------

    def _on_file_card_toggled(self, card: _SelectableFileCard):
        """Closure: track checkbox state changes for *card*."""
        def _handler(checked: bool) -> None:
            fname = card.wav().filename
            if checked:
                self._checked_files.add(fname)
            else:
                self._checked_files.discard(fname)
            self._update_selection_strip()
        return _handler

    def _update_selection_strip(self) -> None:
        """Recount visible checked cards and update the strip visibility."""
        n = sum(
            1
            for fname in self._checked_files
            if fname in self._file_cards and self._file_cards[fname].isVisible()
        )
        self._selection_strip.set_count(n)

    def _on_select_all(self) -> None:
        """Check every visible (non-filtered) file card."""
        for fname, card in self._file_cards.items():
            if card.isVisible():
                card.set_checked(True)
                self._checked_files.add(fname)
        self._update_selection_strip()

    def _on_clear_selection(self) -> None:
        """Uncheck all file cards and clear the tracked set."""
        for card in self._file_cards.values():
            card.set_checked(False)
        self._checked_files.clear()
        self._update_selection_strip()

    def _on_transcribe_selected(self) -> None:
        """Emit batch_transcribe_requested for all checked visible files."""
        wavs = [
            self._file_cards[fname].wav()
            for fname in self._checked_files
            if fname in self._file_cards and self._file_cards[fname].isVisible()
        ]
        if wavs:
            self.batch_transcribe_requested.emit(wavs)

    # ------------------------------------------------------------------
    # Internal — library multi-select (entry checkboxes)
    # ------------------------------------------------------------------

    def _on_entry_card_toggled(self, card: _SelectableEntryCard):
        """Closure: track checkbox state changes for a library *card*."""
        def _handler(checked: bool) -> None:
            eid = card.entry().id
            if eid is None:
                return
            if checked:
                self._checked_entries.add(eid)
            else:
                self._checked_entries.discard(eid)
            self._update_library_strip()
        return _handler

    def _update_library_strip(self) -> None:
        """Recount visible checked entry cards and update the strip visibility."""
        n = sum(
            1
            for eid in self._checked_entries
            if eid in self._entry_cards and self._entry_cards[eid].isVisible()
        )
        self._library_strip.set_count(n)

    def _on_library_select_all(self) -> None:
        """Check every visible (non-filtered) entry card."""
        for eid, card in self._entry_cards.items():
            if card.isVisible():
                card.set_checked(True)
                self._checked_entries.add(eid)
        self._update_library_strip()

    def _on_library_clear_selection(self) -> None:
        """Uncheck all entry cards and clear the tracked set."""
        for card in self._entry_cards.values():
            card.set_checked(False)
        self._checked_entries.clear()
        self._update_library_strip()

    def _on_library_re_transcribe_selected(self) -> None:
        """Emit batch_re_transcribe_requested for all checked visible entries."""
        entries = [
            self._entry_cards[eid].entry()
            for eid in self._checked_entries
            if eid in self._entry_cards and self._entry_cards[eid].isVisible()
        ]
        if entries:
            self.batch_re_transcribe_requested.emit(entries)

    # ------------------------------------------------------------------
    # Internal — card click handlers (closures preserve card identity)
    # ------------------------------------------------------------------

    def _on_file_card_clicked(self, card: _SelectableFileCard):
        def _handler() -> None:
            wav = card.wav()
            self.set_selected_file(wav.filename)
            self.file_selected.emit(wav)
            self.search_result_chosen.emit(wav)
        return _handler

    def _on_entry_card_clicked(self, card: _SelectableEntryCard):
        def _handler() -> None:
            entry = card.entry()
            if entry.id is not None:
                self.set_selected_entry(entry.id)
            self.entry_selected.emit(entry)
            self.search_result_chosen.emit(entry)
        return _handler

    def _on_entry_renamed(self, card: _SelectableEntryCard):
        def _handler(new_name: str) -> None:
            entry = card.entry()
            if entry.id is not None:
                self.entry_renamed.emit(entry.id, new_name)
        return _handler


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_separator(parent: QWidget) -> QFrame:
    """Return a 1px BORDER horizontal separator line."""
    line = QFrame(parent)
    line.setFrameShape(QFrame.Shape.HLine)
    line.setProperty("class", "SidebarSeparator")
    return line


def _clear_layout(layout) -> None:  # noqa: ANN001
    """Remove all widgets from *layout* and destroy them."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)


def _elide_path(path_str: str, max_chars: int = 28) -> str:
    """Middle-elide a path string so it fits in *max_chars* characters."""
    if len(path_str) <= max_chars:
        return path_str
    half = (max_chars - 3) // 2
    return path_str[:half] + "…" + path_str[-(max_chars - half - 1):]


# ---------------------------------------------------------------------------
# __main__ harness — eyeball test with synthetic data
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from datetime import datetime as _dt
    from pathlib import Path as _Path

    from PySide6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QMainWindow,
        QWidget,
    )

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Load QSS
    _qss_path = _Path(__file__).parents[2] / "theme" / "style.qss"
    if _qss_path.exists():
        app.setStyleSheet(_qss_path.read_text())

    # Synthetic WavFile data
    fake_files = [
        WavFile(
            path=_Path(f"/recordings/recording_0{i}.wav"),
            duration_sec=42 + i * 17,
            size_bytes=int(4.1e6) + i * 500_000,
        )
        for i in range(1, 8)
    ]

    # Synthetic TranscriptionEntry data
    fake_entries = [
        TranscriptionEntry(
            id=1,
            name="Q4 Strategy Meeting",
            source_filename="recording_03.wav",
            source_dir="/recordings",
            transcript_path="transcripts/1.txt",
            duration_sec=763,
            language="en",
            model_size="base",
            word_count=1200,
            status="linked",
            created_at=_dt(2026, 5, 12, 10, 0),
            updated_at=_dt(2026, 5, 12, 10, 0),
        ),
        TranscriptionEntry(
            id=2,
            name="Daily Standup 05-12",
            source_filename="standup.wav",
            source_dir="/recordings",
            transcript_path="transcripts/2.txt",
            duration_sec=180,
            language="en",
            model_size="base",
            word_count=300,
            status="missing",
            created_at=_dt(2026, 5, 12, 9, 30),
            updated_at=_dt(2026, 5, 12, 9, 30),
        ),
        TranscriptionEntry(
            id=3,
            name="Design Review",
            source_filename="recording_01.wav",
            source_dir="/recordings",
            transcript_path="transcripts/3.txt",
            duration_sec=320,
            language="fr",
            model_size="small",
            word_count=650,
            status="modified",
            created_at=_dt(2026, 4, 28, 14, 0),
            updated_at=_dt(2026, 4, 28, 14, 0),
        ),
        TranscriptionEntry(
            id=4,
            name="Old Team Sync",
            source_filename="recording_04.wav",
            source_dir="/recordings",
            transcript_path="transcripts/4.txt",
            duration_sec=540,
            language=None,
            model_size="tiny",
            word_count=820,
            status="linked",
            created_at=_dt(2026, 3, 15, 11, 0),
            updated_at=_dt(2026, 3, 15, 11, 0),
        ),
    ]

    entries_by_filename = {e.source_filename: e.id for e in fake_entries if e.id}

    win = QMainWindow()
    win.setWindowTitle("Sidebar W2-C Harness")
    win.setMinimumSize(380, 700)

    central = QWidget()
    central.setStyleSheet(f"background-color: {palette.BG_DEEP};")
    h_layout = QHBoxLayout(central)
    h_layout.setContentsMargins(0, 0, 0, 0)
    h_layout.setSpacing(0)
    win.setCentralWidget(central)

    sidebar = Sidebar()
    sidebar.set_directory(_Path("/recordings/2026/05"))
    sidebar.set_files(fake_files, entries_by_filename)
    sidebar.set_entries(fake_entries)

    # Wire signals to stdout
    sidebar.directory_browse_requested.connect(lambda: print("BROWSE clicked"))
    sidebar.file_selected.connect(lambda w: print(f"file_selected: {w.filename}"))
    sidebar.entry_selected.connect(lambda e: print(f"entry_selected: {e.name}"))
    sidebar.entry_renamed.connect(lambda eid, n: print(f"entry_renamed: id={eid} name={n!r}"))
    sidebar.search_result_chosen.connect(
        lambda obj: print(
            f"search_result_chosen: {getattr(obj, 'filename', None) or getattr(obj, 'name', obj)}"
        )
    )
    sidebar.batch_transcribe_requested.connect(
        lambda wavs: print(f"batch_transcribe_requested: {[w.filename for w in wavs]}")
    )

    h_layout.addWidget(sidebar)

    filler = QWidget()
    filler.setStyleSheet(f"background-color: {palette.BG_DEEP};")
    h_layout.addWidget(filler, stretch=1)

    win.show()
    sys.exit(app.exec())

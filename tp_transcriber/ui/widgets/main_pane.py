"""MainPane — the right-hand content area of TP Transcriber.

Composes four sub-widgets in a vertical stack:

    HeaderBar        — name label / inline rename / meta pills
    WaveformWidget   — bar-graph amplitude envelope (inside AudioPlayerWidget)
    ActionBar        — TRANSCRIBE / RENAME buttons
    TranscriptView   — scrolling monospace transcript text

Exposes three display modes:

    show_empty()                              — "no selection" placeholder
    show_file(wav: WavFile)                   — a file with no entry yet
    show_entry(entry, transcript_text: str)   — a transcribed entry

Waveform peaks are computed in a background thread (``_WaveformLoader``)
to keep the UI responsive on large files.

All child signals are forwarded as MainPane signals.

New public API (W2-D additions)
--------------------------------
``open_local_search()``
    Shows the LocalSearchBar above the transcript and focuses it.
    Wave 3 should bind Ctrl+F to this method.

``close_local_search()``
    Hides the LocalSearchBar and returns focus to the transcript.

``seek_to_ms = Signal(int)``
    Forwarded from TranscriptView.seek_requested.  Wave 3 should connect
    this to AudioPlayer.seek — and ONLY seek, not auto-play.

``set_batch_status(text: str | None)``
    Show/hide the thin batch-status slot above the action bar.
    Pass None or "" to hide.  Pass a non-empty string to show.

TranscriptView search/seek interface contract (pending Wave 1-F)
-----------------------------------------------------------------
MainPane assumes the following methods and signals will be added to
TranscriptView.  Until they exist the connections degrade gracefully
(the search bar still opens / closes but find-in-text is a no-op):

    Methods:
        begin_search(query: str) -> None
        search_next() -> None
        search_prev() -> None
        end_search() -> None
        set_seek_mode(enabled: bool) -> None

    Signals:
        match_count_changed(current: int, total: int)
        seek_requested(ms: int)

----------------------------------------------------------------------
Run this file directly to open a demo window showing all three modes:

    python -m tp_transcriber.ui.widgets.main_pane
----------------------------------------------------------------------
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.models.tag import Tag, TagGroup
from tp_transcriber.services.audio_scanner import WavFile
from tp_transcriber.ui.theme import palette
from tp_transcriber.ui.widgets.action_bar import ActionBar
from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
from tp_transcriber.ui.widgets.header_bar import HeaderBar
from tp_transcriber.ui.widgets.search_bar import LocalSearchBar
from tp_transcriber.ui.widgets.tag_editor import TagEditor
from tp_transcriber.ui.widgets.transcript_view import TranscriptView
from tp_transcriber.ui.widgets.waveform_widget import WaveformWidget

# -----------------------------------------------------------------------
# Inline QSS for the new W2-D elements
# (avoids touching style.qss, which is owned by the integration pass)
# -----------------------------------------------------------------------

_TRANSCRIPT_HDR_QSS = f"""
QWidget#TranscriptHeader {{
    background-color: {palette.BG_SURFACE};
    border-bottom: 1px solid {palette.BORDER};
}}
"""

_TRANSCRIPT_HDR_LABEL_QSS = f"""
QLabel {{
    color: {palette.TEXT_MUTE};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 2px;
    padding: 0 12px;
    border: none;
    background: transparent;
}}
"""

_SEEK_TOGGLE_QSS = f"""
QPushButton {{
    background: transparent;
    color: {palette.TEXT_DIM};
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    font-size: 13px;
    padding: 0;
}}
QPushButton:hover {{
    color: {palette.ACCENT};
    border: 1px solid {palette.BORDER_HOT};
}}
QPushButton:checked {{
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
    background: transparent;
}}
QPushButton:checked:hover {{
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}
QPushButton:disabled {{
    color: {palette.TEXT_MUTE};
    border: 1px solid {palette.BORDER};
}}
"""

_BATCH_BAR_QSS = f"""
QLabel#BatchStatusBar {{
    background-color: {palette.BG_ELEVATED};
    color: {palette.TEXT_DIM};
    border: 1px solid {palette.BORDER};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    letter-spacing: 1px;
    padding: 0 12px;
    border-radius: 0;
}}
"""

_NOTES_HDR_QSS = f"""
QWidget#NotesHeader {{
    background-color: {palette.BG_SURFACE};
    border-top: 1px solid {palette.BORDER};
    border-bottom: 1px solid {palette.BORDER};
}}
"""

_NOTES_HDR_LABEL_QSS = f"""
QLabel {{
    color: {palette.TEXT_MUTE};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 2px;
    padding: 0 12px;
    border: none;
    background: transparent;
}}
"""

_NOTES_EDIT_QSS = f"""
QTextEdit#NotesEdit {{
    background-color: {palette.BG_BASE if hasattr(palette, 'BG_BASE') else palette.BG_DEEP};
    color: {palette.TEXT};
    border: none;
    border-bottom: 1px solid {palette.BORDER};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    padding: 8px 12px;
    selection-background-color: {palette.ACCENT_DIM};
}}
QTextEdit#NotesEdit:focus {{
    border-bottom: 1px solid {palette.ACCENT};
}}
"""

_NOTES_SAVE_BTN_QSS = f"""
QPushButton#NotesSaveBtn {{
    background: transparent;
    color: {palette.TEXT_DIM};
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 1px;
    padding: 0 10px;
    min-height: 22px;
    max-height: 22px;
}}
QPushButton#NotesSaveBtn:hover {{
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}
QPushButton#NotesSaveBtn:disabled {{
    color: {palette.TEXT_MUTE};
    border: 1px solid {palette.BORDER};
}}
"""


# -----------------------------------------------------------------------
# Background waveform loader
# -----------------------------------------------------------------------

class _WaveformLoader(QThread):
    """Compute waveform peaks off the main thread."""

    peaks_ready = Signal(list)   # list[float]

    def __init__(self, wav_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._path = wav_path

    def run(self) -> None:
        from tp_transcriber.services.waveform import compute_peaks
        try:
            peaks = compute_peaks(self._path)
        except Exception:
            peaks = []
        self.peaks_ready.emit(peaks)


# -----------------------------------------------------------------------
# MainPane
# -----------------------------------------------------------------------

class MainPane(QWidget):
    """Vertical composition of HeaderBar, WaveformWidget, ActionBar, TranscriptView.

    W2-D additions: LocalSearchBar, seek-mode toggle, batch-status slot.
    """

    # Forwarded from HeaderBar
    rename_requested = Signal(str)
    # Forwarded from ActionBar
    transcribe_clicked = Signal()
    re_transcribe_clicked = Signal()
    rename_clicked = Signal()
    delete_clicked = Signal()
    add_file_clicked = Signal()
    stop_clicked = Signal()        # forwarded from ActionBar "transcribing" mode
    # Forwarded from AudioPlayerWidget
    playback_source_missing = Signal()
    playback_error = Signal(str)
    # Forwarded from TranscriptView
    edited_text = Signal(str)
    # W2-D: forwarded from TranscriptView.seek_requested (ms: int)
    # Wave 3 should connect this to AudioPlayer.seek — do NOT auto-play.
    seek_to_ms = Signal(int)
    # Notes panel: emitted when the user clicks SAVE in the notes section.
    # Payload is the full notes text.
    notes_saved = Signal(str)
    # Tagging: tag_added carries the raw text the user typed.  tag_removed
    # carries the tag's database id.  The controller resolves both into
    # store calls and then refreshes the chip row via set_tags().
    tag_added = Signal(str)
    tag_removed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MainPane")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        # ── Sub-widgets used by the entry page ────────────────────────────
        self._header = HeaderBar(self)
        self._tag_editor = TagEditor(self)
        self._player = AudioPlayerWidget(self)
        self._action_bar = ActionBar(self)
        self._transcript = TranscriptView(self)

        # ── Batch-status bar (thin slot above the action bar) ─────────────
        # Hidden until set_batch_status() is called with a non-empty string.
        self._batch_bar = QLabel("", self)
        self._batch_bar.setObjectName("BatchStatusBar")
        self._batch_bar.setFixedHeight(24)
        self._batch_bar.setStyleSheet(_BATCH_BAR_QSS)
        self._batch_bar.hide()

        # Top stack lives in its own container so the vertical splitter can
        # resize it as a unit against the transcript below.
        self._top_stack = QWidget(self)
        self._top_stack.setObjectName("MainPaneTopStack")
        top_layout = QVBoxLayout(self._top_stack)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)
        top_layout.addWidget(self._header)
        top_layout.addWidget(self._tag_editor)   # tag chips + add control
        top_layout.addWidget(self._player)
        top_layout.addWidget(self._batch_bar)    # W2-D: batch slot above action bar
        top_layout.addWidget(self._action_bar)

        # ── Transcript area (lower half of splitter) ─────────────────────
        # Wrapper so the thin header + search bar + TranscriptView stack
        # together as a single splitter child.
        self._transcript_area = QWidget(self)
        self._transcript_area.setObjectName("TranscriptArea")
        ta_layout = QVBoxLayout(self._transcript_area)
        ta_layout.setContentsMargins(0, 0, 0, 0)
        ta_layout.setSpacing(0)

        # Thin header row: section label on left, seek-mode toggle on right.
        self._transcript_hdr = QWidget(self._transcript_area)
        self._transcript_hdr.setObjectName("TranscriptHeader")
        self._transcript_hdr.setFixedHeight(28)
        self._transcript_hdr.setStyleSheet(_TRANSCRIPT_HDR_QSS)
        hdr_layout = QHBoxLayout(self._transcript_hdr)
        hdr_layout.setContentsMargins(0, 0, 4, 0)
        hdr_layout.setSpacing(4)

        _hdr_label = QLabel("TRANSCRIPT", self._transcript_hdr)
        _hdr_label.setStyleSheet(_TRANSCRIPT_HDR_LABEL_QSS)

        # ── Seek-mode toggle button ────────────────────────────────────────
        # When checked, TranscriptView switches into seek mode: clicking
        # a segment emits seek_requested(ms) instead of moving the cursor.
        # The button shows a "target" glyph; tooltip explains the mode.
        self._seek_toggle = QPushButton("⊙", self._transcript_hdr)
        self._seek_toggle.setObjectName("SeekToggleButton")
        self._seek_toggle.setCheckable(True)
        self._seek_toggle.setFixedSize(24, 24)
        self._seek_toggle.setToolTip(
            "Click-to-seek: click any segment to jump to that position in the audio"
        )
        self._seek_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._seek_toggle.setStyleSheet(_SEEK_TOGGLE_QSS)
        self._seek_toggle.toggled.connect(self._on_seek_toggle)

        hdr_layout.addWidget(_hdr_label)
        hdr_layout.addStretch(1)
        hdr_layout.addWidget(self._seek_toggle)

        # ── Local search bar ──────────────────────────────────────────────
        # Starts hidden.  open_local_search() shows and focuses it.
        # Positioned between the header row and the transcript so it appears
        # to "drop in" below the header when Ctrl+F is pressed.
        self._local_search = LocalSearchBar(self._transcript_area)

        # Stack: header → search bar (hidden) → transcript
        ta_layout.addWidget(self._transcript_hdr)
        ta_layout.addWidget(self._local_search)
        ta_layout.addWidget(self._transcript, stretch=1)

        # Wire LocalSearchBar ↔ TranscriptView.
        # The TranscriptView methods below are provided by Wave 1-F and
        # degrade gracefully (no-op) if not yet present.
        self._local_search.query_changed.connect(self._on_search_query_changed)
        self._local_search.next_clicked.connect(self._on_search_next)
        self._local_search.prev_clicked.connect(self._on_search_prev)
        self._local_search.closed.connect(self._on_search_closed)

        # Connect TranscriptView signals that Wave 1-F will add.
        # If they don't exist yet the try/except silently degrades.
        try:
            self._transcript.match_count_changed.connect(  # type: ignore[attr-defined]
                self._local_search.set_match_info
            )
        except AttributeError:
            pass  # TranscriptView.match_count_changed — pending Wave 1-F

        try:
            self._transcript.seek_requested.connect(self.seek_to_ms)  # type: ignore[attr-defined]
        except AttributeError:
            pass  # TranscriptView.seek_requested — pending Wave 1-F

        # Vertical splitter — the user can drag the boundary between the
        # waveform/header/action-bar stack and the transcript pane.
        self._splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._splitter.setObjectName("MainPaneSplitter")
        self._splitter.setHandleWidth(4)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.addWidget(self._top_stack)
        self._splitter.addWidget(self._transcript_area)   # W2-D: area, not bare view
        # Transcript gets the lion's share by default; both stretch on resize.
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([220, 480])

        # Wrap the splitter in a container so it can be a single
        # QStackedWidget page (the splitter alone can't be added because
        # QStackedWidget needs a QWidget child).
        self._entry_page = QWidget(self)
        entry_page_layout = QVBoxLayout(self._entry_page)
        entry_page_layout.setContentsMargins(0, 0, 0, 0)
        entry_page_layout.setSpacing(0)
        entry_page_layout.addWidget(self._splitter, stretch=1)

        # ── Notes panel — pinned below the splitter ──────────────────
        # A fixed-height section for per-entry freeform notes.
        # Persisted by the controller to {entry_id}.notes.txt.
        self._notes_panel = self._build_notes_panel()
        entry_page_layout.addWidget(self._notes_panel)

        # ── Placeholder page — shown when nothing is selected ────────────
        self._placeholder = QLabel(
            "// SELECT A FILE OR ENTRY FROM THE SIDEBAR", self
        )
        self._placeholder.setProperty("class", "EmptyPlaceholder")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        # ── Add-file page — shown when the selected wav has no entry ─────
        self._add_file_screen = _AddFileScreen(self)
        self._add_file_screen.add_file_clicked.connect(self.add_file_clicked)

        # ── Stack the three pages so exactly one is ever visible ─────────
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._placeholder)       # index 0
        self._stack.addWidget(self._add_file_screen)   # index 1
        self._stack.addWidget(self._entry_page)        # index 2

        layout.addWidget(self._stack, stretch=1)

        # Wire child signals up
        self._header.rename_requested.connect(self.rename_requested)
        # TagEditor → MainPane signal forwards (controller handles persist)
        self._tag_editor.tag_added.connect(self.tag_added)
        self._tag_editor.tag_removed.connect(self.tag_removed)
        self._action_bar.transcribe_clicked.connect(self.transcribe_clicked)
        self._action_bar.re_transcribe_clicked.connect(self.re_transcribe_clicked)
        self._action_bar.rename_clicked.connect(self.rename_clicked)
        self._action_bar.delete_clicked.connect(self.delete_clicked)
        self._action_bar.stop_clicked.connect(self.stop_clicked)
        self._player.source_missing.connect(self.playback_source_missing)
        self._player.playback_error.connect(self.playback_error)
        self._transcript.edited_text.connect(self.edited_text)
        # Notes panel save button → forward as MainPane.notes_saved
        self._notes_save_btn.clicked.connect(self._on_notes_save_clicked)
        # Karaoke highlight — playback position feeds the transcript view
        # so the active segment's background lights up and the moving
        # glow wave sweeps through the text in time with the audio.
        self._player.position_changed.connect(self._transcript.set_playhead_ms)

        # Waveform loader (lives across calls; replaced each time)
        self._loader: Optional[_WaveformLoader] = None

        self.show_empty()

    # ------------------------------------------------------------------
    # Public API — display modes
    # ------------------------------------------------------------------

    def show_empty(self) -> None:
        """Show the 'no selection' placeholder.

        Atomically tears down any in-flight waveform load, clears all
        entry widgets, and switches the stacked-widget to the placeholder
        page.  Safe to call from any other selection state.
        """
        self._player.clear()
        self._player.set_enabled_playback(False)
        self._action_bar.set_mode("empty")
        self._transcript.set_full_text("")
        self._local_search.close_bar()
        self._reset_seek_toggle()
        self.set_notes("")
        self._tag_editor.clear()
        self._transition(page=self._placeholder, load_path=None)

    def show_file(self, wav: WavFile) -> None:
        """Show the blank ADD FILE screen for a wav with no DB entry.

        Files that have not yet been named only ever see this minimal
        screen — a single neon ADD FILE button plus the source filename.
        Selecting any other file (named or unnamed) replaces this page.
        """
        self._player.clear()
        self._player.set_enabled_playback(False)
        self._action_bar.set_mode("empty")
        self._transcript.set_full_text("")
        self._local_search.close_bar()
        self._reset_seek_toggle()
        self.set_notes("")
        self._tag_editor.clear()

        self._add_file_screen.set_filename(wav.filename)
        self._transition(page=self._add_file_screen, load_path=None)

    def show_entry(
        self,
        entry: TranscriptionEntry,
        transcript_text: str,
        *,
        segments: Optional[list[dict]] = None,
    ) -> None:
        """Populate the pane with a fully-loaded TranscriptionEntry.

        Switches the stacked-widget to the entry page, displacing the
        placeholder or ADD FILE screen that was previously visible, and
        kicks off a background waveform load if the source wav exists.

        Args:
            entry: The DB row to display.
            transcript_text: The plain-text contents of the .txt sidecar.
            segments: Optional list of whisper segments (each with
                ``start``, ``end``, ``text``).  When provided, the
                transcript view loads from these and karaoke
                highlighting becomes available.  When ``None`` or empty,
                the transcript loads as plain text with no highlight.
        """
        self._header.set_name(entry.name)
        meta: dict = {}
        if entry.duration_sec is not None:
            meta["duration"] = _fmt_duration(entry.duration_sec)
        # Date pill — sourced from the DB's ``created_at`` if present.
        if entry.created_at is not None:
            try:
                meta["date"] = entry.created_at.strftime("%Y-%m-%d")
            except Exception:  # noqa: BLE001
                meta["date"] = str(entry.created_at)[:10]
        if entry.language:
            meta["language"] = str(entry.language).upper()
        if entry.model_size:
            meta["model_size"] = entry.model_size
        if entry.source_filename:
            meta["source_filename"] = entry.source_filename
        self._header.set_meta(meta)

        self._player.clear()
        self._player.set_duration_hint(entry.duration_sec)

        # Action-bar mode depends on entry status.  When the entry is
        # linked and has no saved transcript yet (the just-added-file
        # case), surface the first-time "TRANSCRIBE" button; otherwise
        # surface "RE-TRANSCRIBE" for an existing transcript.  An entry
        # is considered to "have a transcript" when *either* the segment
        # data or the plain-text body is non-empty — the plain-text
        # check covers entries imported before segment sidecars existed.
        if entry.status == "missing":
            self._action_bar.set_mode("missing")
        else:
            has_transcript = bool(segments) or bool((transcript_text or "").strip())
            self._action_bar.set_mode("entry", has_transcript=has_transcript)

        # Load transcript.  Prefer segment-timing data for karaoke.
        if segments:
            self._transcript.set_segments(segments)
        else:
            self._transcript.set_full_text(transcript_text)
        self._transcript.set_editable(False)

        # Close any open search from the previous entry and reset seek.
        self._local_search.close_bar()
        self._reset_seek_toggle()

        load_path: Optional[Path] = None
        source_present = False
        if entry.status != "missing":
            candidate = Path(entry.source_dir) / entry.source_filename
            if candidate.exists():
                load_path = candidate
                source_present = True

        if source_present and load_path is not None:
            self._player.set_enabled_playback(True)
            self._player.set_source(load_path)
        else:
            self._player.set_source(None)
            self._player.set_enabled_playback(False)

        self._transition(page=self._entry_page, load_path=load_path)

    # ------------------------------------------------------------------
    # Public API — W2-D additions
    # ------------------------------------------------------------------

    def open_local_search(self) -> None:
        """Open and focus the LocalSearchBar above the transcript.

        Wave 3 should bind Ctrl+F to this method.  If the entry page is
        not currently visible the call is a no-op so the shortcut does not
        fire on empty/file pages.
        """
        if self._stack.currentWidget() is not self._entry_page:
            return
        self._local_search.open_and_focus()

    def close_local_search(self) -> None:
        """Programmatically close the LocalSearchBar.

        Equivalent to the user pressing Escape inside the bar.
        """
        self._local_search.close_bar()

    def set_batch_status(self, text: str | None) -> None:
        """Show or hide the batch-progress notification slot.

        Args:
            text: The message to display (e.g. "Batch: 3 of 8 complete").
                  Pass ``None`` or ``""`` to hide the slot entirely.
        """
        if not text:
            self._batch_bar.setText("")
            self._batch_bar.hide()
        else:
            self._batch_bar.setText(text)
            self._batch_bar.show()

    def set_tags(
        self,
        tags: list[Tag],
        groups: list[TagGroup] | None = None,
    ) -> None:
        """Render the chip row for the currently-open entry.

        Called by the controller on entry open and after every tag mutation.
        Pass the FULL list (not a delta) — the editor replaces its row each call.
        """
        self._tag_editor.set_tags(tags, groups)

    def set_all_tags(self, tags: list[Tag]) -> None:
        """Refresh the autocomplete pool the TagEditor's inline input uses."""
        self._tag_editor.set_all_tags(tags)

    def set_notes(self, text: str) -> None:
        """Load notes text into the notes editor.

        Called by the controller whenever an entry is opened.  Blocks the
        ``textChanged`` signal to prevent a spurious "dirty" state on load.

        Args:
            text: The persisted notes string ('' for no notes yet).
        """
        self._notes_edit.blockSignals(True)
        self._notes_edit.setPlainText(text)
        self._notes_edit.blockSignals(False)
        # Reset the "unsaved" indicator on the save button.
        self._notes_save_btn.setText("SAVE")

    def get_notes(self) -> str:
        """Return the current notes text (including any unsaved edits)."""
        return self._notes_edit.toPlainText()

    # ------------------------------------------------------------------
    # Private — notes panel construction
    # ------------------------------------------------------------------

    def _build_notes_panel(self) -> QWidget:
        """Construct the NOTES section pinned below the transcript splitter.

        Layout (top → bottom):
            NotesHeader row (28 px)  — "NOTES" label + SAVE button
            QTextEdit               — free-form editable text (~80 px)
        """
        panel = QWidget(self)
        panel.setObjectName("NotesPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── Header row ────────────────────────────────────────────────
        hdr = QWidget(panel)
        hdr.setObjectName("NotesHeader")
        hdr.setFixedHeight(28)
        hdr.setStyleSheet(_NOTES_HDR_QSS)
        hdr_layout = QHBoxLayout(hdr)
        hdr_layout.setContentsMargins(0, 0, 8, 0)
        hdr_layout.setSpacing(4)

        _notes_label = QLabel("NOTES", hdr)
        _notes_label.setStyleSheet(_NOTES_HDR_LABEL_QSS)

        self._notes_save_btn = QPushButton("SAVE", hdr)
        self._notes_save_btn.setObjectName("NotesSaveBtn")
        self._notes_save_btn.setFixedSize(52, 22)
        self._notes_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._notes_save_btn.setStyleSheet(_NOTES_SAVE_BTN_QSS)

        hdr_layout.addWidget(_notes_label)
        hdr_layout.addStretch(1)
        hdr_layout.addWidget(self._notes_save_btn)

        # ── Text editor ───────────────────────────────────────────────
        self._notes_edit = QTextEdit(panel)
        self._notes_edit.setObjectName("NotesEdit")
        self._notes_edit.setPlaceholderText("// write notes here…")
        self._notes_edit.setFixedHeight(80)
        self._notes_edit.setStyleSheet(_NOTES_EDIT_QSS)
        # Mark the save button as "dirty" whenever the text changes so the
        # user has a visual cue that there are unsaved edits.
        self._notes_edit.textChanged.connect(self._on_notes_text_changed)

        layout.addWidget(hdr)
        layout.addWidget(self._notes_edit)

        return panel

    def _on_notes_text_changed(self) -> None:
        """Mark the SAVE button dirty when the user has typed but not saved."""
        self._notes_save_btn.setText("SAVE *")

    def _on_notes_save_clicked(self) -> None:
        """User pressed SAVE — emit notes_saved and reset the dirty indicator."""
        text = self._notes_edit.toPlainText()
        self.notes_saved.emit(text)
        self._notes_save_btn.setText("SAVE")

    # ------------------------------------------------------------------
    # Selection transition + loader lifecycle
    # ------------------------------------------------------------------

    def _transition(
        self, *, page: QWidget, load_path: Optional[Path]
    ) -> None:
        """Atomic selection transition."""
        self._teardown_loader()
        self._stack.setCurrentWidget(page)
        if load_path is not None:
            self._start_loader(load_path)

    def _start_loader(self, path: Path) -> None:
        """Spawn a fresh waveform loader for ``path``."""
        loader = _WaveformLoader(path, self)
        loader.peaks_ready.connect(self._on_peaks_ready)
        loader.finished.connect(self._on_loader_finished)
        self._loader = loader
        loader.start()

    def _teardown_loader(self) -> None:
        """Disown any in-flight loader so it can no longer affect us.

        See the block comment in the previous version for the full
        lifecycle rationale.  Short version: disconnect first, let the
        thread finish on its own, schedule deleteLater.
        """
        loader, self._loader = self._loader, None
        if loader is None:
            return
        try:
            try:
                loader.peaks_ready.disconnect(self._on_peaks_ready)
            except (TypeError, RuntimeError):
                pass
            try:
                loader.finished.disconnect(self._on_loader_finished)
            except (TypeError, RuntimeError):
                pass
            loader.finished.connect(loader.deleteLater)
            if loader.isRunning():
                loader.requestInterruption()
                loader.quit()
        except RuntimeError:
            pass

    def _on_loader_finished(self) -> None:
        loader, self._loader = self._loader, None
        if loader is not None:
            loader.deleteLater()

    def _on_peaks_ready(self, peaks: list) -> None:
        self._player.waveform.set_peaks(peaks)

    # ------------------------------------------------------------------
    # Private — search signal handlers
    # ------------------------------------------------------------------

    def _on_search_query_changed(self, q: str) -> None:
        """Forward query to TranscriptView.begin_search (Wave 1-F contract)."""
        fn = getattr(self._transcript, "begin_search", None)
        if callable(fn):
            fn(q)

    def _on_search_next(self) -> None:
        """Forward to TranscriptView.search_next (Wave 1-F contract)."""
        fn = getattr(self._transcript, "search_next", None)
        if callable(fn):
            fn()

    def _on_search_prev(self) -> None:
        """Forward to TranscriptView.search_prev (Wave 1-F contract)."""
        fn = getattr(self._transcript, "search_prev", None)
        if callable(fn):
            fn()

    def _on_search_closed(self) -> None:
        """End search mode in the transcript and return focus to it."""
        fn = getattr(self._transcript, "end_search", None)
        if callable(fn):
            fn()
        # Give focus back to the transcript so keyboard navigation resumes.
        self._transcript.setFocus(Qt.FocusReason.OtherFocusReason)

    # ------------------------------------------------------------------
    # Private — seek toggle handler
    # ------------------------------------------------------------------

    def _on_seek_toggle(self, checked: bool) -> None:
        """Propagate seek-mode state to TranscriptView (Wave 1-F contract)."""
        fn = getattr(self._transcript, "set_seek_mode", None)
        if callable(fn):
            fn(checked)

    def _reset_seek_toggle(self) -> None:
        """Deactivate seek mode without emitting an extra toggled signal."""
        self._seek_toggle.blockSignals(True)
        self._seek_toggle.setChecked(False)
        self._seek_toggle.blockSignals(False)
        # Sync the transcript view as well, in case it already had seek on.
        fn = getattr(self._transcript, "set_seek_mode", None)
        if callable(fn):
            fn(False)

    # ------------------------------------------------------------------
    # Qt lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # type: ignore[override]
        """Make sure a background loader doesn't outlive the widget."""
        self._teardown_loader()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Convenience accessors (for integration glue)
    # ------------------------------------------------------------------

    @property
    def header(self) -> HeaderBar:
        return self._header

    @property
    def waveform(self) -> WaveformWidget:
        """Back-compat accessor — returns the player's inner waveform."""
        return self._player.waveform

    @property
    def player(self) -> AudioPlayerWidget:
        return self._player

    @property
    def action_bar(self) -> ActionBar:
        return self._action_bar

    @property
    def transcript(self) -> TranscriptView:
        return self._transcript

    @property
    def local_search(self) -> LocalSearchBar:
        """The LocalSearchBar instance (for integration wiring if needed)."""
        return self._local_search

    @property
    def tag_editor(self) -> TagEditor:
        """The TagEditor instance (for integration wiring if needed)."""
        return self._tag_editor


# -----------------------------------------------------------------------
# Internal helper
# -----------------------------------------------------------------------

def _fmt_duration(sec: float | None) -> str:
    """Format a duration in seconds as ``mm:ss``."""
    if sec is None:
        return "--:--"
    total = max(0, int(sec))
    return f"{total // 60:02d}:{total % 60:02d}"


# -----------------------------------------------------------------------
# _AddFileScreen — the lone ADD FILE prompt shown in file mode
# -----------------------------------------------------------------------

class _AddFileScreen(QWidget):
    """Centred ADD FILE button + filename hint.

    Shown when the user selects a wav that has no DB entry yet. Emits
    ``add_file_clicked()`` when the button is pressed; the controller is
    responsible for asking the user for a name and inserting the row.
    """

    add_file_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AddFileScreen")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addStretch(1)

        # Centre row — button alone, horizontally centred.
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)

        self._button = QPushButton("ADD FILE", self)
        self._button.setObjectName("AddFileButton")
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.clicked.connect(self.add_file_clicked)
        row.addWidget(self._button)

        row.addStretch(1)
        outer.addLayout(row)

        # Filename hint sits under the button, dim mono.
        self._hint = QLabel("", self)
        self._hint.setObjectName("AddFileHint")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self._hint)

        outer.addStretch(1)

    def set_filename(self, filename: str) -> None:
        """Display the source filename below the ADD FILE button."""
        self._hint.setText(f"// {filename}" if filename else "")


# -----------------------------------------------------------------------
# __main__ eyeball harness
# -----------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from datetime import datetime
    from pathlib import Path

    from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QPushButton, QWidget

    from tp_transcriber.models.entry import TranscriptionEntry
    from tp_transcriber.services.audio_scanner import WavFile

    app = QApplication(sys.argv)

    # Load QSS directly (avoid importing app.py which pulls in MainWindow)
    _qss_path = Path(__file__).parents[2] / "ui" / "theme" / "style.qss"
    if _qss_path.exists():
        app.setStyleSheet(_qss_path.read_text(encoding="utf-8"))

    # Main window
    win = QMainWindow()
    win.setWindowTitle("MainPane — eyeball test (W2-D)")
    win.setMinimumSize(900, 650)
    win.setStyleSheet("QMainWindow { background-color: #0A0A0F; }")

    container = QWidget()
    container.setStyleSheet("background-color: #0A0A0F;")
    h_layout = QHBoxLayout(container)
    h_layout.setContentsMargins(0, 0, 0, 0)
    h_layout.setSpacing(0)

    pane = MainPane()
    h_layout.addWidget(pane)

    # Wire up the new seek_to_ms signal for demo purposes
    pane.seek_to_ms.connect(lambda ms: print(f"[seek] seek_to_ms: {ms} ms"))

    win.setCentralWidget(container)

    # ------- mode switcher buttons (top-left overlay) ------------------
    controls = QWidget(win)
    controls.setStyleSheet("background: transparent;")
    c_layout = QHBoxLayout(controls)
    c_layout.setContentsMargins(8, 8, 8, 8)
    c_layout.setSpacing(6)

    def make_mode_btn(label: str, callback) -> QPushButton:
        b = QPushButton(label)
        b.clicked.connect(callback)
        c_layout.addWidget(b)
        return b

    def _show_empty():
        pane.show_empty()

    def _show_file():
        dummy = Path(__file__).parent / "dummy.wav"
        wav = WavFile(path=dummy, duration_sec=762.5, size_bytes=4_300_000)
        pane.show_file(wav)

    def _show_entry_linked():
        entry = TranscriptionEntry(
            id=1,
            name="Q4 Strategy Meeting",
            source_filename="recording_03.wav",
            source_dir=str(Path.home() / "Recordings"),
            transcript_path="/fake/path/1.txt",
            duration_sec=762.5,
            language="en",
            model_size="base",
            word_count=3412,
            status="linked",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        text = (
            "Yeah so on Q4, the priority is going to be retention. "
            "We're seeing churn at about 4.2% which is honestly higher "
            "than the model predicted. The growth team is spinning up a "
            "new win-back sequence but I don't think it'll move the needle "
            "before end of year.\n\n"
            "What we really need is to nail the onboarding funnel — "
            "activation at day-seven is still sitting at 38% and that's "
            "directly correlated with twelve-month retention. If we can "
            "get that to 55% we're probably looking at a 0.8 point "
            "improvement on annual churn."
        )
        pane.show_entry(entry, text)

    def _show_entry_missing():
        entry = TranscriptionEntry(
            id=2,
            name="Daily Standup 05-12",
            source_filename="standup.wav",
            source_dir=str(Path.home() / "Recordings"),
            transcript_path="/fake/path/2.txt",
            duration_sec=185.0,
            language="en",
            model_size="tiny",
            word_count=892,
            status="missing",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        text = (
            "Blocked on the auth PR — waiting for security review. "
            "Planning to pick up the analytics work today if that clears. "
            "No other blockers."
        )
        pane.show_entry(entry, text)

    def _toggle_search():
        pane.open_local_search()

    def _toggle_batch():
        cur = pane._batch_bar.text()
        if cur:
            pane.set_batch_status(None)
        else:
            pane.set_batch_status("BATCH IN PROGRESS: 3 OF 8 COMPLETE")

    make_mode_btn("EMPTY", _show_empty)
    make_mode_btn("FILE", _show_file)
    make_mode_btn("ENTRY (linked)", _show_entry_linked)
    make_mode_btn("ENTRY (missing)", _show_entry_missing)
    make_mode_btn("Ctrl+F", _toggle_search)
    make_mode_btn("BATCH", _toggle_batch)
    c_layout.addStretch(1)

    controls.setGeometry(0, 0, 800, 44)
    controls.raise_()

    win.show()
    # Start in linked-entry mode so there's something to look at
    _show_entry_linked()
    sys.exit(app.exec())

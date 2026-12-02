"""Main application window — integration of all five parallel build agents.

Layout
------
    QVBoxLayout (root)
    ├── TitleBar          (agent E — frameless drag + min/max/close)
    ├── QHBoxLayout (middle)
    │   ├── Sidebar       (agent C — directory / files / entries)
    │   └── MainPane      (agent D — header / waveform / actions / transcript)
    └── StatusBar         (status label + model info)

Controller responsibilities
---------------------------
* Hold a single EntryStore (agent A) and the WhisperService singleton (agent B).
* On browse → scan → reconcile → refresh sidebar.
* On file/entry select → show the right MainPane mode.
* On transcribe / re-transcribe → spawn TranscriptionWorker, stream segments,
  persist finished_ payload, refresh sidebar.
* Rename / delete → DB write-back → refresh.
* Persist + restore the last-used directory via QSettings.
* Update the status bar on READY / TRANSCRIBING / ERROR transitions.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QSettings, QUrl
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMenuBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.config import (
    APP_DISPLAY_NAME,
    DEFAULT_LANGUAGE,
    DEFAULT_MODEL_SIZE,
    TRANSCRIPTS_DIR,
    WINDOW_MIN_SIZE,
)
from tp_transcriber.models.db import EntryStore
from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.services import audio_scanner
from tp_transcriber.services import content_search
from tp_transcriber.services import export as export_service
from tp_transcriber.services.file_watcher import WavFolderWatcher
from tp_transcriber.services.reconciler import persist_reconciliation, reconcile
from tp_transcriber.services.whisper_service import whisper_service  # singleton
from tp_transcriber.settings import current_settings
from tp_transcriber.ui.widgets.accent_line import NeonAccentLine
from tp_transcriber.ui.widgets.main_pane import MainPane
from tp_transcriber.ui.widgets.search_dialog import SearchDialog
from tp_transcriber.ui.widgets.settings_dialog import SettingsDialog
from tp_transcriber.ui.widgets.sidebar import Sidebar
from tp_transcriber.ui.widgets.titlebar import TitleBar
from tp_transcriber.ui.widgets.window_chrome import apply_frameless
from tp_transcriber.workers.transcription_worker import TranscriptionWorker

log = logging.getLogger(__name__)

_SETTINGS_ORG = "TP Transcriber"
_SETTINGS_APP = "TPTranscriber"
_SETTINGS_DIR_KEY = "ui/last_directory"

# Ding asset path — short notification sound played on transcription completion.
# Falls back to QApplication.beep() if missing (see _play_ding).
_DING_PATH = Path(__file__).resolve().parents[2] / "assets" / "ding.wav"

# Keybind action keys (mirrors tp_transcriber.settings.DEFAULT_KEYBINDS).
_ACTION_KEYS = (
    "transcribe_selected",
    "play_pause",
    "seek_back_5s",
    "seek_forward_5s",
    "rename_entry",
    "delete_entry",
    "focus_search",
    "open_settings",
)


class MainWindow(QMainWindow):
    """Top-level frame: TitleBar / (Sidebar | MainPane) / StatusBar."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setMinimumSize(*WINDOW_MIN_SIZE)

        # ── Persistent singletons ────────────────────────────────────────
        self._store = EntryStore()          # agent A — DB façade, init_db() called here
        self._whisper = whisper_service     # agent B — module-level singleton
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)

        # ── Transient controller state ───────────────────────────────────
        self._current_dir: Optional[Path] = None
        self._current_wav: Optional[object] = None          # WavFile | None
        self._current_entry: Optional[TranscriptionEntry] = None
        self._active_worker: Optional[TranscriptionWorker] = None

        # ── Search dialog — retained so Python's GC can't destroy it ────
        # Non-modal; created once and re-shown on repeated File → Search.
        self._search_dialog: Optional[SearchDialog] = None

        # ── Batch transcription queue state ──────────────────────────────
        # When non-empty, the next finished/failed worker pops one off and
        # starts the next.  ``_batch_total`` is the original size so the
        # status label can read "BATCH: 3 OF 8 COMPLETE".
        self._batch_queue: list[Path] = []
        self._batch_total: int = 0
        self._batch_active: bool = False

        # ── Ding sound (post-transcription notification) ─────────────────
        # QMediaPlayer + QAudioOutput must both be retained on ``self`` so
        # they don't fall out of scope mid-playback.
        self._ding_audio_out = QAudioOutput(self)
        self._ding_player = QMediaPlayer(self)
        self._ding_player.setAudioOutput(self._ding_audio_out)
        if _DING_PATH.is_file():
            self._ding_player.setSource(QUrl.fromLocalFile(str(_DING_PATH)))

        # ── QShortcut handles — rebound when settings change ─────────────
        self._shortcuts: list[QShortcut] = []

        # ── Build central widget ─────────────────────────────────────────
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. TitleBar (agent E)
        self._title_bar = TitleBar(parent=root)
        root_layout.addWidget(self._title_bar)

        # 1a. Menu bar — File / Settings.  Embedded as a thin horizontal
        #     widget directly beneath the title bar so it inherits the dark
        #     theme rather than the OS native menu bar style (which would
        #     clash with the frameless aesthetic).  Built here so all menu
        #     actions exist before the rest of the controller wires up.
        self._menu_bar = self._build_menu_bar()
        root_layout.addWidget(self._menu_bar)

        # 1b. Neon-blue accent strip beneath the title bar.  The titlebar's
        #     cyan border already gives a 1px line; the strip layers a glow
        #     halo on top so the line reads as "lit" instead of "painted".
        self._title_accent = NeonAccentLine(parent=root)
        root_layout.addWidget(self._title_accent)

        # 2. Middle row: Sidebar | MainPane — a horizontal splitter so the
        #    user can resize the two panes by dragging the boundary.
        self._sidebar = Sidebar()
        # Register the EntryStore so LibraryStats inside the sidebar can
        # refresh on every set_entries() call.  Must be done before the
        # first refresh fires.
        self._sidebar.set_store(self._store)
        self._main_pane = MainPane()

        # ── Filesystem watcher — picks up wavs dropped into the current dir ─
        # Instantiated once.  set_directory() is called from _open_directory()
        # and changed → _open_directory(self._current_dir) keeps the sidebar
        # in lockstep with the on-disk state.
        self._watcher = WavFolderWatcher(parent=self)
        self._watcher.changed.connect(self._on_wav_folder_changed)

        self._middle_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._middle_splitter.setObjectName("MiddleSplitter")
        self._middle_splitter.setHandleWidth(4)
        self._middle_splitter.setChildrenCollapsible(False)
        self._middle_splitter.addWidget(self._sidebar)
        self._middle_splitter.addWidget(self._main_pane)
        self._middle_splitter.setStretchFactor(0, 0)
        self._middle_splitter.setStretchFactor(1, 1)
        self._middle_splitter.setSizes([280, 820])

        root_layout.addWidget(self._middle_splitter, stretch=1)

        # 2b. Neon-blue accent strip above the status bar — same trick as
        #     beneath the title bar.
        self._status_accent = NeonAccentLine(parent=root)
        root_layout.addWidget(self._status_accent)

        # 3. Status bar
        self._status_bar_frame = self._build_status_bar()
        root_layout.addWidget(self._status_bar_frame)

        self.setCentralWidget(root)

        # ── Wire all signals ─────────────────────────────────────────────
        self._wire_signals()

        # ── Frameless chrome — MUST be called before show() ─────────────
        # NOTE: store the ChromeController on self so Python's GC cannot
        # reclaim it after __init__ returns.  When it was held only by a
        # local variable, the bound-method connections below could become
        # dangling on some PySide6 builds and the min/max/close buttons
        # would silently do nothing.
        self._chrome = apply_frameless(self)
        self._title_bar.minimize_clicked.connect(self._chrome.minimize)
        self._title_bar.maximize_toggle_clicked.connect(self._chrome.toggle_max)
        self._title_bar.close_clicked.connect(self._chrome.close_)

        # ── Build keyboard shortcuts from persisted settings ─────────────
        self._apply_keybinds()

        # ── Restore last session's directory ─────────────────────────────
        self._restore_last_directory()

    # ─────────────────────────────────────────────────── status bar ──────

    def _build_status_bar(self) -> QFrame:
        """Construct the thin status bar at the bottom of the window.

        The status / error label is wrapped in a horizontal QScrollArea so
        that long error messages (e.g. full exception text) can be read by
        scrolling rather than being silently truncated.
        """
        bar = QFrame()
        bar.setObjectName("StatusBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 16, 0)
        layout.setSpacing(0)

        # ── Status label (scrollable) ────────────────────────────────────
        self._status_label = QLabel("● READY")
        self._status_label.setProperty("class", "StatusText")
        self._status_label.setWordWrap(False)
        self._status_label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )

        _status_scroll = QScrollArea()
        _status_scroll.setObjectName("StatusScroll")
        _status_scroll.setWidget(self._status_label)
        _status_scroll.setWidgetResizable(False)
        _status_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        _status_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        _status_scroll.setFrameShape(QFrame.Shape.NoFrame)
        _status_scroll.setFixedHeight(28)
        layout.addWidget(_status_scroll, stretch=1)

        # ── Static meta labels (model / language) ────────────────────────
        self._model_label = QLabel(f"model: {DEFAULT_MODEL_SIZE}")
        self._model_label.setProperty("class", "StatusText")
        layout.addWidget(self._model_label)

        self._lang_label = QLabel(
            "lang: " + (DEFAULT_LANGUAGE or "auto")
        )
        self._lang_label.setProperty("class", "StatusText")
        layout.addWidget(self._lang_label)

        return bar

    def _set_status(self, text: str, *, error: bool = False) -> None:
        """Update the status indicator in the bottom bar."""
        prefix = "✕ " if error else "● "
        self._status_label.setText(f"{prefix}{text}")

    # ─────────────────────────────────────────────── signal wiring ───────

    def _wire_signals(self) -> None:
        """Connect all sidebar + main-pane signals to controller slots."""
        # Sidebar → controller
        self._sidebar.directory_browse_requested.connect(self._on_browse)
        self._sidebar.file_selected.connect(self._on_file_selected)
        self._sidebar.entry_selected.connect(self._on_entry_selected)
        self._sidebar.entry_renamed.connect(self._on_sidebar_entry_renamed)
        # W2-C: search jump and batch transcribe (DIRECTORY tab)
        self._sidebar.search_result_chosen.connect(self._on_search_jump)
        self._sidebar.batch_transcribe_requested.connect(self._on_batch_requested)
        # File-Management patch: multi-select re-transcribe from LIBRARY tab
        self._sidebar.batch_re_transcribe_requested.connect(
            self._on_batch_re_transcribe_requested
        )

        # MainPane action signals → controller
        # `_on_transcribe` handles both first-time transcription AND
        # re-transcription; the action bar now routes these through two
        # distinct buttons (TRANSCRIBE legacy + RE-TRANSCRIBE) but the
        # underlying logic is identical — find the source wav, spin up a
        # worker, write the result.
        self._main_pane.transcribe_clicked.connect(self._on_transcribe)
        self._main_pane.re_transcribe_clicked.connect(self._on_transcribe)
        self._main_pane.stop_clicked.connect(self._on_stop_transcription)
        self._main_pane.rename_clicked.connect(self._on_rename_button_clicked)
        self._main_pane.rename_requested.connect(self._on_header_rename_committed)
        self._main_pane.delete_clicked.connect(self._on_delete)
        self._main_pane.add_file_clicked.connect(self._on_add_file_clicked)
        self._main_pane.edited_text.connect(self._on_transcript_edited)
        # Notes panel
        self._main_pane.notes_saved.connect(self._on_notes_saved)
        # Tagging — add / remove a tag from the currently-open entry.  The
        # controller resolves new tag names to ``get_or_create_tag`` and
        # then attaches them; removal goes through ``untag_entry``.  After
        # each mutation we refresh both the editor chips and the sidebar
        # filter dropdown so the user immediately sees the change.
        self._main_pane.tag_added.connect(self._on_tag_added)
        self._main_pane.tag_removed.connect(self._on_tag_removed)
        # AudioPlayerWidget surfacing — keep the user informed if a play
        # attempt fails because the source vanished mid-session.
        self._main_pane.playback_source_missing.connect(
            self._on_playback_source_missing
        )
        self._main_pane.playback_error.connect(
            lambda msg: self._set_status(f"Playback error: {msg}", error=True)
        )

        # W2-D: click-to-seek wiring.  The TranscriptView re-emits a click on
        # a segment as seek_requested(ms), which MainPane forwards as
        # seek_to_ms.  We seek the audio player WITHOUT calling play() —
        # the user has not asked for playback yet, just navigation.
        self._main_pane.seek_to_ms.connect(self._on_seek_requested)

        # W2-B: inline-edit persistence.  When the user mutates the edits
        # list via the transcript view's edit UX, we persist it to
        # <APP_DATA>/transcripts/{id}.edits.json.
        try:
            self._main_pane.transcript.edits_changed.connect(  # type: ignore[attr-defined]
                self._on_edits_changed
            )
        except AttributeError:
            # TranscriptView is older than Wave 2-B — degrade silently.
            pass

    # ─────────────────────────────────────── directory / reconciliation ──

    def _on_browse(self) -> None:
        """Open folder dialog, scan, reconcile, refresh sidebar."""
        path_str = QFileDialog.getExistingDirectory(
            self,
            "Select audio folder",
            str(self._current_dir or Path.home()),
            QFileDialog.Option.ShowDirsOnly,
        )
        if not path_str:
            return  # user cancelled

        directory = Path(path_str)
        self._open_directory(directory)
        self._settings.setValue(_SETTINGS_DIR_KEY, path_str)

    def _open_directory(self, directory: Path) -> None:
        """Scan *directory*, reconcile stored entries, and refresh the sidebar.

        Pattern from agent A's HANDOFF:
          1. list_all() → reconcile against current directory
          2. persist_reconciliation() — targeted status updates only
          3. rebuild sidebar from the reconciled list
        """
        self._current_dir = directory
        self._sidebar.set_directory(directory)
        # Re-point the filesystem watcher whenever the user picks a new
        # directory (or the same one is re-opened) so wav drops are noticed.
        self._watcher.set_directory(directory)

        files = audio_scanner.scan(directory)

        entries = self._store.list_all()
        reconciled = reconcile(entries, directory)
        persist_reconciliation(self._store, reconciled)

        # Build the filename→id map for the ▣ glyph on file cards
        entries_by_filename: dict[str, int] = {
            e.source_filename: e.id  # type: ignore[misc]
            for e in reconciled
            if e.id is not None
        }

        self._sidebar.set_files(files, entries_by_filename)
        self._sidebar.set_entries(reconciled)

    def _on_wav_folder_changed(self) -> None:
        """Re-scan the current directory when the filesystem watcher fires.

        The watcher debounces rapid bursts, so this slot only runs once per
        ~200 ms event burst — safe to call _open_directory directly.
        """
        if self._current_dir is not None:
            self._open_directory(self._current_dir)

    def _restore_last_directory(self) -> None:
        """Re-open the directory from the previous session if still valid."""
        saved = self._settings.value(_SETTINGS_DIR_KEY, "")
        if saved:
            p = Path(str(saved))
            if p.is_dir():
                self._open_directory(p)

    # ───────────────────────────────────────── file / entry selection ────

    def _on_file_selected(self, wav: object) -> None:
        """User clicked a FileCard in the sidebar.

        If a DB entry already exists for this wav we navigate straight to
        the entry view — otherwise we show the ADD FILE prompt so the
        user can name and commit the new entry.
        """
        self._current_wav = wav
        wav_filename = getattr(wav, "filename", None)
        wav_dir = str(getattr(wav, "path", "").parent) if wav_filename else None

        existing = None
        if wav_filename and wav_dir:
            existing = self._store.find_by_source(wav_filename, wav_dir)

        if existing is not None:
            # Re-stat the source on every selection so a file deleted in
            # Finder/Explorer since the last reconciliation is caught
            # immediately and the player greys out.
            existing = self._refresh_entry_status_against_disk(existing)
            self._current_entry = existing
            text = _read_transcript(existing)
            self._present_entry(existing, text)
        else:
            self._current_entry = None
            self._main_pane.show_file(wav)  # type: ignore[arg-type]
            # Sidebar auto-switches to DIRECTORY tab via set_selected_file.

    def _on_entry_selected(self, entry: TranscriptionEntry) -> None:
        """User clicked an EntryCard in the sidebar."""
        # Re-stat the source on every selection — see _on_file_selected.
        entry = self._refresh_entry_status_against_disk(entry)
        self._current_entry = entry
        self._current_wav = None
        text = _read_transcript(entry)
        self._present_entry(entry, text)

    def _present_entry(
        self,
        entry: TranscriptionEntry,
        text: str,
        segments: Optional[list[dict]] = None,
    ) -> None:
        """Show *entry* in the main pane AND re-apply saved inline edits.

        Encapsulates the standard W2-B sequence:
            1. ``main_pane.show_entry(entry, text, segments=...)``
               (which internally calls ``transcript.set_segments`` and
               therefore clears any in-memory edits).
            2. ``transcript.set_edits(saved_edits)`` — re-applies the
               edits sidecar (``{id}.edits.json``) so the user's
               strikeouts / additions survive across selection changes.

        Every call site that surfaces an entry to the user MUST go
        through this helper, otherwise edits will silently disappear
        when the entry is re-opened.
        """
        if segments is None:
            segments = _read_segments(entry)
        self._main_pane.show_entry(entry, text, segments=segments)
        edits = _read_edits(entry)
        set_edits_fn = getattr(
            self._main_pane.transcript, "set_edits", None
        )
        if callable(set_edits_fn):
            try:
                set_edits_fn(edits)
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not apply saved edits: %s", exc)
        # Load persisted notes for this entry into the notes panel.
        notes = _read_notes(entry)
        self._main_pane.set_notes(notes)
        # Tagging — paint the chip row for this entry and refresh the
        # autocomplete pool from the full library tag set.
        self._refresh_tags_for_entry(entry)

    def _refresh_entry_status_against_disk(
        self, entry: TranscriptionEntry
    ) -> TranscriptionEntry:
        """Re-check whether the entry's source wav still exists.

        Called every time an entry becomes the active selection.  If the
        on-disk state disagrees with the stored ``status`` we update the
        DB row, refresh the sidebar (so the ◇ glyph appears next to a
        newly-missing entry), and return a fresh entry with the
        corrected status.

        Entries without an ``id`` are returned unchanged.
        """
        if entry.id is None:
            return entry

        candidate = Path(entry.source_dir) / entry.source_filename
        present = candidate.exists()

        if present and entry.status == "missing":
            new_status: str = "linked"
        elif (not present) and entry.status != "missing":
            new_status = "missing"
        else:
            # No change.
            return entry

        self._store.update_status(entry.id, new_status)
        # Update the sidebar so the missing/linked glyph flips visibly.
        self._refresh_entries()
        return dataclasses.replace(entry, status=new_status)

    # ──────────────────────────────────────────────── add-file workflow ──

    def _on_add_file_clicked(self) -> None:
        """ADD FILE button on the new entry screen.

        Prompts the user for a display name, then inserts a row into the
        entries table immediately so the file is tracked with its
        ``file_name``, ``name``, ``length`` (duration), ``date`` (created_at),
        and an empty ``transcript`` placeholder.  The pane then switches
        to entry mode so the user can hit TRANSCRIBE / PLAY / RENAME.
        """
        wav = self._current_wav
        if wav is None:
            return

        wav_filename: str = getattr(wav, "filename", "")
        wav_path = getattr(wav, "path", None)
        wav_dir = str(wav_path.parent) if wav_path is not None else ""
        duration = getattr(wav, "duration_sec", None)

        # Suggest the file stem so the user can just hit Enter.
        suggested = wav_path.stem if wav_path is not None else wav_filename
        name, accepted = QInputDialog.getText(
            self,
            "Add file",
            "Name this recording:",
            QLineEdit.EchoMode.Normal,
            suggested,
        )
        if not accepted:
            return
        name = (name or "").strip() or suggested

        # Refuse to double-insert if a row was created in the meantime.
        existing = self._store.find_by_source(wav_filename, wav_dir)
        if existing is not None:
            self._current_entry = dataclasses.replace(existing, name=name)
            if existing.id is not None:
                self._store.rename(existing.id, name)
            self._refresh_sidebar()
            # Highlight the entry in the LIBRARY tab (auto-switches tab).
            if existing.id is not None:
                self._sidebar.set_selected_entry(existing.id)
            self._present_entry(
                self._current_entry,
                _read_transcript(existing),
            )
            return

        new_entry = TranscriptionEntry(
            name=name,
            source_filename=wav_filename,
            source_dir=wav_dir,
            transcript_path="",         # filled in on first transcribe
            duration_sec=duration,
            status="linked",
        )
        new_id = self._store.insert(new_entry)
        # Re-read so created_at / updated_at come back from the DB.
        stored = self._store.find_by_source(wav_filename, wav_dir)
        if stored is None:
            stored = dataclasses.replace(new_entry, id=new_id)

        self._current_entry = stored
        self._refresh_sidebar()
        # Highlight the newly created entry in the LIBRARY tab (auto-switches tab).
        if stored.id is not None:
            self._sidebar.set_selected_entry(stored.id)
        self._present_entry(stored, "")

    # ──────────────────────────────────────────────── rename / delete ────

    def _on_sidebar_entry_renamed(self, entry_id: int, new_name: str) -> None:
        """Sidebar inline rename committed (double-click on EntryCard)."""
        self._store.rename(entry_id, new_name)
        # Keep current_entry in sync if it's the one being renamed
        if self._current_entry and self._current_entry.id == entry_id:
            self._current_entry = dataclasses.replace(
                self._current_entry, name=new_name
            )
        self._refresh_entries()

    def _on_rename_button_clicked(self) -> None:
        """RENAME button → edit the user-given name only.

        This is the *only* rename surface in the new flow.  It opens an
        inline editor on the HeaderBar that mutates ``entry.name`` (the
        user-given label) — never ``entry.source_filename`` (the on-disk
        wav file name).
        """
        self._main_pane.header.start_rename()

    def _on_header_rename_committed(self, new_name: str) -> None:
        """User confirmed the new display name in the HeaderBar editor.

        Persists ``name`` only.  The on-disk filename
        (``entry.source_filename``) is never touched here.
        """
        if self._current_entry is None or self._current_entry.id is None:
            return
        self._store.rename(self._current_entry.id, new_name)
        self._current_entry = dataclasses.replace(
            self._current_entry, name=new_name
        )
        self._refresh_entries()

    def _on_delete(self) -> None:
        """DELETE button → hard-delete the current entry from the DB.

        Also removes the on-disk sidecars (transcript .txt, segments .json,
        edits .json) so the entry is fully gone — otherwise re-using the
        same id later would surface stale edit overlays on a new entry.
        """
        if self._current_entry is None or self._current_entry.id is None:
            return
        entry_id = self._current_entry.id
        try:
            self._store.delete(entry_id)
        except Exception as exc:  # noqa: BLE001
            log.error("DB delete failed: %s", exc)
            self._set_status(f"Delete failed: {exc}", error=True)
            return

        # Sidecar cleanup — best-effort, never raises into the UI.
        for sidecar in (
            TRANSCRIPTS_DIR / f"{entry_id}.txt",
            _segments_path_for(entry_id),
            _edits_path_for(entry_id),
        ):
            try:
                if sidecar.is_file():
                    sidecar.unlink()
            except OSError as exc:
                log.warning("Could not remove %s: %s", sidecar, exc)

        self._current_entry = None
        self._current_wav = None
        self._main_pane.show_empty()
        self._refresh_sidebar()

    def _on_playback_source_missing(self) -> None:
        """The player tried to play and the source wav was gone.

        Mirror the on-disk state into the DB so the sidebar glyph flips
        to ◇ and the action bar shows MISSING SOURCE.  Then surface a
        status-bar message.
        """
        entry = self._current_entry
        if entry is not None and entry.id is not None and entry.status != "missing":
            self._store.update_status(entry.id, "missing")
            self._current_entry = dataclasses.replace(entry, status="missing")
            # Re-render the entry view so the action bar's MISSING banner
            # appears and the transcribe button greys out.
            self._present_entry(
                self._current_entry,
                _read_transcript(self._current_entry),
            )
            self._refresh_entries()
        self._set_status("Source missing — cannot play.", error=True)

    def _on_transcript_edited(self, text: str) -> None:
        """User Ctrl+S'd an edit in TranscriptView → persist to disk."""
        if self._current_entry is None:
            return
        try:
            Path(self._current_entry.transcript_path).write_text(
                text, encoding="utf-8"
            )
        except Exception as exc:
            log.error("Failed to save transcript edit: %s", exc)
            self._set_status(f"Save failed: {exc}", error=True)

    # ──────────────────────────────────────────────── transcription ──────

    def _on_transcribe(self) -> None:
        """TRANSCRIBE button — start (or re-run) transcription for the current entry.

        Drives off ``self._current_entry`` rather than ``self._current_wav``:
        the TRANSCRIBE button is only ever shown by ``ActionBar`` while the
        main pane is in *entry mode*, and an entry is guaranteed to exist
        in that mode.  ``_current_wav`` is cleared when the user selects a
        NAMED FILE from the sidebar (see ``_on_entry_selected``), so the
        previous implementation broke the most common transcribe path:
        pick an existing entry, hit TRANSCRIBE, nothing happens.

        The downstream ``_on_transcription_finished`` already handles both
        cases — it looks the entry up via ``find_by_source`` and overwrites
        the existing transcript file / DB row in place when one is found,
        so re-transcription works without any extra branching here.
        """
        entry = self._current_entry
        if entry is None:
            # Defensive — TRANSCRIBE shouldn't be visible without an entry.
            log.warning("TRANSCRIBE pressed with no current entry; ignoring.")
            return

        wav_path = Path(entry.source_dir) / entry.source_filename
        if not wav_path.exists():
            self._set_status(
                "Source file missing — cannot transcribe.", error=True
            )
            # Flip the entry to missing so the action bar's banner appears
            # and the sidebar glyph updates.
            if entry.id is not None and entry.status != "missing":
                self._store.update_status(entry.id, "missing")
                self._current_entry = dataclasses.replace(entry, status="missing")
                self._present_entry(
                    self._current_entry,
                    _read_transcript(self._current_entry),
                )
                self._refresh_entries()
            return

        self._start_transcription(wav_path)

    def _start_transcription(self, wav_path: Path) -> None:
        """Spawn a TranscriptionWorker for *wav_path* and wire its signals.

        Reads model size and language from the persisted settings (so the
        user's SettingsDialog choices actually take effect) and falls
        back to the config defaults if the settings load fails.
        """
        if self._active_worker and self._active_worker.isRunning():
            log.warning("Transcription already running — ignoring new request.")
            return

        # Look up the live settings — model size and language may have
        # changed since launch.  Fall back to config defaults on any error.
        try:
            s = current_settings()
            model_size = s.model_size or DEFAULT_MODEL_SIZE
            language = s.language if s.language else DEFAULT_LANGUAGE
        except Exception:  # noqa: BLE001
            model_size = DEFAULT_MODEL_SIZE
            language = DEFAULT_LANGUAGE

        # Reset elapsed counter & progress tracking for this run.
        self._progress_elapsed_sec = 0
        self._progress_done_sec = 0
        self._progress_total_sec = 0

        # Clear the transcript view so streamed segments read in fresh
        self._main_pane.transcript.set_full_text("")
        self._set_status("◌ TRANSCRIBING · elapsed 00:00")

        # Enter transcribing mode — shows the ◼ STOP button, hides all others
        self._main_pane.action_bar.set_mode("transcribing")

        worker = TranscriptionWorker(
            path=wav_path,
            model_size=model_size,
            language=language,
            parent=self,
        )
        self._active_worker = worker

        # started_ — update status
        worker.started_.connect(lambda: self._set_status("◌ TRANSCRIBING · elapsed 00:00"))

        # segment (dict) → transcript view (str)
        # agent B emits one segment dict; agent D's append_segment takes str
        worker.segment.connect(
            lambda seg: self._main_pane.transcript.append_segment(
                seg.get("text", "")
            )
        )

        # progress (done_sec, total_sec) → cache + redraw status label
        worker.progress.connect(self._on_transcription_progress)
        # progress_elapsed (sec) → cache + redraw status label
        worker.progress_elapsed.connect(self._on_progress_elapsed)

        # finished_ — persist payload to disk + DB, refresh sidebar
        worker.finished_.connect(
            lambda payload: self._on_transcription_finished(wav_path, payload)
        )

        # failed — surface error
        worker.failed.connect(self._on_transcription_failed)

        # Tidy up the QThread object when the thread exits
        worker.finished.connect(worker.deleteLater)

        worker.start()

    def _on_transcription_progress(self, done_sec: int, total_sec: int) -> None:
        """Whisper finished another segment — cache then redraw."""
        self._progress_done_sec = int(done_sec)
        self._progress_total_sec = int(total_sec)
        self._redraw_progress_label()

    def _on_progress_elapsed(self, elapsed_sec: int) -> None:
        """Per-second wall-clock tick from the worker — cache then redraw."""
        self._progress_elapsed_sec = int(elapsed_sec)
        self._redraw_progress_label()

    def _redraw_progress_label(self) -> None:
        """Render the TRANSCRIBING status text from the cached progress state.

        Format:
          - With known total:   ``◌ TRANSCRIBING · 47% · elapsed 01:23``
          - Without total:      ``◌ TRANSCRIBING · elapsed 01:23``
        """
        elapsed = getattr(self, "_progress_elapsed_sec", 0)
        done = getattr(self, "_progress_done_sec", 0)
        total = getattr(self, "_progress_total_sec", 0)

        elapsed_mmss = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
        if total > 0:
            pct = int(min(100, max(0, round(100 * done / total))))
            self._status_label.setText(
                f"◌ TRANSCRIBING · {pct}% · elapsed {elapsed_mmss}"
            )
        else:
            self._status_label.setText(
                f"◌ TRANSCRIBING · elapsed {elapsed_mmss}"
            )

    def _on_transcription_finished(
        self, wav_path: Path, payload: dict
    ) -> None:
        """Persist the transcription result and update the DB / sidebar.

        Two-pass approach for new entries:
          1. Insert a row with an empty transcript_path to get the auto-ID.
          2. Write the .txt file to TRANSCRIPTS_DIR/{id}.txt.
          3. Update the row with the real path.

        For re-transcriptions the existing row's transcript_path is reused
        and the file is overwritten in place.

        Karaoke-highlighting support
        ----------------------------
        Alongside the human-readable ``{id}.txt`` we also persist the raw
        whisper segments (with their ``start`` / ``end`` timestamps) to a
        sidecar JSON file: ``{id}.segments.json``.  This is what powers
        the synchronised highlight on the transcript view during playback.
        If the JSON write fails we log the error but DO NOT roll back the
        transcript — the .txt is the source of truth, and the worst case
        without segments is that highlighting is disabled for that entry.
        """
        self._active_worker = None
        self._restore_action_bar_mode()
        TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)

        text: str = payload.get("text", "")
        segments: list[dict] = payload.get("segments", []) or []
        existing = self._store.find_by_source(wav_path.name, str(wav_path.parent))

        # The currently-applied settings drive the model_size tag on the
        # DB row — using DEFAULT_MODEL_SIZE here would lie about which
        # model actually ran.  Fall back to the config default if the
        # settings load fails for any reason.
        try:
            model_size_used = current_settings().model_size or DEFAULT_MODEL_SIZE
        except Exception:  # noqa: BLE001
            model_size_used = DEFAULT_MODEL_SIZE

        if existing and existing.id is not None:
            # ── Re-transcribe: overwrite file + update DB row ─────────────
            transcript_path = TRANSCRIPTS_DIR / f"{existing.id}.txt"
            try:
                transcript_path.write_text(text, encoding="utf-8")
            except OSError as exc:
                log.error("Cannot write transcript file: %s", exc)
                self._set_status(f"Write error: {exc}", error=True)
                return
            _write_segments_json(existing.id, segments)

            # W2-B: inline-edit positions are anchored to the OLD document.
            # When the segments change (re-transcription), those positions
            # would misalign — clear the edits sidecar so the next open
            # gets a clean slate.
            edits_path = _edits_path_for(existing.id)
            if edits_path.is_file():
                try:
                    edits_path.unlink()
                except OSError:
                    pass

            updated = dataclasses.replace(
                existing,
                transcript_path=str(transcript_path),
                duration_sec=payload.get("duration_sec", existing.duration_sec),
                language=payload.get("language", existing.language),
                model_size=model_size_used,
                word_count=payload.get("word_count", existing.word_count),
                status="linked",
            )
            self._store.update(updated)

        else:
            # ── New transcription: insert placeholder → write file → update ─
            entry = TranscriptionEntry(
                name=payload.get("suggested_filename", wav_path.stem),
                source_filename=wav_path.name,
                source_dir=str(wav_path.parent),
                transcript_path="",   # filled in after we have the id
                duration_sec=payload.get("duration_sec"),
                language=payload.get("language"),
                model_size=model_size_used,
                word_count=payload.get("word_count"),
                status="linked",
            )
            entry_id = self._store.insert(entry)

            transcript_path = TRANSCRIPTS_DIR / f"{entry_id}.txt"
            try:
                transcript_path.write_text(text, encoding="utf-8")
            except OSError as exc:
                log.error("Cannot write transcript file: %s", exc)
                # Roll back the DB insert so there's no orphan row
                self._store.delete(entry_id)
                self._set_status(f"Write error: {exc}", error=True)
                return
            _write_segments_json(entry_id, segments)

            # Update the row with the real transcript path
            entry_with_id = dataclasses.replace(
                entry,
                id=entry_id,
                transcript_path=str(transcript_path),
            )
            self._store.update(entry_with_id)

        self._set_status("READY")
        self._refresh_sidebar()

        # If the entry the user is currently viewing is the one we just
        # finished, refresh the pane so the segment data is wired into
        # the transcript view immediately (without a manual re-click).
        if (
            self._current_entry is not None
            and self._current_entry.source_filename == wav_path.name
            and self._current_entry.source_dir == str(wav_path.parent)
        ):
            fresh = self._store.find_by_source(wav_path.name, str(wav_path.parent))
            if fresh is not None:
                self._current_entry = fresh
                self._present_entry(fresh, _read_transcript(fresh))

        # ── Batch & ding handling ─────────────────────────────────────
        if self._batch_active:
            # One more wav done.  Decrement remaining and either advance
            # the queue or play the end-of-batch ding.
            done = self._batch_total - len(self._batch_queue)
            self._update_batch_status(done=done)
            self._run_next_in_batch()
        else:
            # Single-file completion — ding only if the window isn't
            # currently focused (per spec: "don't beep at the user when
            # they're staring at it").
            if not self.isActiveWindow():
                self._play_ding()

    def _on_transcription_failed(self, message: str) -> None:
        self._active_worker = None
        self._restore_action_bar_mode()
        self._set_status(f"ERROR: {message}", error=True)
        log.error("Transcription failed: %s", message)

        # If we're in the middle of a batch, advance to the next wav
        # rather than letting one bad file abort the whole queue.
        if self._batch_active:
            done = self._batch_total - len(self._batch_queue)
            self._update_batch_status(done=done)
            self._run_next_in_batch()

    def _restore_action_bar_mode(self) -> None:
        """Restore the action bar to the mode that reflects the current entry state.

        Called after transcription finishes (normally, on error, or when stopped)
        to replace the "transcribing" mode (with only ◼ STOP) back to the
        appropriate entry/missing/empty buttons.
        """
        entry = self._current_entry
        if entry is None:
            self._main_pane.action_bar.set_mode("empty")
        elif entry.status == "missing":
            self._main_pane.action_bar.set_mode("missing")
        else:
            self._main_pane.action_bar.set_mode("entry")

    def _on_stop_transcription(self) -> None:
        """◼ STOP button — abort an in-progress transcription immediately.

        The order of operations matters: each step exists to make the
        *next* transcription attempt safe.

        1. Clear ``_active_worker`` first so any late callbacks that
           still hold a reference to the worker (e.g. a queued segment
           emission that hasn't been delivered yet) see no active
           worker and bail out.
        2. Disconnect the worker's *custom* signals so partial results
           don't reach the UI after the user said stop.  We deliberately
           leave the built-in ``QThread.finished`` signal alone — Qt
           uses it internally for thread teardown, and yanking that
           wire leaks the underlying QThread.
        3. Terminate the worker thread.  On Windows ``QThread.terminate``
           calls ``TerminateThread()`` which does *not* unwind the C++
           stack.  Anything the worker had on the stack (torch tensors,
           CUDA state, the cached whisper model) can be left in a
           half-initialised state — that was the root cause of the
           "stopping breaks future transcriptions" bug.
        4. Schedule ``deleteLater`` on the worker so Qt cleans up the
           QThread C++ object at the next event-loop turn.  Without
           this, terminated workers accumulate as children of
           MainWindow across repeated stops.
        5. ``whisper_service.reset()`` drops the cached whisper model.
           The very next transcribe call will reload a fresh model
           rather than poking the corrupted one — this is what actually
           fixes restart-after-stop.
        6. Cancel any in-progress batch (otherwise the next-wav timer
           would auto-start the next file while the user thought they
           had stopped everything).
        7. Restore the action bar and surface the STOPPED status.
        """
        worker = self._active_worker
        if worker is None:
            return

        # (1) Detach so late signals can't reattach UI state.
        self._active_worker = None

        self._set_status("STOPPING…")

        # (2) Disconnect only the worker's custom signals — leave
        # built-in ``QThread.finished`` connected so Qt can finish its
        # own bookkeeping when the terminated thread reaches its native
        # exit.
        for sig_name in ("started_", "segment", "progress", "progress_elapsed",
                         "finished_", "failed"):
            try:
                getattr(worker, sig_name).disconnect()
            except (RuntimeError, TypeError):
                pass

        # (3) Forcibly terminate the worker.  ``requestInterruption``
        # is a no-op for the blocking whisper call but signals our
        # intent for any subsequent cooperative-cancel work and keeps
        # the QThread state machine tidy.
        if worker.isRunning():
            worker.requestInterruption()
            worker.terminate()
            worker.wait(3000)   # up to 3 s for the native exit

        # (4) Tell Qt to delete the QThread wrapper at the next event-
        # loop turn.  Wrapped in try/except: if Qt already cleaned up
        # the C++ side, deleteLater raises RuntimeError harmlessly.
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

        # (5) Reset the whisper service so the next transcribe rebuilds
        # the model cleanly.  Failure here is non-fatal — we log and
        # keep going so the user still gets the STOPPED status and the
        # action bar is restored even if the reset hiccupped.
        try:
            self._whisper.reset()
        except Exception as exc:  # noqa: BLE001
            log.warning("Whisper service reset after stop failed: %s", exc)

        # (6) Cancel any pending batch so we don't auto-start the next wav.
        if self._batch_active:
            self._batch_active = False
            self._batch_queue.clear()
            self._main_pane.set_batch_status(None)

        # (7) Restore buttons and status.
        self._restore_action_bar_mode()
        self._set_status("● STOPPED")

    # ──────────────────────────────────────────── sidebar refresh ────────

    def _refresh_entries(self) -> None:
        """Reload and re-reconcile the ENTRIES section only."""
        entries = self._store.list_all()
        if self._current_dir:
            reconciled = reconcile(entries, self._current_dir)
            persist_reconciliation(self._store, reconciled)
            self._sidebar.set_entries(reconciled)
        else:
            self._sidebar.set_entries(entries)

    # ──────────────────────────────────────────────── tagging ────────────

    def _refresh_tags_for_entry(self, entry: TranscriptionEntry) -> None:
        """Load *entry*'s tags into the chip row and refresh the autocomplete pool."""
        if entry is None or entry.id is None:
            return
        try:
            tags = self._store.list_tags_for_entry(entry.id)
            all_tags = self._store.list_tags()
            groups = self._store.list_groups()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to load tags for entry %s: %s", entry.id, exc)
            return
        self._main_pane.set_tags(tags, groups)
        self._main_pane.set_all_tags(all_tags)

    def _on_tag_added(self, name: str) -> None:
        """User typed a new tag (or selected an existing one) in the editor.

        Resolves the name to a tag row via ``get_or_create_tag`` then
        attaches it to the currently-open entry.  Refreshes the chip row,
        the sidebar filter dropdown (in case a brand-new tag was created),
        and the sidebar entry list (in case the user is currently filtering
        by tag/group and this change moves the entry in or out of view).
        """
        if self._current_entry is None or self._current_entry.id is None:
            return
        clean = (name or "").strip().lstrip("#").strip()
        if not clean:
            return
        try:
            tag = self._store.get_or_create_tag(clean)
            if tag.id is None:
                return
            self._store.tag_entry(self._current_entry.id, tag.id)
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to add tag %r: %s", name, exc)
            return
        # Refresh the editor chips, dropdown options, and entries list so
        # the change is visible immediately in every part of the UI.
        self._refresh_tags_for_entry(self._current_entry)
        self._sidebar.refresh_tag_options()
        self._refresh_entries()

    def _on_tag_removed(self, tag_id: int) -> None:
        """User clicked × on a chip — detach the tag from the current entry.

        Note: ``untag_entry`` only removes the join row, NOT the tag itself,
        so the dropdown option list does not need rebuilding.  We DO still
        rebuild the entries list because an active tag filter may now
        exclude this entry from view.
        """
        if self._current_entry is None or self._current_entry.id is None:
            return
        try:
            self._store.untag_entry(self._current_entry.id, tag_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to remove tag %s: %s", tag_id, exc)
            return
        self._refresh_tags_for_entry(self._current_entry)
        self._refresh_entries()

    def _refresh_sidebar(self) -> None:
        """Re-scan the current directory and rebuild both sidebar sections."""
        if self._current_dir is not None:
            self._open_directory(self._current_dir)

    # ────────────────────────────────────────────── menu bar / settings ──

    def _build_menu_bar(self) -> QMenuBar:
        """Build the File / Settings menu strip beneath the title bar.

        The menu bar is reparented to *self* so its actions remain
        accessible via shortcuts even if the strip itself gets hidden.
        """
        bar = QMenuBar(self)
        bar.setObjectName("AppMenuBar")
        # Native menu bars on macOS would intercept these and pull them up
        # into the system menu strip — that breaks the dark-themed look.
        bar.setNativeMenuBar(False)

        # ── File menu ────────────────────────────────────────────────
        file_menu: QMenu = bar.addMenu("&File")
        open_action = QAction("&Open folder…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._on_browse)
        file_menu.addAction(open_action)

        # ── Export submenu — disabled when no entry is selected.
        # The submenu's enabled state is recomputed every time the menu
        # is about to show, so the user gets accurate gating without
        # us having to wire entry-selection signals to every action.
        self._export_menu: QMenu = file_menu.addMenu("&Export As")
        file_menu.aboutToShow.connect(self._refresh_export_menu_state)

        self._export_actions: dict[str, QAction] = {}
        for label, fmt in (
            ("&TXT…", "txt"),
            ("&Markdown…", "md"),
            ("Sub&Rip (SRT)…", "srt"),
            ("&WebVTT…", "vtt"),
            ("&DOCX…", "docx"),
        ):
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, f=fmt: self._on_export(f))
            self._export_menu.addAction(act)
            self._export_actions[fmt] = act

        # ── Export ALL — every transcript in the library, one TXT file.
        # Lives in the same dropdown but is gated on the library having
        # entries rather than on the current selection.
        self._export_menu.addSeparator()
        self._export_all_action = QAction("&All transcripts (one TXT)…", self)
        self._export_all_action.triggered.connect(self._on_export_all)
        self._export_menu.addAction(self._export_all_action)

        # ── Search window ────────────────────────────────────────────
        file_menu.addSeparator()

        search_action = QAction("&Search…", self)
        search_action.setShortcut(QKeySequence("Ctrl+Shift+F"))
        search_action.triggered.connect(self._on_open_search)
        file_menu.addAction(search_action)

        file_menu.addSeparator()

        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # ── Settings menu ────────────────────────────────────────────
        settings_menu: QMenu = bar.addMenu("&Settings")
        prefs_action = QAction("&Preferences…", self)
        prefs_action.triggered.connect(self._on_open_settings)
        settings_menu.addAction(prefs_action)

        return bar

    def _refresh_export_menu_state(self) -> None:
        """Enable export actions only when an entry is the active selection."""
        enabled = self._current_entry is not None

        # Export-all only needs the library to be non-empty.
        try:
            has_entries = bool(self._store.list_all())
        except Exception:  # noqa: BLE001
            has_entries = False
        self._export_all_action.setEnabled(has_entries)

        for fmt, act in self._export_actions.items():
            if fmt == "docx":
                # python-docx is not in pyproject.toml — Wave 1-B left this
                # as a stretch goal.  Keep the menu entry visible (so it
                # discoverable) but disable it until the dependency lands.
                act.setEnabled(False)
                act.setToolTip(
                    "DOCX export requires python-docx (not installed)."
                )
            else:
                act.setEnabled(enabled)

    def _on_open_settings(self) -> None:
        """Open the SettingsDialog.  On Save, re-apply settings-driven state."""
        dlg = SettingsDialog(parent=self, store=self._store)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            # Settings file has been written and the cache refreshed.  The
            # things we can safely re-apply at runtime are keyboard
            # shortcuts; model/language are read on the next transcribe
            # call; accent colour requires a restart (the dialog tells the
            # user this).
            self._apply_keybinds()
            self._refresh_status_bar_meta()
            self._set_status("Settings updated.")

    def _refresh_status_bar_meta(self) -> None:
        """Update the bottom-right model / language pills from current settings.

        Called immediately after the SettingsDialog commits a save so the
        indicator reflects the model and language that will be used on the
        *next* transcription — no restart needed for the text readout.
        """
        try:
            s = current_settings()
            self._model_label.setText(f"model: {s.model_size or DEFAULT_MODEL_SIZE}")
            lang_display = s.language if s.language else "auto"
            self._lang_label.setText(f"lang: {lang_display}")
        except Exception:  # noqa: BLE001
            pass

    def _on_open_search(self) -> None:
        """Open (or raise) the non-modal global Search window.

        The dialog is created once and reused on subsequent calls so it
        feels instant.  The first time we create it we also wire its
        ``search_submitted`` signal to the content-search runner — that
        connection persists across show/close cycles since the dialog
        instance is retained on ``self``.
        """
        if self._search_dialog is None:
            self._search_dialog = SearchDialog(parent=self)
            self._search_dialog.search_submitted.connect(
                self._on_global_search_submitted
            )
        if not self._search_dialog.isVisible():
            self._search_dialog.show()
        self._search_dialog.raise_()
        self._search_dialog.activateWindow()

    def _on_global_search_submitted(self, query: str) -> None:
        """Run the content search and hand results to the sidebar.

        The dialog has already closed itself by the time this slot fires
        (SearchDialog calls ``accept()`` immediately after emitting the
        signal).  Our only job is to run the search against the current
        library and hand the matching ids to the sidebar so it can swap
        the group filter to ``search:current``.
        """
        clean = (query or "").strip()
        if not clean:
            return
        try:
            entries = self._store.list_all()
            matching_ids = content_search.search_entries(clean, entries)
        except Exception as exc:  # noqa: BLE001
            log.warning("Global search failed for query %r: %s", query, exc)
            self._set_status(f"Search failed: {exc}", error=True)
            return

        # Hand the results to the sidebar, which surfaces them as the
        # ``search:current`` filter and auto-switches to LIBRARY.
        self._sidebar.apply_content_search(clean, set(matching_ids))

        # Surface a one-line status so the user gets feedback even when
        # the result set is empty (where the empty library list would
        # otherwise feel like an unresponsive UI).
        n = len(matching_ids)
        plural = "entry" if n == 1 else "entries"
        self._set_status(f'SEARCH "{clean}" — {n} matching {plural}')

    # ───────────────────────────────────────────────── export handler ────

    def _on_export(self, fmt: str) -> None:
        """Save the current entry's transcript in *fmt* to a user-chosen path."""
        entry = self._current_entry
        if entry is None:
            return

        suggested_stem = entry.name.strip() or Path(entry.source_filename).stem or "transcript"
        suggested_name = f"{_sanitise_filename(suggested_stem)}.{fmt}"

        filters = {
            "txt": "Plain text (*.txt)",
            "md":  "Markdown (*.md)",
            "srt": "SubRip subtitles (*.srt)",
            "vtt": "WebVTT subtitles (*.vtt)",
            "docx": "Word document (*.docx)",
        }
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            f"Export as {fmt.upper()}",
            str(Path.home() / suggested_name),
            filters.get(fmt, "All files (*)"),
        )
        if not path_str:
            return
        target = Path(path_str)

        text = _read_transcript(entry)
        segments = _read_segments(entry)

        try:
            if fmt == "txt":
                export_service.export_txt(text, target)
            elif fmt == "md":
                export_service.export_md(entry, text, target)
            elif fmt == "srt":
                export_service.export_srt(segments, target)
            elif fmt == "vtt":
                export_service.export_vtt(segments, target)
            else:
                # docx is gated to disabled in _refresh_export_menu_state.
                self._set_status(
                    f"{fmt.upper()} export not available.", error=True
                )
                return
            self._set_status(f"Exported to {target.name}")
        except Exception as exc:  # noqa: BLE001 — surface to user
            log.error("Export failed: %s", exc)
            self._set_status(f"Export failed: {exc}", error=True)

    def _on_export_all(self) -> None:
        """Export every transcript in the library into one combined TXT file.

        Entries are written oldest-first so the combined file reads
        chronologically (list_all returns newest-first, so we reverse).
        Missing/unreadable sidecars are included with a placeholder body
        rather than silently dropped — see export_all_txt.
        """
        try:
            entries = self._store.list_all()
        except Exception as exc:  # noqa: BLE001
            log.error("Export-all failed reading library: %s", exc)
            self._set_status(f"Export failed: {exc}", error=True)
            return

        if not entries:
            self._set_status("Nothing to export — library is empty.", error=True)
            return

        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export ALL transcripts as TXT",
            str(Path.home() / "all_transcripts.txt"),
            "Plain text (*.txt)",
        )
        if not path_str:
            return
        target = Path(path_str)

        items = [(e, _read_transcript(e)) for e in reversed(entries)]

        try:
            count = export_service.export_all_txt(items, target)
            plural = "transcript" if count == 1 else "transcripts"
            self._set_status(f"Exported {count} {plural} to {target.name}")
        except Exception as exc:  # noqa: BLE001 — surface to user
            log.error("Export-all failed: %s", exc)
            self._set_status(f"Export failed: {exc}", error=True)

    # ──────────────────────────────────────────── batch transcription ────

    def _on_batch_requested(self, wavs: list) -> None:
        """User clicked TRANSCRIBE SELECTED in the sidebar's multi-select strip.

        Builds a queue of paths and kicks off the first one.  Subsequent
        runs are scheduled by ``_on_transcription_finished``.  We do NOT
        create entry rows up-front — the existing
        ``_on_transcription_finished`` flow inserts or updates one row
        per wav, exactly as the single-file path does.
        """
        if not wavs:
            return
        if self._active_worker and self._active_worker.isRunning():
            self._set_status(
                "Transcription already running — try again when it finishes.",
                error=True,
            )
            return

        # Coerce to Paths.  WavFile objects expose .path; raw Path objects
        # are also tolerated for tests.
        paths: list[Path] = []
        for w in wavs:
            p = getattr(w, "path", None) or w
            if isinstance(p, Path):
                paths.append(p)

        if not paths:
            return

        self._batch_queue = paths
        self._batch_total = len(paths)
        self._batch_active = True

        self._update_batch_status(done=0)
        # Pop and run the first.
        self._run_next_in_batch()

    def _run_next_in_batch(self) -> None:
        """Pop one wav off the queue and start transcribing it."""
        if not self._batch_queue:
            # Queue drained — finalise batch.
            if self._batch_active:
                self._batch_active = False
                self._main_pane.set_batch_status(None)
                # Always ding at end of batch (focused or not).
                self._play_ding()
                self._set_status("Batch transcription complete.")
            return
        next_path = self._batch_queue.pop(0)
        self._start_transcription(next_path)

    def _update_batch_status(self, done: int) -> None:
        """Render the batch progress strip — done out of total."""
        if not self._batch_active or self._batch_total <= 0:
            self._main_pane.set_batch_status(None)
            return
        # ``done`` is the number of completed wavs; the currently-running
        # one counts as in-progress.  Show "next file" so the user knows
        # what's happening.
        remaining = len(self._batch_queue)
        in_flight = self._batch_total - done - remaining
        # Defensive — in_flight may be 0 between runs.
        in_flight_label = ""
        if in_flight > 0:
            in_flight_label = f" · running"
        self._main_pane.set_batch_status(
            f"BATCH: {done} OF {self._batch_total} COMPLETE{in_flight_label}"
        )

    # ──────────────────────────────────────────── search jump / seek ─────

    def _on_search_jump(self, item: object) -> None:
        """Sidebar search-result clicked.  Open the item and highlight it.

        ``item`` is either a WavFile (UNKNOWN FILES card in the DIRECTORY tab) or a
        TranscriptionEntry (LIBRARY card in the LIBRARY tab).  WavFiles behave like a
        regular file click; entries are opened and, if a search query is
        currently active, the transcript view begins an in-document
        search so the user lands on a highlighted match.
        """
        if item is None:
            return

        # WavFile path — behave like _on_file_selected.  We detect via
        # the .filename / .path attributes rather than isinstance to keep
        # the runtime types loose.
        if hasattr(item, "path") and hasattr(item, "filename"):
            self._on_file_selected(item)
            return

        # TranscriptionEntry path — open the entry, then trigger the
        # in-transcript search if there's an active query.
        if isinstance(item, TranscriptionEntry):
            self._on_entry_selected(item)
            query = self._sidebar_query()
            if query:
                # Ensure the local search bar is open so the user sees
                # the match counter alongside the highlighted text.
                self._main_pane.open_local_search()
                begin = getattr(
                    self._main_pane.transcript, "begin_search", None
                )
                if callable(begin):
                    begin(query)

    def _sidebar_query(self) -> str:
        """Return the current global search query, or '' if unavailable."""
        # The sidebar caches its current query in ``_search_query`` — we
        # access it defensively so a future refactor doesn't break us.
        return getattr(self._sidebar, "_search_query", "") or ""

    def _on_seek_requested(self, ms: int) -> None:
        """TranscriptView segment click → seek audio player (DO NOT play).

        The spec is explicit: clicking a transcript segment only moves
        the audio cursor.  The user has to press PLAY to start playback.
        """
        player_widget = self._main_pane.player
        # AudioPlayerWidget keeps its underlying service as _player; we
        # reach in deliberately rather than exposing a passthrough on the
        # widget (which would invite drift between the two seek APIs).
        underlying = getattr(player_widget, "_player", None)
        if underlying is not None and hasattr(underlying, "seek"):
            underlying.seek(int(ms))

    # ──────────────────────────────────────────── inline-edit persist ────

    def _on_edits_changed(self, edits: list) -> None:
        """TranscriptView's edit list changed → persist to .edits.json."""
        entry = self._current_entry
        if entry is None or entry.id is None:
            return
        _write_edits(entry.id, edits)

    # ──────────────────────────────────────────── notes persistence ──────

    def _on_notes_saved(self, text: str) -> None:
        """User clicked SAVE in the notes panel → persist to .notes.txt."""
        entry = self._current_entry
        if entry is None or entry.id is None:
            return
        _write_notes(entry.id, text)
        self._set_status("Notes saved.")

    # ──────────────────────────────────── library batch re-transcribe ────

    def _on_batch_re_transcribe_requested(self, entries: list) -> None:
        """User clicked RE-TRANSCRIBE SELECTED in the LIBRARY tab.

        Converts each TranscriptionEntry into its source wav path and
        feeds the list into the same batch pipeline used by the DIRECTORY
        tab's TRANSCRIBE SELECTED action.  Entries whose source wav no
        longer exists on disk are skipped with a warning.
        """
        if not entries:
            return
        if self._active_worker and self._active_worker.isRunning():
            self._set_status(
                "Transcription already running — try again when it finishes.",
                error=True,
            )
            return

        paths: list[Path] = []
        skipped: list[str] = []
        for entry in entries:
            wav_path = Path(
                getattr(entry, "source_dir", "") or ""
            ) / (getattr(entry, "source_filename", "") or "")
            if wav_path.is_file():
                paths.append(wav_path)
            else:
                skipped.append(getattr(entry, "name", str(wav_path)))

        if skipped:
            log.warning(
                "Library batch re-transcribe: skipping %d missing source(s): %s",
                len(skipped),
                ", ".join(skipped),
            )

        if not paths:
            self._set_status(
                "All selected entries have missing source files — cannot re-transcribe.",
                error=True,
            )
            return

        self._batch_queue = paths
        self._batch_total = len(paths)
        self._batch_active = True
        self._update_batch_status(done=0)
        self._run_next_in_batch()

    # ──────────────────────────────────────────── keyboard shortcuts ─────

    def _apply_keybinds(self) -> None:
        """Build (or rebuild) QShortcut instances from the persisted settings.

        Called once on construction and again whenever the SettingsDialog
        commits a save.  Old shortcuts are destroyed before new ones are
        created so a rebinding doesn't leave stale handlers behind.
        """
        # Tear down old shortcuts first.
        for sc in self._shortcuts:
            try:
                sc.setParent(None)
                sc.deleteLater()
            except RuntimeError:
                pass
        self._shortcuts.clear()

        try:
            keybinds = current_settings().keybinds
        except Exception:  # noqa: BLE001
            keybinds = {}

        dispatch = {
            "transcribe_selected": self._on_transcribe,
            "play_pause":          self._on_shortcut_play_pause,
            "seek_back_5s":        lambda: self._on_shortcut_seek_relative(-5000),
            "seek_forward_5s":     lambda: self._on_shortcut_seek_relative(+5000),
            "rename_entry":        self._on_rename_button_clicked,
            "delete_entry":        self._on_delete,
            "focus_search":        self._on_shortcut_focus_search,
            "open_settings":       self._on_open_settings,
        }

        for action_key in _ACTION_KEYS:
            seq_str = keybinds.get(action_key, "")
            handler = dispatch.get(action_key)
            if not seq_str or handler is None:
                continue
            sc = QShortcut(QKeySequence(seq_str), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)

    def _on_shortcut_play_pause(self) -> None:
        """Space-bar play/pause — toggles the audio player if enabled."""
        player_widget = self._main_pane.player
        # Use the same internal toggle the PLAY button uses so disk-
        # existence checks and source_missing emissions stay consistent.
        toggle = getattr(player_widget, "_on_toggle_clicked", None)
        if callable(toggle):
            toggle()

    def _on_shortcut_seek_relative(self, delta_ms: int) -> None:
        """Arrow-key seek — relative to current playback position."""
        player_widget = self._main_pane.player
        underlying = getattr(player_widget, "_player", None)
        if underlying is None:
            return
        current = getattr(underlying, "position_ms", 0)
        underlying.seek(max(0, int(current) + int(delta_ms)))

    def _on_shortcut_focus_search(self) -> None:
        """Ctrl+F — focus the sidebar's global search bar input."""
        search_bar = getattr(self._sidebar, "_search_bar", None)
        if search_bar is None:
            return
        # GlobalSearchBar holds the QLineEdit at ``_input``; setting focus
        # on the QWidget container would no-op since the container has no
        # focus policy of its own.
        line_edit = getattr(search_bar, "_input", None)
        if line_edit is not None:
            line_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
            try:
                line_edit.selectAll()
            except AttributeError:
                pass
        else:
            search_bar.setFocus(Qt.FocusReason.ShortcutFocusReason)

    # ──────────────────────────────────────────── ding playback ──────────

    def _play_ding(self) -> None:
        """Play the post-transcription notification sound.

        Falls back to ``QApplication.beep()`` if the bundled wav is
        missing.  Safe to call from any thread (QMediaPlayer dispatches
        internally).
        """
        if _DING_PATH.is_file():
            try:
                # Rewind so back-to-back batch endings don't get swallowed.
                self._ding_player.setPosition(0)
                self._ding_player.play()
                return
            except Exception as exc:  # noqa: BLE001
                log.warning("Ding playback failed (%s); falling back to beep.", exc)
        QApplication.beep()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_transcript(entry: TranscriptionEntry) -> str:
    """Read the transcript .txt sidecar for *entry*, returning '' on any error."""
    try:
        return Path(entry.transcript_path).read_text(encoding="utf-8")
    except Exception:
        return ""


def _segments_path_for(entry_id: int) -> Path:
    """Return the canonical segments-JSON path for an entry id."""
    return TRANSCRIPTS_DIR / f"{entry_id}.segments.json"


def _write_segments_json(entry_id: int, segments: list[dict]) -> None:
    """Persist whisper's segment timing data to a sidecar JSON file.

    Schema is intentionally a superset of the legacy ``{start, end, text}``
    shape: when present, the per-word timing list (``words``) and the
    diarisation tag (``speaker``) are preserved so karaoke highlighting
    and speaker labels survive an app restart.  Other whisper internals
    (tokens, avg_logprob, etc.) are dropped to keep the file small.

    Errors are logged but never re-raised — the .txt is the source of
    truth and a missing segments file just disables highlighting for
    that entry.
    """
    try:
        path = _segments_path_for(entry_id)
        slim: list[dict] = []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            entry: dict = {
                "start": float(seg.get("start", 0.0)),
                "end":   float(seg.get("end", 0.0)),
                "text":  str(seg.get("text", "")),
            }
            # Preserve per-word timing if present.
            words_raw = seg.get("words")
            if isinstance(words_raw, list):
                preserved_words: list[dict] = []
                for w in words_raw:
                    if not isinstance(w, dict):
                        continue
                    preserved_words.append({
                        "start": float(w.get("start", 0.0)),
                        "end":   float(w.get("end", 0.0)),
                        "text":  str(w.get("text", w.get("word", ""))),
                    })
                if preserved_words:
                    entry["words"] = preserved_words
            # Preserve diarisation tag if present.
            speaker = seg.get("speaker")
            if isinstance(speaker, str) and speaker:
                entry["speaker"] = speaker
            slim.append(entry)
        path.write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not write segments JSON for entry %s: %s", entry_id, exc
        )


def _read_segments(entry: TranscriptionEntry) -> list[dict]:
    """Read the segments-JSON sidecar for *entry*, returning [] on any error.

    The reader is intentionally tolerant: the legacy schema
    ``{start, end, text}`` and the new schema ``{..., words?, speaker?}``
    both round-trip cleanly.  Older entries from before this feature
    existed simply won't have a segments file; in that case the
    transcript view falls back to plain text with no highlighting.
    """
    if entry.id is None:
        return []
    path = _segments_path_for(entry.id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return [
            seg
            for seg in data
            if (
                isinstance(seg, dict)
                and "start" in seg
                and "end" in seg
                and "text" in seg
            )
        ]
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not read segments JSON for entry %s: %s", entry.id, exc
        )
        return []


# ---------------------------------------------------------------------------
# Inline-edits sidecar (Wave 2-B)
# ---------------------------------------------------------------------------

def _edits_path_for(entry_id: int) -> Path:
    """Return the canonical edits-JSON path for an entry id."""
    return TRANSCRIPTS_DIR / f"{entry_id}.edits.json"


def _read_edits(entry: TranscriptionEntry) -> list[dict]:
    """Read the edits-JSON sidecar for *entry*, returning [] on any error.

    Edit schema (per W2-B):
      ``{"type": "strikeout", "char_start": int, "char_end": int}``
      ``{"type": "addition",  "anchor_char": int, "text": str}``

    Errors are tolerated silently — a missing or corrupt edits file is
    indistinguishable from "no edits yet" for UI purposes.
    """
    if entry.id is None:
        return []
    path = _edits_path_for(entry.id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return [edit for edit in data if isinstance(edit, dict)]
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not read edits JSON for entry %s: %s", entry.id, exc
        )
        return []


def _write_edits(entry_id: int, edits: list[dict]) -> None:
    """Persist the inline-edits list to ``<APP_DATA>/transcripts/{id}.edits.json``.

    Errors are logged but never re-raised — the .txt is the source of
    truth and a failed edits-save just loses the edit overlay until the
    next successful write.
    """
    try:
        path = _edits_path_for(entry_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        slim = [edit for edit in edits if isinstance(edit, dict)]
        path.write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not write edits JSON for entry %s: %s", entry_id, exc
        )


# ---------------------------------------------------------------------------
# Notes sidecar (File-Management patch)
# ---------------------------------------------------------------------------

def _notes_path_for(entry_id: int) -> Path:
    """Return the canonical notes path for an entry id."""
    return TRANSCRIPTS_DIR / f"{entry_id}.notes.txt"


def _read_notes(entry: TranscriptionEntry) -> str:
    """Read the notes sidecar for *entry*, returning '' on any error.

    The notes file is a plain UTF-8 text file stored at
    ``<APP_DATA>/transcripts/{id}.notes.txt``.  Missing files silently
    return an empty string (the entry simply has no notes yet).
    """
    if entry.id is None:
        return ""
    path = _notes_path_for(entry.id)
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not read notes for entry %s: %s", entry.id, exc
        )
        return ""


def _write_notes(entry_id: int, text: str) -> None:
    """Persist notes text to ``<APP_DATA>/transcripts/{id}.notes.txt``.

    Errors are logged but never re-raised — a failed notes-save just
    loses the current text until the next successful write.
    """
    try:
        path = _notes_path_for(entry_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Could not write notes for entry %s: %s", entry_id, exc
        )


# ---------------------------------------------------------------------------
# Filename helpers
# ---------------------------------------------------------------------------

def _sanitise_filename(name: str) -> str:
    """Strip characters that would be problematic in a save path.

    Used to pre-fill the QFileDialog with a sensible default name. The
    user can edit further; this is just to avoid the dialog opening with
    an invalid path on Windows.
    """
    bad_chars = '<>:"/\\|?*\n\r\t'
    out = "".join("_" if c in bad_chars else c for c in name)
    return out.strip().rstrip(".") or "transcript"


# ---------------------------------------------------------------------------
# HANDOFF (Wave 3-A — Main window integration)
# ---------------------------------------------------------------------------
# Files touched by this wave:
#   - tp_transcriber/ui/main_window.py     (this file — substantial integration)
#   - tp_transcriber/app.py                (touched current_settings() at boot)
#   - tp_transcriber/settings.py           (added enable_diarisation field)
#   - tp_transcriber/ui/widgets/settings_dialog.py
#         (added "Speaker labels (experimental)" checkbox to General tab)
#
# Ding asset:
#   - The spec asks for assets/ding.wav.  This sandbox could not produce a
#     binary file (no Python interpreter available during build), so the
#     asset was NOT created.  The code falls back to QApplication.beep()
#     transparently — a real ding.wav dropped into the assets/ folder
#     later will be picked up on next launch.
#
# Sidebar private attribute reach-through:
#   - _on_shortcut_focus_search reads ``Sidebar._search_bar``;
#   - _sidebar_query reads ``Sidebar._search_query``;
#   - _on_shortcut_play_pause reads ``AudioPlayerWidget._on_toggle_clicked``;
#   - _on_seek_requested and _on_shortcut_seek_relative read
#     ``AudioPlayerWidget._player`` to reach the AudioPlayer service.
#   All are deliberately guarded with getattr/None checks so a future
#   refactor to public APIs degrades gracefully.
#
# Inline-edit persistence contract:
#   - Edits live at <APP_DATA>/transcripts/{id}.edits.json.
#   - _present_entry() encapsulates the canonical W2-B sequence:
#         show_entry(...) → set_edits(saved_edits)
#     Every direct ``main_pane.show_entry`` call was migrated to use
#     this helper.  If a future contributor adds a new show_entry call
#     site, it MUST go through _present_entry or saved edits will be
#     silently lost on re-open.
#   - Re-transcription clears the edits sidecar because edit char
#     positions reference the OLD segment layout.
#
# Batch transcription:
#   - _batch_queue holds the remaining wavs; _batch_total preserves the
#     original count for the BATCH status string.
#   - Failures advance the queue (one bad file does not abort the batch).
#   - Ding plays at the end of every batch, regardless of focus.
#
# Diarisation toggle:
#   - Settings.enable_diarisation drives TranscriptionWorker's optional
#     pyannote post-processing step.  Wave 1-G's diarisation_service
#     handles the "pyannote not installed" case with a silent no-op.
#     A one-time toast directing the user to install pyannote is NOT
#     yet wired (deferred — needs a separate "first time enabled,
#     pyannote missing" detection path).


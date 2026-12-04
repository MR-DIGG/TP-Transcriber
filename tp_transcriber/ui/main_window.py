"""The TP Transcriber window: drop recordings in, get transcripts out.

One screen that moves through three states:

* **Ready**: nothing added yet, a big "Drop a recording here" area.
* **Working**: the file list with a tick as each finishes, the words appearing
  as they're heard, and a status bar with progress, time left and Stop.
* **Done**: the transcript with Copy all, Open file, Show in folder and
  Transcribe another.

The settings panel on the right (gear button) holds quality, save-as format,
language, where to save, and the "Connect to Truly" switch.
"""

from __future__ import annotations

import html
import logging
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.config import (
    APP_DISPLAY_NAME,
    AUDIO_EXTENSIONS,
    FORMAT_LABELS,
    LANGUAGES,
    QUALITY_LABELS,
    QUALITY_MODELS,
)
from tp_transcriber.core import settings as settings_store
from tp_transcriber.core.engine import Engine, Job
from tp_transcriber.core.formats import short_clock
from tp_transcriber.ui.theme import palette

log = logging.getLogger(__name__)

AUDIO_FILTER = "Recordings (" + " ".join(f"*{e}" for e in AUDIO_EXTENSIONS) + ")"


def _time_left(secs: Optional[float]) -> str:
    if secs is None:
        return ""
    if secs < 60:
        return "under a minute left"
    m = int(secs // 60) + 1
    return f"about {m} min left"


def show_in_folder(path: Path) -> None:
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{path}"')  # noqa: S603,S607
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class EngineBridge(QObject):
    """Moves engine events (from its background thread) onto the window's thread."""

    event = Signal(str, object)

    def __init__(self, engine: Engine) -> None:
        super().__init__()
        engine.listen(lambda kind, job: self.event.emit(kind, job))


class MainWindow(QMainWindow):
    truly_toggled = Signal(bool)

    def __init__(self, engine: Engine, settings: settings_store.Settings,
                 truly_status: Callable[[], str] = lambda: "") -> None:
        super().__init__()
        self.engine = engine
        self.settings = settings
        self._truly_status = truly_status
        self._jobs: list[Job] = []
        self._items: dict[int, QTreeWidgetItem] = {}
        self._shown_job: Optional[Job] = None
        self._shown_count = 0
        self._background_session = False  # started by Truly; close hides

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(1040, 680)
        self.setMinimumSize(760, 480)
        self.setAcceptDrops(True)

        self._bridge = EngineBridge(engine)
        self._bridge.event.connect(self._on_engine_event)

        root = QWidget(objectName="Root")
        self.setCentralWidget(root)
        col = QVBoxLayout(root)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_drop_page())
        self.stack.addWidget(self._build_list_page())
        body.addWidget(self.stack, 1)
        self.side = self._build_side_panel()
        body.addWidget(self.side)
        col.addLayout(body, 1)
        col.addWidget(self._build_status_bar())

        self.side.setVisible(self.settings.settings_panel_open)
        self.gear.setChecked(self.settings.settings_panel_open)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._refresh_status)
        self._tick.start(1000)
        self._refresh_all()

    # ── building ───────────────────────────────────────────────────────
    def _build_top_bar(self) -> QWidget:
        bar = QFrame(objectName="TopBar")
        bar.setFixedHeight(44)
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 0, 10, 0)
        row.setSpacing(8)
        row.addWidget(QLabel(APP_DISPLAY_NAME, objectName="AppTitle"))
        row.addStretch(1)
        self.add_btn = QPushButton("+ Add files")
        self.add_btn.clicked.connect(self.choose_files)
        self.start_btn = QPushButton("Transcribe", objectName="Primary")
        self.start_btn.clicked.connect(self.start_all)
        self.stop_btn = QPushButton("Stop", objectName="Danger")
        self.stop_btn.clicked.connect(self.stop_all)
        self.gear = QPushButton("⚙", objectName="Icon")
        self.gear.setCheckable(True)
        self.gear.setToolTip("Settings")
        self.gear.setAccessibleName("Settings")
        self.gear.toggled.connect(self._toggle_side)
        for w in (self.add_btn, self.start_btn, self.stop_btn, self.gear):
            row.addWidget(w)
        return bar

    def _build_drop_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 24, 24, 24)
        self.drop_zone = QFrame(objectName="DropZone")
        inner = QVBoxLayout(self.drop_zone)
        inner.setAlignment(Qt.AlignCenter)
        inner.setSpacing(10)
        arrow = QLabel("⤓")
        arrow.setStyleSheet(f"font-size: 40px; color: {palette.ACCENT};")
        arrow.setAlignment(Qt.AlignCenter)
        title = QLabel("Drop a recording here", objectName="DropTitle")
        title.setAlignment(Qt.AlignCenter)
        hint = QLabel("WAV, MP3, M4A, OGG, FLAC, or the sound from an MP4 or MOV video.\n"
                      "Drop several to do them one after another. Everything stays on this PC.",
                      objectName="DropHint")
        hint.setAlignment(Qt.AlignCenter)
        choose = QPushButton("Choose file", objectName="Primary")
        choose.setMinimumHeight(38)
        choose.clicked.connect(self.choose_files)
        inner.addWidget(arrow)
        inner.addWidget(title)
        inner.addWidget(hint)
        inner.addSpacing(6)
        inner.addWidget(choose, 0, Qt.AlignCenter)
        outer.addWidget(self.drop_zone)
        return page

    def _build_list_page(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["File", "Length", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Interactive)
        hdr.resizeSection(2, 220)
        self.tree.setFixedHeight(60)
        self.tree.currentItemChanged.connect(self._on_select)
        col.addWidget(self.tree)

        head = QHBoxLayout()
        head.setContentsMargins(14, 10, 14, 8)
        head.setSpacing(6)
        self.text_label = QLabel("TEXT", objectName="SectionLabel")
        head.addWidget(self.text_label)
        head.addStretch(1)
        self.copy_btn = QPushButton("Copy all", objectName="Ghost")
        self.copy_btn.clicked.connect(self.copy_all)
        self.open_btn = QPushButton("Open file", objectName="Ghost")
        self.open_btn.clicked.connect(self.open_file)
        self.folder_btn = QPushButton("Show in folder", objectName="Ghost")
        self.folder_btn.clicked.connect(self.reveal_file)
        self.again_btn = QPushButton("Transcribe another", objectName="Ghost")
        self.again_btn.clicked.connect(self.transcribe_another)
        for b in (self.copy_btn, self.open_btn, self.folder_btn, self.again_btn):
            head.addWidget(b)
        col.addLayout(head)

        self.text = QPlainTextEdit(objectName="Transcript")
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("The words appear here as they're heard.")
        col.addWidget(self.text, 1)
        return page

    def _seg_group(self, options: dict[str, str], current: str,
                   on_pick: Callable[[str], None]) -> QWidget:
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        group = QButtonGroup(box)
        group.setExclusive(True)
        for i, (key, label) in enumerate(options.items()):
            b = QPushButton(label, objectName="Seg")
            b.setCheckable(True)
            b.setChecked(key == current)
            b.clicked.connect(lambda _=False, k=key: on_pick(k))
            group.addButton(b)
            grid.addWidget(b, 0, i)
        box._group = group  # keep a reference
        return box

    def _build_side_panel(self) -> QWidget:
        side = QFrame(objectName="Side")
        side.setFixedWidth(270)
        col = QVBoxLayout(side)
        col.setContentsMargins(16, 14, 16, 14)
        col.setSpacing(8)

        col.addWidget(QLabel("SETTINGS", objectName="SectionLabel"))
        col.addWidget(QLabel("Quality", objectName="Dim"))
        col.addWidget(self._seg_group(QUALITY_LABELS, self.settings.quality, self._set_quality))
        self.quality_note = QLabel(objectName="Note")
        self.quality_note.setWordWrap(True)
        col.addWidget(self.quality_note)

        col.addSpacing(4)
        col.addWidget(QLabel("Save as", objectName="Dim"))
        col.addWidget(self._seg_group(FORMAT_LABELS, self.settings.save_format, self._set_format))

        col.addSpacing(4)
        col.addWidget(QLabel("Language", objectName="Dim"))
        self.lang_box = QComboBox()
        for code, label in LANGUAGES:
            self.lang_box.addItem(label, code)
        idx = max(0, self.lang_box.findData(self.settings.language))
        self.lang_box.setCurrentIndex(idx)
        self.lang_box.currentIndexChanged.connect(self._set_language)
        col.addWidget(self.lang_box)

        col.addSpacing(4)
        col.addWidget(QLabel("Save to", objectName="Dim"))
        self.where_box = QComboBox()
        self.where_box.addItem("Next to the recording", None)
        self.where_box.addItem("One folder…", "pick")
        if self.settings.save_folder:
            self.where_box.insertItem(1, self.settings.save_folder, self.settings.save_folder)
            self.where_box.setCurrentIndex(1)
        self.where_box.activated.connect(self._set_where)
        col.addWidget(self.where_box)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {palette.BORDER};")
        col.addSpacing(6)
        col.addWidget(line)
        col.addSpacing(6)

        self.truly_box = QCheckBox("Connect to Truly")
        self.truly_box.setChecked(self.settings.truly_enabled)
        self.truly_box.toggled.connect(self.truly_toggled.emit)
        col.addWidget(self.truly_box)
        self.truly_note = QLabel(objectName="Note")
        self.truly_note.setWordWrap(True)
        col.addWidget(self.truly_note)

        col.addStretch(1)
        return side

    def _build_status_bar(self) -> QWidget:
        bar = QFrame(objectName="Status")
        bar.setFixedHeight(30)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(14)
        self.status_text = QLabel()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(150)
        self.status_right = QLabel()
        row.addWidget(self.status_text)
        row.addWidget(self.progress)
        row.addStretch(1)
        row.addWidget(self.status_right)
        self.status_bar = bar
        return bar

    # ── settings ───────────────────────────────────────────────────────
    def _save_settings(self) -> None:
        try:
            settings_store.save(self.settings)
        except OSError as exc:
            log.warning("couldn't save settings: %s", exc)
        self._refresh_notes()

    def _set_quality(self, key: str) -> None:
        self.settings.quality = key
        self._save_settings()

    def _set_format(self, key: str) -> None:
        self.settings.save_format = key
        self._save_settings()

    def _set_language(self, _i: int) -> None:
        self.settings.language = self.lang_box.currentData()
        self._save_settings()

    def _set_where(self, _i: int) -> None:
        data = self.where_box.currentData()
        if data == "pick":
            start = self.settings.save_folder or str(Path.home() / "Documents")
            folder = QFileDialog.getExistingDirectory(self, "Save transcripts in", start)
            if folder:
                self.settings.save_folder = folder
                # one remembered folder entry, just above "One folder…"
                if self.where_box.count() == 3:
                    self.where_box.removeItem(1)
                self.where_box.insertItem(1, folder, folder)
                self.where_box.setCurrentIndex(1)
            else:
                self.where_box.setCurrentIndex(1 if self.settings.save_folder else 0)
                return
        else:
            self.settings.save_folder = data
        self._save_settings()

    def _toggle_side(self, on: bool) -> None:
        self.side.setVisible(on)
        self.settings.settings_panel_open = on
        self._save_settings()

    def set_truly_checked(self, on: bool) -> None:
        self.truly_box.blockSignals(True)
        self.truly_box.setChecked(on)
        self.truly_box.blockSignals(False)
        self._refresh_notes()

    def _refresh_notes(self) -> None:
        model = QUALITY_MODELS[self.settings.quality]
        self.quality_note.setText({
            "fast": f"Quickest, good for clear voice memos ({model} model).",
            "balanced": f"More accurate, about 2 to 3 times slower than Fast ({model} model).",
            "accurate": f"Best for hard audio, but slow on this PC ({model} model).",
        }[self.settings.quality])
        self.truly_note.setText(self._truly_status())

    # ── adding files ───────────────────────────────────────────────────
    def choose_files(self) -> None:
        start = str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(self, "Choose recordings", start,
                                                AUDIO_FILTER + ";;All files (*)")
        self.add_files([Path(f) for f in files])

    def add_files(self, paths: list[Path]) -> None:
        added = 0
        skipped = []
        for p in paths:
            p = Path(p)
            if p.is_dir():
                continue
            if p.suffix.lower() not in AUDIO_EXTENSIONS:
                skipped.append(p.name)
                continue
            if any(j.path == p and j.status in ("ready", "waiting", "working")
                   for j in self._jobs):
                continue
            job = Job(path=p, quality=self.settings.quality)
            job.status = "ready"
            self._add_row(job)
            added += 1
        if skipped:
            QMessageBox.information(
                self, APP_DISPLAY_NAME,
                "These aren't recordings TP can read, so they were left out:\n\n"
                + "\n".join(skipped[:10]),
            )
        if added:
            last = self._jobs[-1]
            self.tree.setCurrentItem(self._items[last.id])
        self._refresh_all()

    def _add_row(self, job: Job) -> None:
        self._jobs.append(job)
        item = QTreeWidgetItem(self.tree, [job.name, short_clock(job.duration), ""])
        item.setToolTip(0, str(job.path))
        self._items[job.id] = item
        self._paint_row(job)

    # ── running ────────────────────────────────────────────────────────
    def start_all(self) -> None:
        s = self.settings
        for job in self._jobs:
            if job.status != "ready":
                continue
            job.quality = s.quality
            job.model = QUALITY_MODELS[s.quality]
            job.language = s.language
            job.fmt = s.save_format
            job.folder = Path(s.save_folder) if s.save_folder else None
            job.status = "waiting"
            self.engine.add(job)
        self._refresh_all()

    def stop_all(self) -> None:
        self.engine.stop_all()
        self._refresh_all()

    def transcribe_another(self) -> None:
        """Clear finished recordings from the list (their files stay)."""
        keep = [j for j in self._jobs if j.status in ("ready", "waiting", "working")]
        for j in self._jobs:
            if j not in keep:
                item = self._items.pop(j.id, None)
                if item is not None:
                    self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
        self._jobs = keep
        self.engine.forget_finished()
        if not self._jobs:
            self._show_job(None)
            self.choose_files()
        self._refresh_all()

    def _on_engine_event(self, kind: str, job: Job) -> None:
        if job.id not in self._items:
            if job.origin == "truly" and kind == "queued":
                self._add_row(job)  # Truly's recordings show up in the list too
            else:
                return
        self._paint_row(job)
        if kind == "started":
            self.tree.setCurrentItem(self._items[job.id])
        if job is self._shown_job:
            if kind == "segment":
                for seg in job.segments[self._shown_count:]:
                    self.text.appendHtml(self._line(seg))
                self._shown_count = len(job.segments)
            elif kind in ("done", "failed", "stopped", "started"):
                self._show_job(job)
        self._refresh_all()

    # ── showing ────────────────────────────────────────────────────────
    @staticmethod
    def _line(seg) -> str:
        start, _end, text = seg
        stamp = short_clock(start).rjust(7).replace(" ", "&nbsp;")
        return (f'<span style="color:{palette.TEXT_MUTE}; font-family:Consolas,'
                f'\'DejaVu Sans Mono\',monospace; font-size:12px;">{stamp}</span>'
                f"&nbsp;&nbsp;&nbsp;{html.escape(text)}")

    def _status_words(self, job: Job) -> tuple[str, str, str]:
        """(mark, words, colour) for the Status column."""
        if job.status == "ready":
            return "○", "Ready", palette.TEXT_DIM
        if job.status == "waiting":
            return "○", "Waiting", palette.TEXT_DIM
        if job.status == "working":
            if job.stage == "downloading":
                return "●", "Downloading the model (first time only)", palette.WORKING
            if job.stage in ("loading", ""):
                return "●", "Getting ready…", palette.WORKING
            return "●", f"Working · {int(job.fraction * 100)}%", palette.WORKING
        if job.status == "done":
            return "✓", f"Done · {job.word_count:,} words", palette.GOOD
        if job.status == "stopped":
            return "■", "Stopped", palette.TEXT_DIM
        return "✕", f"Couldn't: {job.error}", palette.BAD

    def _paint_row(self, job: Job) -> None:
        item = self._items.get(job.id)
        if item is None:
            return
        mark, words, colour = self._status_words(job)
        from PySide6.QtGui import QBrush, QColor

        item.setText(0, f"{mark}  {job.name}")
        item.setForeground(0, QBrush(QColor(palette.TEXT)))
        item.setText(1, short_clock(job.duration))
        item.setText(2, words)
        item.setToolTip(2, words)
        item.setForeground(2, QBrush(QColor(colour)))

    def _on_select(self, cur: Optional[QTreeWidgetItem], _prev) -> None:
        job = next((j for j in self._jobs if self._items.get(j.id) is cur), None)
        self._show_job(job)

    def _show_job(self, job: Optional[Job]) -> None:
        self._shown_job = job
        self._shown_count = 0
        self.text.clear()
        if job is None:
            self.text_label.setText("TEXT")
        else:
            self.text_label.setText(f"TEXT · {job.path.stem.upper()}")
            if job.segments:
                for seg in job.segments:
                    self.text.appendHtml(self._line(seg))
                self._shown_count = len(job.segments)
            elif job.status == "failed":
                self.text.setPlainText(f"Couldn't transcribe {job.name}: {job.error}.")
            elif job.status == "ready":
                self.text.setPlainText("Press Transcribe to start.")
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        job = self._shown_job
        has_text = bool(job and job.segments)
        has_file = bool(job and job.output and job.output.exists())
        self.copy_btn.setEnabled(has_text)
        self.open_btn.setEnabled(has_file)
        self.folder_btn.setEnabled(has_file)
        busy = self.engine.busy()
        ready = any(j.status == "ready" for j in self._jobs)
        self.start_btn.setEnabled(ready)
        self.start_btn.setText(
            "Transcribe all" if sum(j.status == "ready" for j in self._jobs) > 1 else "Transcribe"
        )
        self.stop_btn.setVisible(busy)
        self.again_btn.setEnabled(any(j.status in ("done", "failed", "stopped")
                                      for j in self._jobs))

    def _refresh_all(self) -> None:
        self.stack.setCurrentIndex(1 if self._jobs else 0)
        rows = max(1, len(self._jobs))
        self.tree.setFixedHeight(min(36 + rows * 31, 230))
        self._refresh_buttons()
        self._refresh_status()
        self._refresh_notes()

    def _refresh_status(self) -> None:
        jobs = self._jobs
        cur = next((j for j in jobs if j.status == "working"), None)
        done = sum(j.status == "done" for j in jobs)
        total = sum(j.status != "ready" for j in jobs)
        busy = cur is not None or any(j.status == "waiting" for j in jobs)
        self.status_bar.setProperty("busy", "true" if busy else "false")
        self.status_bar.style().unpolish(self.status_bar)
        self.status_bar.style().polish(self.status_bar)
        self.progress.setVisible(busy)
        if cur:
            self.status_text.setText(
                f"{done} of {total} done · working on {cur.name} · {int(cur.fraction * 100)}%"
                if total > 1 else f"Working on {cur.name} · {int(cur.fraction * 100)}%"
            )
            self.progress.setValue(int(cur.fraction * 1000))
            left = cur.seconds_left() or 0.0
            left += sum(j.estimate_total() for j in jobs if j.status == "waiting")
            self.status_right.setText(_time_left(left))
        elif busy:
            self.status_text.setText("Starting…")
            self.progress.setValue(0)
            self.status_right.setText("")
        elif not jobs:
            self.status_text.setText("Ready")
            self.status_right.setText("Transcripts are saved "
                                      + ("next to each recording" if not self.settings.save_folder
                                         else f"in {self.settings.save_folder}"))
        else:
            ready = sum(j.status == "ready" for j in jobs)
            if ready and not total:
                self.status_text.setText(f"{ready} ready · press Transcribe")
            else:
                self.status_text.setText(f"{done} of {total} done")
            last = next((j for j in reversed(jobs) if j.output), None)
            self.status_right.setText(f"Saved as {last.output.name}" if last else "")

    # ── done-screen buttons ────────────────────────────────────────────
    def copy_all(self) -> None:
        job = self._shown_job
        if job and job.segments:
            QGuiApplication.clipboard().setText(job.text.strip())
            self.status_right.setText("Copied")

    def open_file(self) -> None:
        job = self._shown_job
        if job and job.output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output)))

    def reveal_file(self) -> None:
        job = self._shown_job
        if job and job.output:
            show_in_folder(job.output)

    # ── window behaviour ───────────────────────────────────────────────
    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.drop_zone.setProperty("hot", "true")
            self.drop_zone.style().polish(self.drop_zone)

    def dragLeaveEvent(self, e):  # noqa: N802
        self.drop_zone.setProperty("hot", "false")
        self.drop_zone.style().polish(self.drop_zone)

    def dropEvent(self, e):  # noqa: N802
        self.dragLeaveEvent(e)
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        self.add_files(paths)

    def set_background_session(self, on: bool) -> None:
        self._background_session = on

    def allow_close(self) -> None:
        """The app is quitting on purpose: close without asking."""
        self._background_session = False
        self._closing = True

    def closeEvent(self, e):  # noqa: N802
        if getattr(self, "_closing", False):
            e.accept()
            return
        if self._background_session:
            # Truly started TP: hide back to the tray, keep serving her.
            e.ignore()
            self.hide()
            return
        if self.engine.busy():
            answer = QMessageBox.question(
                self, APP_DISPLAY_NAME,
                "TP is still transcribing. Stop and close?\n"
                "Transcripts already saved are kept.",
            )
            if answer != QMessageBox.Yes:
                e.ignore()
                return
            self.engine.stop_all()
        e.accept()

    def bring_to_front(self) -> None:
        self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.raise_()
        self.activateWindow()


"""library_stats.py — compact library summary badge for the sidebar.

Displays a single-line stat strip:
    73 ENTRIES · 41H 12M · 287K WORDS · 4.2GB

Visual contract
---------------
- 1px border in BORDER colour, sharp 90° corners, no radius.
- 8px horizontal padding, 4px vertical padding.
- JetBrains Mono 10px, TEXT_DIM colour.
- Stats separated by the · (U+00B7) middot.
- Numbers truncated: raw below 10 000; K suffix up to 999 999; M beyond that.
- Duration: "4H 12M" if ≥ 1 h, else "42M" (always integer minutes).
- Disk: "320MB" / "4.2GB".

Public API
----------
    LibraryStats(parent=None)
    LibraryStats.refresh(store: EntryStore) -> None

Wave 2-C integration
--------------------
Wave 2-C imports this class, instantiates it in the sidebar's DIRECTORY
section beneath the BROWSE button, and calls ``refresh(self._store)`` after
every sidebar refresh.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QWidget,
)

from tp_transcriber.ui.theme import palette
from tp_transcriber.config import TRANSCRIPTS_DIR

if TYPE_CHECKING:
    from tp_transcriber.models.db import EntryStore

# ---------------------------------------------------------------------------
# Formatting helpers (module-private)
# ---------------------------------------------------------------------------

_MIDDOT = "·"


def _fmt_count(n: int) -> str:
    """Format an integer with K/M suffix, raw below 10 000."""
    if n < 10_000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1_000:.1f}K".rstrip("0").rstrip(".")
    return f"{n / 1_000_000:.1f}M".rstrip("0").rstrip(".")


def _fmt_duration(total_sec: float) -> str:
    """Format seconds as '4H 12M' (≥1 h) or '42M' (<1 h)."""
    total_minutes = max(0, int(total_sec // 60))
    hours, minutes = divmod(total_minutes, 60)
    if hours:
        return f"{hours}H {minutes:02d}M"
    return f"{minutes}M"


def _fmt_bytes(total_bytes: int) -> str:
    """Format bytes as 'X.XMB' or 'X.XGB'."""
    mb = total_bytes / (1024 * 1024)
    if mb < 1024:
        if mb < 10:
            return f"{mb:.1f}MB"
        return f"{mb:.0f}MB"
    gb = mb / 1024
    if gb < 10:
        return f"{gb:.1f}GB"
    return f"{gb:.0f}GB"


def _disk_usage(transcripts_dir: Path, max_files: int = 1000) -> int:
    """Sum file sizes under *transcripts_dir* (*.txt + *.segments.json).

    Capped at *max_files* to keep v1 refresh O(n) bounded.
    """
    if not transcripts_dir.exists():
        return 0
    total = 0
    count = 0
    for pattern in ("*.txt", "*.segments.json"):
        for p in transcripts_dir.glob(pattern):
            try:
                total += p.stat().st_size
            except OSError:
                pass
            count += 1
            if count >= max_files:
                return total
    return total


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------

class LibraryStats(QWidget):
    """Compact stats badge: '73 ENTRIES · 41H 12M · 287K WORDS · 4.2GB'.

    Embed in the sidebar's DIRECTORY section. Call ``refresh(store)`` whenever
    the entry list changes so the numbers stay current.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # --- stylesheet: 1px border, sharp corners, controlled padding ------
        self.setObjectName("LibraryStats")
        self.setStyleSheet(
            f"""
            #LibraryStats {{
                background: transparent;
                border: 1px solid {palette.BORDER};
                border-radius: 0;
            }}
            """
        )

        # --- label -----------------------------------------------------------
        self._label = QLabel("", self)
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._label.setStyleSheet(
            f"""
            QLabel {{
                color: {palette.TEXT_DIM};
                background: transparent;
                border: none;
                padding: 0;
            }}
            """
        )
        self._apply_font()

        # --- layout ----------------------------------------------------------
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        layout.addWidget(self._label)
        self.setLayout(layout)

    # ------------------------------------------------------------------
    # Font setup — JetBrains Mono 10px, with Inter fallback
    # ------------------------------------------------------------------

    def _apply_font(self) -> None:
        families = QFontDatabase.families()
        mono = "JetBrains Mono" if "JetBrains Mono" in families else "Courier New"
        font = QFont(mono, 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self._label.setFont(font)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def refresh(self, store: "EntryStore") -> None:
        """Recompute all stats from *store* and repaint the label.

        Called by Wave 2-C (sidebar) after every entry-list change.
        Safe to call from the main thread; does a synchronous disk scan
        capped at 1 000 files.
        """
        entries = store.list_all()

        count = len(entries)

        total_sec: float = sum(
            e.duration_sec
            for e in entries
            if e.duration_sec is not None
        )

        total_words: int = sum(
            e.word_count
            for e in entries
            if e.word_count is not None
        )

        disk = _disk_usage(TRANSCRIPTS_DIR)

        # Build the display string.
        parts = [
            f"{_fmt_count(count)} ENTRIES",
            _fmt_duration(total_sec),
            f"{_fmt_count(total_words)} WORDS",
            _fmt_bytes(disk),
        ]
        self._label.setText(f" {_MIDDOT} ".join(parts))


# ---------------------------------------------------------------------------
# DirectoryStats — compact stats badge for the DIRECTORY tab
# ---------------------------------------------------------------------------

class DirectoryStats(QWidget):
    """Compact stats badge for the DIRECTORY section.

    Displays a single-line strip reflecting all WAV files in the current
    directory:

        3 FILES · 1H 23M · 45.2MB

    Embed in the sidebar's DIRECTORY page.  Call ``refresh(files)`` whenever
    the file list changes so the numbers stay current.

    Visual contract: identical to :class:`LibraryStats` — same font, border,
    padding and colour tokens so both sections feel part of the same system.

    Public API
    ----------
        DirectoryStats(parent=None)
        DirectoryStats.refresh(files: list) -> None
            Accepts any list of objects that expose ``.duration_sec``
            (float | None) and ``.size_bytes`` (int | None) attributes.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setObjectName("DirectoryStats")
        self.setStyleSheet(
            f"""
            #DirectoryStats {{
                background: transparent;
                border: 1px solid {palette.BORDER};
                border-radius: 0;
            }}
            """
        )

        self._label = QLabel("", self)
        self._label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._label.setStyleSheet(
            f"""
            QLabel {{
                color: {palette.TEXT_DIM};
                background: transparent;
                border: none;
                padding: 0;
            }}
            """
        )
        self._apply_font()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        layout.addWidget(self._label)
        self.setLayout(layout)

    def _apply_font(self) -> None:
        families = QFontDatabase.families()
        mono = "JetBrains Mono" if "JetBrains Mono" in families else "Courier New"
        font = QFont(mono, 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self._label.setFont(font)

    def refresh(self, files: list) -> None:
        """Recompute stats from *files* and repaint the label.

        Args:
            files: Any list whose items expose ``.duration_sec`` (float | None)
                   and ``.size_bytes`` (int | None).  Typically a list of
                   ``WavFile`` objects from ``audio_scanner.scan()``.
        """
        count = len(files)

        total_sec: float = sum(
            getattr(f, "duration_sec", None) or 0.0
            for f in files
        )

        total_bytes: int = sum(
            int(getattr(f, "size_bytes", None) or 0)
            for f in files
        )

        parts = [
            f"{_fmt_count(count)} {'FILE' if count == 1 else 'FILES'}",
            _fmt_duration(total_sec),
            _fmt_bytes(total_bytes),
        ]
        self._label.setText(f" {_MIDDOT} ".join(parts))


# ---------------------------------------------------------------------------
# __main__ harness — fake EntryStore for visual testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import random
    from dataclasses import dataclass, field
    from datetime import datetime
    from typing import Optional

    # Minimal stub that looks like EntryStore to LibraryStats.
    @dataclass
    class _FakeEntry:
        name: str
        source_filename: str
        source_dir: str
        transcript_path: str
        id: Optional[int] = None
        file_hash: Optional[str] = None
        duration_sec: Optional[float] = None
        language: Optional[str] = None
        model_size: Optional[str] = None
        word_count: Optional[int] = None
        status: str = "linked"
        created_at: Optional[datetime] = None
        updated_at: Optional[datetime] = None

    class _FakeStore:
        """Synthetic dataset: 73 entries, ~41 h audio, ~287k words."""

        def __init__(self) -> None:
            rng = random.Random(42)
            self._entries: list[_FakeEntry] = []
            for i in range(73):
                self._entries.append(
                    _FakeEntry(
                        name=f"Recording {i + 1}",
                        source_filename=f"recording_{i + 1:03d}.wav",
                        source_dir="/tmp/recordings",
                        transcript_path=f"/tmp/transcripts/{i + 1}.txt",
                        id=i + 1,
                        duration_sec=rng.uniform(60, 5400),   # 1min – 90min
                        word_count=rng.randint(500, 8000),
                        status="linked",
                    )
                )

        def list_all(self) -> list[_FakeEntry]:  # type: ignore[return]
            return self._entries

    # --- Qt bootstrap -------------------------------------------------------
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Dark-mode palette so the widget reads correctly without loading the full
    # QSS file.
    from PySide6.QtGui import QPalette, QColor

    dark = QPalette()
    dark.setColor(QPalette.ColorRole.Window, QColor(palette.BG_DEEP))
    dark.setColor(QPalette.ColorRole.WindowText, QColor(palette.TEXT))
    dark.setColor(QPalette.ColorRole.Base, QColor(palette.BG_SURFACE))
    app.setPalette(dark)

    # --- Container to give the widget breathing room ------------------------
    from PySide6.QtWidgets import QVBoxLayout

    container = QWidget()
    container.setStyleSheet(f"background: {palette.BG_DEEP};")
    container.setWindowTitle("LibraryStats — visual harness")
    container.resize(600, 80)

    vbox = QVBoxLayout(container)
    vbox.setContentsMargins(24, 24, 24, 24)

    stats = LibraryStats()
    store = _FakeStore()
    stats.refresh(store)

    vbox.addWidget(stats)
    vbox.addStretch()

    container.show()
    sys.exit(app.exec())

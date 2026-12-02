"""FileCard — a single card representing one WavFile in the sidebar FILES section.

Visual structure (280px wide card):
  ┌──────────────────────────────────────────┐
  │ recording_03.wav                      ▣  │   ← CardTitle (mono) + glyph
  │ 00:42 · 4.1 MB                           │   ← CardMeta (dim mono)
  └──────────────────────────────────────────┘

States:
  - Normal:   1px transparent border
  - Hover:    1px BORDER_HOT border  (via QSS QFrame.Card:hover)
  - Selected: 1px ACCENT left bar + BG_ELEVATED background
              (via QSS QFrame.Card[selected="true"])
"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QLabel
from PySide6.QtCore import Signal, Qt

from tp_transcriber.services.audio_scanner import WavFile


def _format_duration(seconds: float) -> str:
    """Convert seconds to mm:ss string."""
    total = int(seconds)
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


def _format_size(size_bytes: int) -> str:
    """Convert bytes to a human-readable MB string."""
    mb = size_bytes / (1024 * 1024)
    return f"{mb:.1f} MB"


class FileCard(QFrame):
    """Card widget representing one WavFile.

    Signals:
        clicked(): Emitted when the user presses the card.

    Args:
        wav: The WavFile this card represents.
        has_entry: Whether a TranscriptionEntry exists for this file.
        parent: Optional parent widget.
    """

    clicked = Signal()

    def __init__(
        self,
        wav: WavFile,
        has_entry: bool,
        parent: QFrame | None = None,
    ) -> None:
        super().__init__(parent)
        self._wav = wav
        self._has_entry = has_entry
        self._selected = False

        # Wire up QSS card class
        self.setProperty("class", "Card")
        self.setProperty("selected", "false")
        # Ensure mouse events work
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._build_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def selected(self) -> bool:
        return self._selected

    @selected.setter
    def selected(self, value: bool) -> None:
        self._selected = value
        self.setProperty("selected", "true" if value else "false")
        # Force QSS re-evaluation
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def wav(self) -> WavFile:
        return self._wav

    # ------------------------------------------------------------------
    # Qt overrides
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        super().mousePressEvent(event)
        self.clicked.emit()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        # Left: filename + meta stack
        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        text_col.setContentsMargins(0, 0, 0, 0)

        self._name_label = QLabel(self._wav.filename, self)
        self._name_label.setProperty("class", "CardTitle")
        self._name_label.setTextFormat(Qt.TextFormat.PlainText)

        duration_str = _format_duration(self._wav.duration_sec)
        size_str = _format_size(self._wav.size_bytes)
        self._meta_label = QLabel(f"{duration_str} · {size_str}", self)
        self._meta_label.setProperty("class", "CardMeta")
        self._meta_label.setTextFormat(Qt.TextFormat.PlainText)

        text_col.addWidget(self._name_label)
        text_col.addWidget(self._meta_label)

        # Right: glyph — ▣ if entry exists, □ if not
        glyph = "▣" if self._has_entry else "□"
        self._glyph_label = QLabel(glyph, self)
        self._glyph_label.setProperty("class", "CardGlyph")
        self._glyph_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        outer.addLayout(text_col, stretch=1)
        outer.addWidget(self._glyph_label)

"""EntryCard — a single card representing one TranscriptionEntry in the ENTRIES section.

Visual structure (280px wide card):
  ┌──────────────────────────────────────────┐
  │ Q4 Strategy Meeting               ▣      │   ← name (Inter) + glyph
  │   recording_03.wav                       │   ← source filename (dim mono)
  └──────────────────────────────────────────┘

State glyphs:
  ▣  linked   — TEXT_DIM  (#8B8B9E)
  ◇  missing  — ERROR     (#FF006E)
  △  modified — WARN      (#FFB800)

The card also supports inline rename: double-clicking the name label swaps it
for a QLineEdit.  Pressing Enter or losing focus commits the rename and emits
renamed(str).  Pressing Escape cancels.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit, QSizePolicy
)
from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QColor

from tp_transcriber.models.entry import TranscriptionEntry
from tp_transcriber.ui.theme import palette


# Map status → (glyph, palette hex colour)
_STATUS_GLYPH: dict[str, tuple[str, str]] = {
    "linked":   ("▣", palette.TEXT_DIM),
    "missing":  ("◇", palette.ERROR),
    "modified": ("△", palette.WARN),
}


class EntryCard(QFrame):
    """Card widget representing one TranscriptionEntry.

    Signals:
        clicked(): Emitted when the user presses the card.
        renamed(str): Emitted when the user commits an inline rename.
                      The argument is the new name string.

    Args:
        entry: The TranscriptionEntry this card represents.
        parent: Optional parent widget.
    """

    clicked = Signal()
    renamed = Signal(str)

    def __init__(
        self,
        entry: TranscriptionEntry,
        parent: QFrame | None = None,
    ) -> None:
        super().__init__(parent)
        self._entry = entry
        self._selected = False
        self._editing = False

        self.setProperty("class", "Card")
        self.setProperty("selected", "false")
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
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def entry(self) -> TranscriptionEntry:
        return self._entry

    def update_entry(self, entry: TranscriptionEntry) -> None:
        """Refresh the card after an external change to the entry."""
        self._entry = entry
        self._name_label.setText(entry.name)
        self._source_label.setText(self._source_text())
        self._update_glyph()

    # ------------------------------------------------------------------
    # Qt overrides
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        super().mousePressEvent(event)
        if not self._editing:
            self.clicked.emit()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: ANN001
        super().mouseDoubleClickEvent(event)
        self._start_rename()

    # ------------------------------------------------------------------
    # Internal — UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        # Left: name + source stack
        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        text_col.setContentsMargins(0, 0, 0, 0)

        # Name label — Inter regular (base QSS "color: TEXT")
        self._name_label = QLabel(self._entry.name, self)
        self._name_label.setProperty("class", "CardEntryName")
        self._name_label.setTextFormat(Qt.TextFormat.PlainText)
        self._name_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )

        # Hidden QLineEdit for inline rename (only shown while editing)
        self._name_edit = QLineEdit(self._entry.name, self)
        self._name_edit.setVisible(False)
        self._name_edit.returnPressed.connect(self._commit_rename)
        self._name_edit.editingFinished.connect(self._commit_rename)
        # Escape cancels
        self._name_edit.keyPressEvent = self._edit_key_press  # type: ignore[method-assign]

        # Source filename line — dim mono
        self._source_label = QLabel(self._source_text(), self)
        self._source_label.setProperty("class", "CardMeta")
        self._source_label.setTextFormat(Qt.TextFormat.PlainText)

        text_col.addWidget(self._name_label)
        text_col.addWidget(self._name_edit)
        text_col.addWidget(self._source_label)

        # Right: glyph
        self._glyph_label = QLabel(self)
        self._glyph_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._update_glyph()

        outer.addLayout(text_col, stretch=1)
        outer.addWidget(self._glyph_label)

    def _source_text(self) -> str:
        if self._entry.status == "missing":
            return f"◇ MISSING SOURCE · was: {self._entry.source_filename}"
        return self._entry.source_filename

    def _update_glyph(self) -> None:
        glyph, color_hex = _STATUS_GLYPH.get(
            self._entry.status, _STATUS_GLYPH["linked"]
        )
        self._glyph_label.setText(glyph)
        self._glyph_label.setStyleSheet(f"color: {color_hex};")

    # ------------------------------------------------------------------
    # Internal — inline rename
    # ------------------------------------------------------------------

    def _start_rename(self) -> None:
        if self._editing:
            return
        self._editing = True
        self._name_edit.setText(self._entry.name)
        self._name_label.setVisible(False)
        self._name_edit.setVisible(True)
        self._name_edit.selectAll()
        self._name_edit.setFocus()

    def _commit_rename(self) -> None:
        if not self._editing:
            return
        self._editing = False
        new_name = self._name_edit.text().strip()
        if not new_name:
            new_name = self._entry.name  # revert to original if blank
        self._entry = TranscriptionEntry(
            id=self._entry.id,
            name=new_name,
            source_filename=self._entry.source_filename,
            source_dir=self._entry.source_dir,
            transcript_path=self._entry.transcript_path,
            file_hash=self._entry.file_hash,
            duration_sec=self._entry.duration_sec,
            language=self._entry.language,
            model_size=self._entry.model_size,
            word_count=self._entry.word_count,
            status=self._entry.status,
            created_at=self._entry.created_at,
            updated_at=self._entry.updated_at,
        )
        self._name_label.setText(new_name)
        self._name_edit.setVisible(False)
        self._name_label.setVisible(True)
        self.renamed.emit(new_name)

    def _cancel_rename(self) -> None:
        if not self._editing:
            return
        self._editing = False
        self._name_edit.setVisible(False)
        self._name_label.setVisible(True)

    def _edit_key_press(self, event) -> None:  # noqa: ANN001
        from PySide6.QtCore import Qt as _Qt
        if event.key() == _Qt.Key.Key_Escape:
            self._cancel_rename()
        else:
            QLineEdit.keyPressEvent(self._name_edit, event)

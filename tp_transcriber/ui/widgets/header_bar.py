"""HeaderBar — top of the main pane.

Displays the entry or file name in a large Inter weight-300 label.  Clicking
the name swaps to an inline QLineEdit for renaming; pressing Enter commits and
emits ``rename_requested``; pressing Escape cancels without emitting.

A row of "meta pills" below shows duration, language, model size, and source
filename — each rendered as a sharp 1px-border rectangle with padded monospace
text.

Public API
----------
set_name(name: str)
    Update the displayed name.

set_meta(meta: dict)
    Accepted keys (all optional):
        "duration"        – e.g. "12:43"
        "language"        – e.g. "en"
        "model_size"      – e.g. "base"
        "source_filename" – e.g. "recording_03.wav"

Signals
-------
rename_requested(str)  — emitted when the user commits a new name.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


class _MetaPill(QLabel):
    """A single sharp-bordered pill displaying monospace text."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setProperty("class", "MetaPill")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)


class HeaderBar(QWidget):
    """Large name label + meta pills, with inline-rename on click."""

    rename_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeaderBar")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 12)
        outer.setSpacing(8)

        # ---- name row: stacked label ↔ line-edit -------------------------
        self._stack = QStackedWidget(self)
        self._stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        self._name_label = QLabel("", self._stack)
        self._name_label.setObjectName("HeaderNameLabel")
        self._name_label.setCursor(Qt.CursorShape.IBeamCursor)
        self._name_label.setWordWrap(False)
        self._name_label.mousePressEvent = self._on_label_clicked  # type: ignore[method-assign]

        self._name_edit = QLineEdit(self._stack)
        self._name_edit.setObjectName("HeaderNameEdit")
        self._name_edit.returnPressed.connect(self._commit_rename)
        self._name_edit.installEventFilter(self)

        self._stack.addWidget(self._name_label)   # index 0 = display
        self._stack.addWidget(self._name_edit)    # index 1 = edit
        self._stack.setCurrentIndex(0)

        outer.addWidget(self._stack)

        # ---- meta pills row ---------------------------------------------
        self._pills_row = QWidget(self)
        pills_layout = QHBoxLayout(self._pills_row)
        pills_layout.setContentsMargins(0, 0, 0, 0)
        pills_layout.setSpacing(6)
        pills_layout.addStretch(1)          # stretch at end keeps pills left-aligned
        outer.addWidget(self._pills_row)

        self._pills: dict[str, _MetaPill] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_name(self, name: str) -> None:
        """Update the displayed name (does not emit rename_requested)."""
        self._name_label.setText(name)
        self._name_edit.setText(name)
        self._stack.setCurrentIndex(0)

    def start_rename(self) -> None:
        """Programmatically enter inline rename mode.

        Equivalent to the user clicking the name label.  Use this to wire up
        the RENAME button in ActionBar without synthesising a mouse event.
        """
        self._name_edit.setText(self._name_label.text())
        self._stack.setCurrentIndex(1)
        self._name_edit.setFocus()
        self._name_edit.selectAll()

    def set_meta(self, meta: dict) -> None:
        """Replace meta pills with the provided dict.

        Recognised keys: "duration", "date", "language", "model_size",
        "source_filename".  Unknown keys are ignored.

        Order is fixed (duration → date → language → model_size →
        source_filename) so the row reads consistently across entries:
        the time-based facts come first, the technical metadata last.
        """
        layout = self._pills_row.layout()
        assert isinstance(layout, QHBoxLayout)

        # Remove old pills (keep the trailing stretch)
        while layout.count() > 1:
            item = layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        self._pills.clear()

        ordered_keys = (
            "duration",
            "date",
            "language",
            "model_size",
            "source_filename",
        )
        for key in ordered_keys:
            if key not in meta:
                continue
            value = str(meta[key]).strip()
            if not value:
                continue
            pill = _MetaPill(value, self._pills_row)
            # Insert before the trailing stretch
            layout.insertWidget(layout.count() - 1, pill)
            self._pills[key] = pill

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _on_label_clicked(self, event) -> None:  # type: ignore[override]
        """Switch to edit mode when the label is clicked."""
        self._name_edit.setText(self._name_label.text())
        self._stack.setCurrentIndex(1)
        self._name_edit.setFocus()
        self._name_edit.selectAll()

    def _commit_rename(self) -> None:
        """Commit the new name and switch back to label mode."""
        new_name = self._name_edit.text().strip()
        if new_name:
            self._name_label.setText(new_name)
            self.rename_requested.emit(new_name)
        self._stack.setCurrentIndex(0)

    def _cancel_rename(self) -> None:
        """Discard the edit and switch back to label mode."""
        self._name_edit.setText(self._name_label.text())
        self._stack.setCurrentIndex(0)

    # eventFilter catches Escape on the QLineEdit
    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        from PySide6.QtCore import QEvent
        if obj is self._name_edit and event.type() == QEvent.Type.KeyPress:
            # event IS a QKeyEvent here; .key() is safe to call directly
            if event.key() == Qt.Key.Key_Escape:
                self._cancel_rename()
                return True
        return super().eventFilter(obj, event)

"""TagChip — a single tag rendered as a sleek, sharp-cornered chip.

Visual:

    ┌─────────────────┐
    │ #urgent       × │
    └─────────────────┘

* 1px BORDER hairline (no fill on rest), TEXT_DIM text.
* Hover: border + text shift to ACCENT.
* The "×" on the right is a separate click target that emits ``remove_clicked``.
  Clicking the chip body itself emits ``clicked``.
* Sharp corners.  Mono font.  Honors the TP aesthetic.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from tp_transcriber.models.tag import Tag
from tp_transcriber.ui.theme import palette


_CHIP_QSS = f"""
QFrame#TagChip {{
    background: transparent;
    border: 1px solid {palette.BORDER};
    border-radius: 0;
}}
QFrame#TagChip:hover {{
    border: 1px solid {palette.ACCENT};
}}
QLabel#TagChipLabel {{
    color: {palette.TEXT_DIM};
    background: transparent;
    border: none;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    letter-spacing: 0.5px;
    padding: 2px 4px 2px 8px;
}}
QFrame#TagChip:hover QLabel#TagChipLabel {{
    color: {palette.ACCENT};
}}
QLabel#TagChipGroup {{
    color: {palette.TEXT_MUTE};
    background: transparent;
    border: none;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 9px;
    letter-spacing: 1px;
    padding: 2px 4px 2px 0;
}}
QPushButton#TagChipRemove {{
    background: transparent;
    color: {palette.TEXT_MUTE};
    border: none;
    border-left: 1px solid {palette.BORDER};
    border-radius: 0;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    padding: 0 6px;
    min-width: 18px;
    min-height: 20px;
}}
QPushButton#TagChipRemove:hover {{
    color: {palette.ERROR};
    border-left: 1px solid {palette.ERROR};
}}
"""


class TagChip(QFrame):
    """A single, removable tag chip.

    Args:
        tag:           The :class:`Tag` instance this chip represents.
        group_name:    Optional group label displayed in tracked uppercase
                       on the right side (e.g. "PROJECT").  Pass ``None``
                       to omit.
        parent:        Optional Qt parent.

    Signals:
        clicked:        Emitted when the chip body is left-clicked.
        remove_clicked: Emitted when the user clicks the × button.
    """

    clicked = Signal()
    remove_clicked = Signal()

    def __init__(
        self,
        tag: Tag,
        group_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tag = tag
        self.setObjectName("TagChip")
        self.setStyleSheet(_CHIP_QSS)
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._label = QLabel(f"#{tag.name}", self)
        self._label.setObjectName("TagChipLabel")
        layout.addWidget(self._label)

        if group_name:
            self._group_label = QLabel(group_name.upper(), self)
            self._group_label.setObjectName("TagChipGroup")
            layout.addWidget(self._group_label)
        else:
            self._group_label = None

        self._remove_btn = QPushButton("×", self)
        self._remove_btn.setObjectName("TagChipRemove")
        self._remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove_btn.setToolTip("Remove this tag from the entry")
        self._remove_btn.setFixedHeight(20)
        self._remove_btn.clicked.connect(self.remove_clicked)
        layout.addWidget(self._remove_btn)

    # ------------------------------------------------------------------
    # Public accessors
    # ------------------------------------------------------------------

    def tag(self) -> Tag:
        """Return the underlying :class:`Tag`."""
        return self._tag

    # ------------------------------------------------------------------
    # Qt
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        """Emit ``clicked`` on left-press anywhere on the chip body."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

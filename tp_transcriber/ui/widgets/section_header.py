"""SectionHeader — tracked uppercase label with optional count and a thin divider.

Used in the sidebar for the DIRECTORY / FILES / ENTRIES section titles.

Layout (horizontal):
  [LABEL TEXT  (n)]  ──────────────────

The divider is a 1px BORDER line that fills the remaining horizontal space.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QFrame
from PySide6.QtCore import Qt


class SectionHeader(QWidget):
    """A sidebar section header: uppercase tracked label + optional count + divider.

    Args:
        title: Section label text (will be uppercased in QSS).
        count: Optional integer count displayed in parentheses.
        parent: Optional parent widget.
    """

    def __init__(
        self,
        title: str,
        count: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._count = count

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 6)
        layout.setSpacing(8)

        # Label — QSS class SectionHeader handles font / color / tracking
        self._label = QLabel(self._make_text(), self)
        self._label.setProperty("class", "SectionHeader")
        self._label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        # Divider line — fills remaining space
        self._divider = QFrame(self)
        self._divider.setFrameShape(QFrame.Shape.HLine)
        self._divider.setProperty("class", "SectionDivider")

        layout.addWidget(self._label)
        layout.addWidget(self._divider, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_count(self, count: int | None) -> None:
        """Update the displayed count badge."""
        self._count = count
        self._label.setText(self._make_text())

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _make_text(self) -> str:
        if self._count is not None:
            return f"{self._title.upper()}  ({self._count})"
        return self._title.upper()

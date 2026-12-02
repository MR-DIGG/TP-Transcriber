"""SearchDialog — global search window (stub).

Accessible via File → Search in the main menu bar.

The window contains:
  - A styled text input  (QLineEdit)
  - A "SEARCH" button that clears the input field

No backend search logic is wired yet — this is the UI scaffold only.
Future waves will connect the input to an in-memory or full-text search
service and display results in the lower section.

Visual contract:
  - Non-modal: stays open while the user interacts with the main window.
  - Dark theme consistent with the rest of the application.
  - Same mono/Inter font stack and BORDER / ACCENT colour tokens.
  - Frameless (inherits the main window's Qt.FramelessWindowHint aesthetic
    from the app-level stylesheet).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.ui.theme import palette


# ---------------------------------------------------------------------------
# Internal QSS — scoped to this dialog only
# ---------------------------------------------------------------------------

_DIALOG_QSS = f"""
QDialog#SearchDialog {{
    background-color: {palette.BG_SURFACE};
    border: 1px solid {palette.BORDER};
}}

QLabel#SearchTitle {{
    color: {palette.TEXT_DIM};
    background: transparent;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    font-weight: 400;
    letter-spacing: 3px;
    border: none;
    padding: 0;
}}

QLineEdit#SearchInput {{
    background-color: {palette.BG_DEEP};
    color: {palette.TEXT};
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    padding: 6px 10px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    font-weight: 400;
    letter-spacing: 0.5px;
    selection-background-color: {palette.ACCENT};
    selection-color: {palette.BG_DEEP};
}}

QLineEdit#SearchInput:focus {{
    border: 1px solid {palette.ACCENT};
    outline: none;
}}

QLineEdit#SearchInput::placeholder {{
    color: {palette.TEXT_MUTE};
}}

QPushButton#SearchBtn {{
    background: transparent;
    color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
    border-radius: 0;
    padding: 6px 18px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    font-weight: 400;
    letter-spacing: 2px;
    min-height: 32px;
    max-height: 32px;
}}

QPushButton#SearchBtn:hover {{
    background: {palette.ACCENT};
    color: {palette.BG_DEEP};
}}

QPushButton#SearchBtn:pressed {{
    background: {palette.ACCENT_DIM};
    border-color: {palette.ACCENT_DIM};
    color: {palette.BG_DEEP};
}}

QFrame#SearchDivider {{
    background: {palette.BORDER};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
"""


# ---------------------------------------------------------------------------
# SearchDialog
# ---------------------------------------------------------------------------

class SearchDialog(QDialog):
    """Non-modal global library search window.

    Opens from File → Search (Ctrl+Shift+F).  Typing in the input and
    pressing SEARCH (or Enter) emits :attr:`search_submitted` carrying
    the trimmed query, then closes the dialog.  The controller
    (:class:`MainWindow`) handles the rest: runs the search service, sets
    the sidebar's group filter to ``search:current``, and surfaces the
    matching library entries.

    Empty / whitespace-only inputs are ignored — the dialog stays open
    so the user can correct the input rather than silently doing
    nothing.

    Usage::

        dlg = SearchDialog(parent=main_window)
        dlg.search_submitted.connect(controller_slot)
        dlg.show()          # non-modal: call show(), not exec()
    """

    # Emitted when the user submits a non-empty query (Enter or SEARCH btn).
    # Payload is the user's exact (trimmed) input.
    search_submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchDialog")
        self.setWindowTitle("Search")
        # Non-modal so the user can interact with the main window while this
        # dialog is open.
        self.setModal(False)
        self.setMinimumWidth(460)
        self.setMaximumWidth(680)
        # Remove the question-mark "?" button from the title bar on Windows.
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self.setStyleSheet(_DIALOG_QSS)
        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(14)

        # ── Title ──────────────────────────────────────────────────────
        title = QLabel("SEARCH", self)
        title.setObjectName("SearchTitle")
        root.addWidget(title)

        # ── Thin divider below title ───────────────────────────────────
        div = QFrame(self)
        div.setObjectName("SearchDivider")
        div.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(div)

        # ── Search input + button row ──────────────────────────────────
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)

        self._input = QLineEdit(self)
        self._input.setObjectName("SearchInput")
        self._input.setPlaceholderText("Type to search transcriptions…")
        self._input.returnPressed.connect(self._on_search)
        row.addWidget(self._input, stretch=1)

        self._btn = QPushButton("SEARCH", self)
        self._btn.setObjectName("SearchBtn")
        self._btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn.clicked.connect(self._on_search)
        row.addWidget(self._btn)

        root.addLayout(row)

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _on_search(self) -> None:
        """Handle a Search action — emit the query and close the dialog.

        Whitespace-only inputs are treated as "no query": we keep the
        dialog open and re-focus the input so the user can correct it,
        rather than silently doing nothing.  Otherwise the query is
        emitted on :attr:`search_submitted` and the dialog closes via
        ``accept()`` — the controller is responsible for everything
        after that (running the search, updating the sidebar, etc.).
        """
        query = (self._input.text() or "").strip()
        if not query:
            self._input.setFocus()
            self._input.selectAll()
            return
        self.search_submitted.emit(query)
        # Reset the dialog for next time (preserve last query is OK either
        # way; clearing here makes a freshly-opened dialog feel ready for
        # a new search rather than echoing a stale one).
        self._input.clear()
        # accept() closes the dialog and triggers any accepted() signal
        # callers may have wired.  Equivalent to user clicking OK.
        self.accept()

    # ------------------------------------------------------------------
    # Show helper — focus the input field on open
    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._input.setFocus()
        self._input.selectAll()

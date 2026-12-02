"""Search bar widgets for TP Transcriber.

Two classes are provided:

  GlobalSearchBar — compact horizontal strip that lives above the UNKNOWN FILES
      list in the sidebar.  Emits debounced ``query_changed`` on every keystroke
      (150 ms), ``cleared`` on the ✕ button, and ``submitted`` on Enter.

  LocalSearchBar — the same visual strip but wider, with Prev / Next buttons and
      a "N of M" result counter.  Intended for use inside the transcript pane,
      toggled by Ctrl+F.  When opened it takes focus immediately; Escape or the
      ✕ button closes it and emits ``closed``.

Aesthetic contract (mirrors PLAN.md §5):
  - Background: BG_SURFACE (#12121A) strip, 1px BORDER bottom edge only.
  - Input: JetBrains Mono, TEXT colour; placeholder in TEXT_MUTE.
  - Focus: 1px ACCENT border on the input field replaces the dim border.
  - Buttons: 1px BORDER, TEXT colour; hover → ACCENT colour + ACCENT border.
  - No border-radius anywhere.  No shadows.  No gradients.
  - HEIGHT of each bar: 32px fixed (compact strip feel).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)
from PySide6.QtCore import Qt, QTimer, Signal

from tp_transcriber.ui.theme.palette import (
    ACCENT,
    BG_SURFACE,
    BORDER,
    BORDER_HOT,
    TEXT,
    TEXT_DIM,
    TEXT_MUTE,
)

# ---------------------------------------------------------------------------
# Shared QSS snippet — injected into each widget so it is self-contained and
# does not depend on the global stylesheet being loaded.
# ---------------------------------------------------------------------------

_INPUT_QSS = f"""
QLineEdit {{
    background-color: {BG_SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 0;
    padding: 0 8px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    selection-background-color: {ACCENT};
    selection-color: {BG_SURFACE};
    min-height: 24px;
    max-height: 24px;
}}
QLineEdit:focus {{
    border: 1px solid {ACCENT};
}}
QLineEdit:disabled {{
    color: {TEXT_MUTE};
    border: 1px solid {BORDER};
}}
"""

_BTN_QSS = f"""
QPushButton {{
    background-color: transparent;
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 0;
    padding: 0 6px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    min-height: 24px;
    max-height: 24px;
    min-width: 24px;
}}
QPushButton:hover {{
    color: {ACCENT};
    border: 1px solid {ACCENT};
}}
QPushButton:pressed {{
    color: {BG_SURFACE};
    background-color: {ACCENT};
    border: 1px solid {ACCENT};
}}
QPushButton:disabled {{
    color: {TEXT_MUTE};
    border: 1px solid {BORDER};
}}
"""

_STRIP_QSS = f"""
QWidget#SearchStrip {{
    background-color: {BG_SURFACE};
    border: none;
    border-bottom: 1px solid {BORDER};
}}
"""

_MATCH_LABEL_QSS = f"""
QLabel {{
    background-color: transparent;
    color: {TEXT_DIM};
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    padding: 0 4px;
    border: none;
}}
"""


# ---------------------------------------------------------------------------
# _SearchInput — internal QLineEdit with placeholder styling baked in
# ---------------------------------------------------------------------------

class _SearchInput(QLineEdit):
    """Thin QLineEdit subclass with the aesthetic already applied."""

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setStyleSheet(_INPUT_QSS)
        self.setClearButtonEnabled(False)  # We roll our own ✕
        self.setFrame(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    # Override to clear focus on Escape; callers can connect returnPressed.
    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.clearFocus()
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# _ClearButton — a compact ✕ push-button
# ---------------------------------------------------------------------------

def _make_clear_btn(parent: QWidget) -> QPushButton:
    btn = QPushButton("✕", parent)
    btn.setStyleSheet(_BTN_QSS)
    btn.setToolTip("Clear search")
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return btn


def _make_nav_btn(label: str, tooltip: str, parent: QWidget) -> QPushButton:
    btn = QPushButton(label, parent)
    btn.setStyleSheet(_BTN_QSS)
    btn.setToolTip(tooltip)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return btn


# ---------------------------------------------------------------------------
# GlobalSearchBar
# ---------------------------------------------------------------------------

class GlobalSearchBar(QWidget):
    """Compact search input + clear button for the sidebar.

    Signals:
        query_changed(str): Debounced (150 ms) on every keystroke.
        cleared():          Emitted when the user clicks ✕ or clears the text.
        submitted(str):     Emitted when the user presses Enter.

    Public methods:
        set_query(q)        Set text programmatically (does NOT emit signals).
        query() -> str      Return the current input text.
    """

    query_changed = Signal(str)
    cleared = Signal()
    submitted = Signal(str)

    _DEBOUNCE_MS = 150

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchStrip")
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(_STRIP_QSS)

        # Debounce timer
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._DEBOUNCE_MS)
        self._timer.timeout.connect(self._on_debounce_fire)

        self._build_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_query(self, q: str) -> None:
        """Set the input text without triggering signals."""
        self._timer.stop()
        self._input.blockSignals(True)
        self._input.setText(q)
        self._input.blockSignals(False)

    def query(self) -> str:
        """Return the current query string."""
        return self._input.text()

    # ------------------------------------------------------------------
    # Private — UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)

        self._input = _SearchInput("SEARCH…", self)
        self._input.textChanged.connect(self._on_text_changed)
        self._input.returnPressed.connect(self._on_return_pressed)

        self._clear_btn = _make_clear_btn(self)
        self._clear_btn.clicked.connect(self._on_clear)

        layout.addWidget(self._input)
        layout.addWidget(self._clear_btn)

    # ------------------------------------------------------------------
    # Private — signal handlers
    # ------------------------------------------------------------------

    def _on_text_changed(self, _text: str) -> None:
        """Restart the debounce timer on each keystroke."""
        self._timer.start()

    def _on_debounce_fire(self) -> None:
        self.query_changed.emit(self._input.text())

    def _on_return_pressed(self) -> None:
        self._timer.stop()
        self.submitted.emit(self._input.text())

    def _on_clear(self) -> None:
        self._timer.stop()
        self._input.clear()
        self.cleared.emit()
        self.query_changed.emit("")


# ---------------------------------------------------------------------------
# LocalSearchBar
# ---------------------------------------------------------------------------

class LocalSearchBar(QWidget):
    """In-transcript search strip with Prev / Next navigation and a match counter.

    The bar starts *hidden*.  Call ``open_and_focus()`` to show it and give it
    keyboard focus (e.g. when the user presses Ctrl+F in the transcript view).
    Press Escape or click ✕ to close — this calls ``close_bar()`` and emits
    ``closed`` so the parent can return focus to the transcript.

    Signals:
        query_changed(str):  Debounced (100 ms) on every keystroke.
        next_clicked():      Emitted when user clicks ">" or presses Enter.
        prev_clicked():      Emitted when user clicks "<" or presses Shift+Enter.
        closed():            Emitted when the bar is dismissed.

    Public methods:
        set_match_info(current, total)  Update the "N of M" counter label.
        open_and_focus()                Show, raise, focus, and select-all.
        close_bar()                     Hide and emit ``closed``.
    """

    query_changed = Signal(str)
    next_clicked = Signal()
    prev_clicked = Signal()
    closed = Signal()

    _DEBOUNCE_MS = 100

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchStrip")
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(_STRIP_QSS)

        # Debounce timer
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._DEBOUNCE_MS)
        self._timer.timeout.connect(self._on_debounce_fire)

        self._build_ui()

        # Hidden by default; caller shows via open_and_focus()
        self.hide()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_match_info(self, current: int, total: int) -> None:
        """Update the "N of M" counter.

        Pass ``current=0, total=0`` to show "—" when there are no results.
        """
        if total == 0:
            self._match_label.setText("—")
        else:
            self._match_label.setText(f"{current} of {total}")

    def open_and_focus(self) -> None:
        """Show the bar, bring it forward, give focus, and select all text."""
        self.show()
        self.raise_()
        self._input.setFocus(Qt.FocusReason.OtherFocusReason)
        self._input.selectAll()

    def close_bar(self) -> None:
        """Hide the bar and emit ``closed``."""
        self.hide()
        self._timer.stop()
        self.closed.emit()

    # ------------------------------------------------------------------
    # Private — UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)

        self._input = _SearchInput("FIND IN TRANSCRIPT…", self)
        self._input.textChanged.connect(self._on_text_changed)
        self._input.returnPressed.connect(self._on_return_pressed)
        # Override keyPressEvent for Escape and Shift+Enter
        self._input.installEventFilter(self)

        self._prev_btn = _make_nav_btn("‹", "Previous match (Shift+Enter)", self)
        self._prev_btn.clicked.connect(self.prev_clicked)

        self._next_btn = _make_nav_btn("›", "Next match (Enter)", self)
        self._next_btn.clicked.connect(self.next_clicked)

        self._match_label = QLabel("—", self)
        self._match_label.setStyleSheet(_MATCH_LABEL_QSS)
        self._match_label.setFixedWidth(68)
        self._match_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self._clear_btn = _make_clear_btn(self)
        self._clear_btn.clicked.connect(self.close_bar)

        layout.addWidget(self._input)
        layout.addWidget(self._prev_btn)
        layout.addWidget(self._next_btn)
        layout.addWidget(self._match_label)
        layout.addWidget(self._clear_btn)

    # ------------------------------------------------------------------
    # Private — event filter for Escape and Shift+Enter inside _input
    # ------------------------------------------------------------------

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        if obj is self._input and event.type() == QEvent.Type.KeyPress:
            key_event: QKeyEvent = event  # type: ignore[assignment]
            if key_event.key() == Qt.Key.Key_Escape:
                self.close_bar()
                return True
            if (
                key_event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and key_event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            ):
                self._timer.stop()
                self.prev_clicked.emit()
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------
    # Private — signal handlers
    # ------------------------------------------------------------------

    def _on_text_changed(self, _text: str) -> None:
        self._timer.start()

    def _on_debounce_fire(self) -> None:
        self.query_changed.emit(self._input.text())

    def _on_return_pressed(self) -> None:
        self._timer.stop()
        self.next_clicked.emit()


# ---------------------------------------------------------------------------
# __main__ harness — eyeball test: both bars in a dark 480×200 window
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from pathlib import Path

    from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Load the master QSS if available
    _qss_path = Path(__file__).parents[2] / "theme" / "style.qss"
    if _qss_path.exists():
        app.setStyleSheet(_qss_path.read_text())

    win = QWidget()
    win.setWindowTitle("SearchBar Harness")
    win.setMinimumSize(480, 200)
    win.setStyleSheet(f"background-color: {BG_SURFACE};")

    layout = QVBoxLayout(win)
    layout.setContentsMargins(0, 12, 0, 12)
    layout.setSpacing(16)

    # ── Label ──────────────────────────────────────────────────────────
    def _lbl(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(
            f"color: {TEXT_DIM}; font-family: 'JetBrains Mono', monospace; "
            f"font-size: 11px; letter-spacing: 2px; padding: 0 12px;"
        )
        return lbl

    # ── GlobalSearchBar ────────────────────────────────────────────────
    layout.addWidget(_lbl("GLOBAL SEARCH (sidebar)"))
    global_bar = GlobalSearchBar()
    global_bar.query_changed.connect(lambda q: print(f"[Global] query_changed: {q!r}"))
    global_bar.cleared.connect(lambda: print("[Global] cleared"))
    global_bar.submitted.connect(lambda q: print(f"[Global] submitted: {q!r}"))
    layout.addWidget(global_bar)

    layout.addSpacing(8)

    # ── LocalSearchBar ─────────────────────────────────────────────────
    layout.addWidget(_lbl("LOCAL SEARCH (transcript pane)  — click OPEN to show"))
    local_bar = LocalSearchBar()
    local_bar.set_match_info(3, 12)
    local_bar.query_changed.connect(lambda q: print(f"[Local] query_changed: {q!r}"))
    local_bar.next_clicked.connect(lambda: print("[Local] next"))
    local_bar.prev_clicked.connect(lambda: print("[Local] prev"))
    local_bar.closed.connect(lambda: print("[Local] closed"))

    # "Open" helper button so we can toggle the local bar
    open_btn = QPushButton("OPEN LOCAL BAR (simulates Ctrl+F)")
    open_btn.setStyleSheet(
        f"background-color: transparent; color: {ACCENT}; "
        f"border: 1px solid {ACCENT}; padding: 4px 12px; "
        f"font-family: 'JetBrains Mono', monospace; font-size: 11px; "
        f"letter-spacing: 1.5px; border-radius: 0;"
    )
    open_btn.clicked.connect(local_bar.open_and_focus)
    layout.addWidget(open_btn)
    layout.addWidget(local_bar)

    layout.addStretch(1)

    win.show()
    sys.exit(app.exec())

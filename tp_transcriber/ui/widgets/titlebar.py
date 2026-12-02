"""Custom frameless title bar for TP Transcriber.

Visual structure (36 px tall, full window width):

    ┌──────────────────────────────────────────────────────────────────────┐
    │ ─ TRON-scriber ──────────────────────────────────────   _   □   ✕  │
    └──────────────────────────────────────────────────────────────────────┘

Behaviour:
    - Click + drag the empty area → moves the parent window via the
      platform's native system-move (falls back to manual tracking).
    - Double-click the empty area → toggles maximize / restore.
    - Top 6 px of the bar → system resize (top edge; corners also handled).
    - Three 36×36 borderless square buttons: minimize, maximize, close.

Signals:
    TitleBar.minimize_clicked()         → connect to ChromeController.minimize
    TitleBar.maximize_toggle_clicked()  → connect to ChromeController.toggle_max
    TitleBar.close_clicked()            → connect to ChromeController.close_

Styling is driven entirely by the master QSS stylesheet (style.qss):
    QFrame#TitleBar, QLabel#TitleLabel,
    QPushButton.TitleBarButton, QPushButton.TitleBarButton#CloseBtn

Run this module directly for a smoke-test:
    python -m tp_transcriber.ui.widgets.titlebar
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QPoint, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
)

log = logging.getLogger(__name__)

# Pixels from the top of the bar that trigger a top-edge system resize.
_EDGE_MARGIN: int = 6


class TitleBar(QFrame):
    """Draggable, 36 px frameless window title bar with system control buttons.

    The widget relies on ``QWindow.startSystemMove()`` and
    ``QWindow.startSystemResize()`` for cross-platform correctness.  A manual
    drag fallback is included for environments where the window handle is
    unavailable.

    Signals:
        minimize_clicked: Minimize button pressed.
        maximize_toggle_clicked: Maximize button pressed *or* empty area
            double-clicked.
        close_clicked: Close button pressed.
    """

    minimize_clicked = Signal()
    maximize_toggle_clicked = Signal()
    close_clicked = Signal()

    def __init__(self, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

        # Manual drag fallback state
        self._drag_active: bool = False
        self._drag_offset: QPoint = QPoint()

        self._build_ui()

    # ---------------------------------------------------------------- build UI

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Title label — transparent to mouse events so the frame handles drag
        title = QLabel("─ TRON-scriber")
        title.setObjectName("TitleLabel")
        title.setContentsMargins(14, 0, 0, 0)
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(title)

        layout.addStretch(1)  # fills empty drag area

        # Window control buttons: minimize / maximize / close
        #
        # NOTE: we connect to ``signal.emit`` (a bound method) rather than
        # to the Signal object directly.  Signal-to-signal chaining has
        # been observed to silently break on some PySide6 builds; calling
        # ``.emit`` explicitly is unambiguous and works everywhere.
        for symbol, obj_name, signal in (
            ("_", "MinBtn", self.minimize_clicked),
            ("□", "MaxBtn", self.maximize_toggle_clicked),
            ("✕", "CloseBtn", self.close_clicked),
        ):
            btn = QPushButton(symbol, self)
            btn.setObjectName(obj_name)
            btn.setProperty("class", "TitleBarButton")
            btn.setFixedSize(36, 36)
            # `signal.emit` is captured by value via the loop variable —
            # bind it through a default arg so each lambda keeps its own.
            btn.clicked.connect(lambda _checked=False, s=signal: s.emit())
            layout.addWidget(btn)

    # ---------------------------------------------------------------- helpers

    def _is_over_button(self, pos: QPoint) -> bool:
        """Return True if *pos* (widget-local coords) lands on a control button."""
        child = self.childAt(pos)
        return isinstance(child, QPushButton)

    def _try_system_move(self) -> bool:
        """Ask the platform to handle window drag.  Returns True on success."""
        win = self.window()
        if win is None:
            return False
        handle = win.windowHandle()
        if handle is not None:
            return handle.startSystemMove()
        return False

    def _try_system_resize(self, edges: Qt.Edges) -> bool:
        """Ask the platform to handle a resize drag.  Returns True on success."""
        win = self.window()
        if win is None:
            return False
        handle = win.windowHandle()
        if handle is not None:
            return handle.startSystemResize(edges)
        return False

    # ------------------------------------------------------------- Qt events

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        super().mousePressEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._is_over_button(event.pos()):
            return

        x = event.pos().x()
        y = event.pos().y()

        # ── Top-edge resize zone ────────────────────────────────────────────
        if y < _EDGE_MARGIN:
            edges: Qt.Edges = Qt.Edge.TopEdge  # type: ignore[assignment]
            if x < _EDGE_MARGIN:
                edges |= Qt.Edge.LeftEdge
            elif x > self.width() - _EDGE_MARGIN:
                edges |= Qt.Edge.RightEdge
            if self._try_system_resize(edges):
                return
            # If system resize failed, fall through to drag (better than nothing)

        # ── Drag to move ────────────────────────────────────────────────────
        if not self._try_system_move():
            # Manual fallback: track offset and move on mouseMove
            win = self.window()
            if win:
                self._drag_active = True
                self._drag_offset = (
                    event.globalPosition().toPoint() - win.frameGeometry().topLeft()
                )

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001
        super().mouseMoveEvent(event)

        pos = event.pos()

        # ── Cursor shape near top edge ──────────────────────────────────────
        if pos.y() < _EDGE_MARGIN and not self._is_over_button(pos):
            if pos.x() < _EDGE_MARGIN:
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)   # top-left corner
            elif pos.x() > self.width() - _EDGE_MARGIN:
                self.setCursor(Qt.CursorShape.SizeBDiagCursor)   # top-right corner
            else:
                self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

        # ── Manual drag fallback ─────────────────────────────────────────────
        if self._drag_active:
            win = self.window()
            if win:
                win.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: ANN001
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_active = False

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: ANN001
        super().mouseDoubleClickEvent(event)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self._is_over_button(event.pos())
        ):
            self.maximize_toggle_clicked.emit()


# ══════════════════════════════════════════════════════════════════════════════
# __main__ smoke-test harness
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    """Open an empty frameless window with just the title bar.

    Verifies:
      - Custom title bar renders correctly with QSS applied.
      - Drag moves the window.
      - Double-click toggles maximize / restore.
      - Edge cursor changes near the top edge.
      - Min / max / close buttons work.
      - Resize handles at left, right, and bottom edges work.
    """
    import sys
    from pathlib import Path

    _HERE = Path(__file__).resolve()
    _ROOT = _HERE.parents[3]  # …/ui/widgets/ → …/ui/ → …/tp_transcriber/ → project root
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget

    from tp_transcriber.ui.widgets.window_chrome import apply_frameless

    app = QApplication(sys.argv)

    # Load the master stylesheet so buttons and label are styled correctly
    _QSS = _HERE.parents[2] / "theme" / "style.qss"
    if _QSS.exists():
        app.setStyleSheet(_QSS.read_text(encoding="utf-8"))
    else:
        log.warning("style.qss not found at %s — colours will be unstyled.", _QSS)

    # Build the test window
    win = QMainWindow()
    win.setWindowTitle("TitleBar smoke-test")
    win.setMinimumSize(700, 420)

    central = QWidget()
    vbox = QVBoxLayout(central)
    vbox.setContentsMargins(0, 0, 0, 0)
    vbox.setSpacing(0)

    bar = TitleBar()
    vbox.addWidget(bar)

    hint = QLabel(
        "DRAG TITLE BAR TO MOVE  ·  DOUBLE-CLICK TO MAXIMIZE  ·  "
        "RESIZE EDGES (LEFT / RIGHT / BOTTOM)  ·  TOP EDGE ALSO RESIZES"
    )
    hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
    hint.setStyleSheet(
        "color: #5A5A6E; font-size: 11px; letter-spacing: 2px; background: #0A0A0F;"
    )
    vbox.addWidget(hint, stretch=1)

    win.setCentralWidget(central)

    # Apply frameless chrome and wire signals
    chrome = apply_frameless(win)
    bar.minimize_clicked.connect(chrome.minimize)
    bar.maximize_toggle_clicked.connect(chrome.toggle_max)
    bar.close_clicked.connect(chrome.close_)

    win.show()
    sys.exit(app.exec())

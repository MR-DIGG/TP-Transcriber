"""Frameless window helper for TP Transcriber.

Provides :func:`apply_frameless` — the single entry point for making a
``QMainWindow`` frameless with custom resize handles and returning a
:class:`ChromeController` to drive min / max / close from the title bar.

Supported platforms
-------------------
- **Windows** — ``FramelessWindowHint`` + ``startSystemMove`` /
  ``startSystemResize``.  The native drop-shadow is lost; that is an
  intentional aesthetic choice.
- **macOS** — Same approach.  Traffic-light buttons are not restored; the
  custom buttons on the right are deliberate.
- **Linux / X11** — Works; tested with GNOME / KDE.  Some tiling WMs may
  intercept resize/drag events.
- **Linux / Wayland** — Frameless mode is skipped; the native frame is
  preserved and a no-op controller is returned.  ``QT_QPA_PLATFORM=xcb``
  forces X11 if desired.

Usage
-----
::

    from tp_transcriber.ui.widgets.titlebar import TitleBar
    from tp_transcriber.ui.widgets.window_chrome import apply_frameless

    window = QMainWindow()
    bar    = TitleBar(parent=window.centralWidget())

    # Call BEFORE window.show() so FramelessWindowHint takes effect without
    # requiring a hide/re-show cycle.
    chrome = apply_frameless(window)

    bar.minimize_clicked.connect(chrome.minimize)
    bar.maximize_toggle_clicked.connect(chrome.toggle_max)
    bar.close_clicked.connect(chrome.close_)

    window.show()

Public symbols
--------------
- :func:`apply_frameless`
- :class:`ChromeController`
- :class:`_NoOpChromeController`   (Wayland stub; importable for type checks)
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMainWindow, QWidget

log = logging.getLogger(__name__)

# Width of the invisible resize-handle strips at the window edges (px).
_EDGE_MARGIN: int = 6


# ══════════════════════════════════════════════════════════════════════════════
# Chrome controllers
# ══════════════════════════════════════════════════════════════════════════════


class _Win32StyleFixer(QObject):
    """One-shot event filter that restores WS_MINIMIZEBOX / WS_MAXIMIZEBOX.

    On Windows, ``FramelessWindowHint`` strips the Win32 WS_MINIMIZEBOX and
    WS_MAXIMIZEBOX styles, which prevents ``showMinimized()`` from animating
    to the taskbar and ``showMaximized()`` from working reliably.  This filter
    watches for the first ``Show`` event and patches the HWND style back in,
    then removes itself so it has zero cost afterwards.
    """

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._applied = False
        window.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: ANN001
        if not self._applied and obj is self._window and event.type() == QEvent.Type.Show:
            self._applied = True
            self._apply()
            self._window.removeEventFilter(self)
        return False  # never consume the event

    def _apply(self) -> None:
        try:
            import ctypes
            hwnd = int(self._window.winId())
            GWL_STYLE = -16
            WS_MINIMIZEBOX = 0x00020000
            WS_MAXIMIZEBOX = 0x00010000
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_STYLE)
            style |= WS_MINIMIZEBOX | WS_MAXIMIZEBOX
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_STYLE, style)
            log.debug("Applied Win32 WS_MINIMIZEBOX / WS_MAXIMIZEBOX patch.")
        except Exception as exc:
            log.warning("Win32 style fix failed: %s", exc)


class ChromeController:
    """Window-control operations returned by :func:`apply_frameless`.

    Wire the :class:`~tp_transcriber.ui.widgets.titlebar.TitleBar` signals
    to these methods:

    .. code-block:: python

        bar.minimize_clicked.connect(chrome.minimize)
        bar.maximize_toggle_clicked.connect(chrome.toggle_max)
        bar.close_clicked.connect(chrome.close_)
    """

    def __init__(self, window: QMainWindow) -> None:
        self._window = window

    def minimize(self) -> None:
        """Minimize (iconify) the window."""
        self._window.showMinimized()

    def toggle_max(self) -> None:
        """Toggle between maximized and restored (normal) window state."""
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def close_(self) -> None:
        """Close the window (triggers the normal close event chain)."""
        self._window.close()


class _NoOpChromeController:
    """Stub returned on Wayland where the native frame is preserved.

    All methods are deliberate no-ops; the platform provides min/max/close.
    """

    def minimize(self) -> None:  # pragma: no cover
        pass

    def toggle_max(self) -> None:  # pragma: no cover
        pass

    def close_(self) -> None:  # pragma: no cover
        pass


# ══════════════════════════════════════════════════════════════════════════════
# Resize infrastructure
# ══════════════════════════════════════════════════════════════════════════════


class _ResizeHandle(QWidget):
    """Invisible strip widget at one window edge that triggers system resize.

    The widget is a direct child of the ``QMainWindow`` (outside its layout)
    and positioned via :meth:`QWidget.setGeometry`.  It is kept on top via
    :meth:`QWidget.raise_()`.
    """

    def __init__(
        self,
        window: QMainWindow,
        edges: Qt.Edges,
        cursor: Qt.CursorShape,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._edges = edges
        self.setCursor(cursor)
        # Transparent background — must be inline style to override the
        # global QSS rule ``QWidget { background-color: #0A0A0F; }``.
        self.setStyleSheet("background-color: transparent;")
        self.setMouseTracking(True)

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._window.windowHandle()
            if handle is not None:
                handle.startSystemResize(self._edges)
        super().mousePressEvent(event)


class _ResizeManager(QObject):
    """Creates and repositions the five resize-handle strips.

    Handles cover: left edge, right edge, bottom edge, bottom-left corner,
    bottom-right corner.  The top edge and top corners are handled by the
    :class:`~tp_transcriber.ui.widgets.titlebar.TitleBar` widget directly.

    The manager installs an event filter on the main window so it can
    reposition handles on :class:`~PySide6.QtCore.QResizeEvent` and hide
    them when the window is maximized.
    """

    def __init__(self, window: QMainWindow, title_bar_height: int) -> None:
        super().__init__(window)
        self._window = window
        self._tb_h = title_bar_height
        E = _EDGE_MARGIN

        # Each entry: (edges_flags, cursor_shape, geometry_lambda)
        # geometry_lambda(window_width, window_height) -> (x, y, w, h)
        specs: list[tuple[Qt.Edges, Qt.CursorShape, object]] = [
            (
                Qt.Edge.LeftEdge,                       # type: ignore[attr-defined]
                Qt.CursorShape.SizeHorCursor,
                lambda w, h: (0, self._tb_h, E, h - self._tb_h),
            ),
            (
                Qt.Edge.RightEdge,                      # type: ignore[attr-defined]
                Qt.CursorShape.SizeHorCursor,
                lambda w, h: (w - E, self._tb_h, E, h - self._tb_h),
            ),
            (
                Qt.Edge.BottomEdge,                     # type: ignore[attr-defined]
                Qt.CursorShape.SizeVerCursor,
                lambda w, h: (E, h - E, w - 2 * E, E),
            ),
            (
                Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,  # type: ignore[attr-defined]
                Qt.CursorShape.SizeBDiagCursor,
                lambda w, h: (0, h - E, E, E),
            ),
            (
                Qt.Edge.RightEdge | Qt.Edge.BottomEdge,  # type: ignore[attr-defined]
                Qt.CursorShape.SizeFDiagCursor,
                lambda w, h: (w - E, h - E, E, E),
            ),
        ]

        self._handles: list[tuple[_ResizeHandle, object]] = [
            (_ResizeHandle(window, edges, cursor), geom_fn)
            for edges, cursor, geom_fn in specs
        ]

        window.installEventFilter(self)
        self._reposition()

    def _reposition(self) -> None:
        """Resize and raise all handles to match the current window geometry."""
        w = self._window.width()
        h = self._window.height()
        maximized = self._window.isMaximized()

        for handle, geom_fn in self._handles:
            if maximized:
                handle.hide()
            else:
                x, y, bw, bh = geom_fn(w, h)  # type: ignore[operator]
                handle.setGeometry(x, y, bw, bh)
                handle.raise_()
                handle.show()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: ANN001
        if obj is self._window and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.WindowStateChange,
            QEvent.Type.Show,
        ):
            self._reposition()
        return False  # never consume the event


# ══════════════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════════════


def apply_frameless(
    window: QMainWindow,
    title_bar_height: int = 36,
) -> ChromeController | _NoOpChromeController:
    """Make *window* frameless and attach custom resize handles.

    Call this **before** ``window.show()`` so that ``FramelessWindowHint``
    takes effect without a hide/re-show cycle.  If called on a visible
    window the caller must hide and re-show the window.

    On Wayland the function logs a warning, skips the frameless hint, and
    returns a :class:`_NoOpChromeController` so the rest of the code can
    call ``chrome.minimize()`` etc. safely without branching.

    Args:
        window: The :class:`QMainWindow` to configure.
        title_bar_height: Height in pixels of the
            :class:`~tp_transcriber.ui.widgets.titlebar.TitleBar` widget.
            Left and right resize handles start below this offset so they
            don't overlap the title bar's own drag + top-edge logic.

    Returns:
        :class:`ChromeController` on X11/Win/macOS,
        :class:`_NoOpChromeController` on Wayland.
    """
    platform = QGuiApplication.platformName().lower()
    if "wayland" in platform:
        log.warning(
            "TP Transcriber: Wayland detected — keeping native window frame. "
            "Custom title-bar chrome is disabled. "
            "Set QT_QPA_PLATFORM=xcb to force X11 mode."
        )
        return _NoOpChromeController()

    # Apply frameless flags.  Must be set before show() or the window needs
    # to be hidden and re-shown.
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setWindowFlag(Qt.WindowType.WindowSystemMenuHint, True)
    # Hint Qt that minimize / maximize buttons should exist (especially useful
    # on Windows where FramelessWindowHint strips WS_MINIMIZEBOX).
    window.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
    window.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)

    # Spin up the resize-handle manager (attaches to the window via
    # QObject parent + installEventFilter).
    _ResizeManager(window, title_bar_height)

    # On Windows, restore the WS_MINIMIZEBOX / WS_MAXIMIZEBOX styles that
    # FramelessWindowHint strips — required for showMinimized() to animate
    # correctly to the taskbar.
    if sys.platform == "win32":
        _Win32StyleFixer(window)

    return ChromeController(window)

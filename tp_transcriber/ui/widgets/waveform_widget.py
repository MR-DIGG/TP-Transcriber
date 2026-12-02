"""WaveformWidget — compact bar-graph visualisation of WAV amplitude.

A fixed-height QWidget (80px) that renders a peak waveform as thin 1px
vertical bars separated by 1px gaps, drawn with QPainter (antialiasing OFF
so edges stay crisp).

Bars left of the current playback position are drawn at full ACCENT opacity;
bars to the right are drawn at ~40 % opacity (alpha 102).

When ``set_clickable(True)`` is enabled, clicking anywhere on the widget
emits ``clicked_fraction(float)`` with the x-position normalised to
``[0.0, 1.0]`` — the AudioPlayerWidget uses this as its scrub interface.

Public API
----------
set_peaks(peaks: list[float])
    Supply normalised peak data (each value 0.0–1.0) from
    services.waveform.compute_peaks().

set_progress(fraction: float)
    0.0 = leftmost, 1.0 = rightmost.  Draws a 1px vertical cyan line at that
    position and dims bars to the right.

set_clickable(on: bool)
    When True the widget emits ``clicked_fraction`` on mouse press and
    shows the pointing-hand cursor.  Defaults to False so existing
    decorative uses keep working unchanged.

clear()
    Remove all peak data and reset progress.

Signals
-------
clicked_fraction(float)
    Emitted on mouse press when ``_clickable`` is True.  Value is the
    click x-coordinate divided by the widget width, clamped to [0, 1].
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from tp_transcriber.ui.theme import palette


class WaveformWidget(QWidget):
    """80px-tall waveform bar graph with a playback-progress overlay."""

    clicked_fraction = Signal(float)   # 0.0–1.0

    _BAR_W: int = 1      # bar width in pixels
    _GAP_W: int = 1      # gap between bars in pixels
    _STRIDE: int = _BAR_W + _GAP_W   # pixels per bar slot
    _DIM_ALPHA: int = 102            # ~40 % of 255

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(80)
        self.setObjectName("WaveformWidget")

        self._peaks: list[float] = []
        self._progress: float = 0.0
        self._clickable: bool = False

        self._color_full = QColor(palette.ACCENT)
        self._color_dim = QColor(palette.ACCENT)
        self._color_dim.setAlpha(self._DIM_ALPHA)
        self._color_line = QColor(palette.ACCENT)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_peaks(self, peaks: list[float]) -> None:
        """Set the peak data and trigger a repaint."""
        self._peaks = list(peaks)
        self.update()

    def set_progress(self, fraction: float) -> None:
        """Set the playback-progress fraction (0.0–1.0) and repaint."""
        self._progress = max(0.0, min(1.0, fraction))
        self.update()

    def clear(self) -> None:
        """Remove all peak data and reset progress."""
        self._peaks = []
        self._progress = 0.0
        self.update()

    def set_clickable(self, on: bool) -> None:
        """Enable or disable click-to-seek.

        Switches the cursor between pointing-hand (clickable) and the
        default arrow.  Also sets a ``clickable`` Qt property so
        stylesheets can target the disabled state via
        ``WaveformWidget[clickable="false"]``.
        """
        self._clickable = bool(on)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if self._clickable
            else Qt.CursorShape.ArrowCursor
        )
        # Re-polish so the [clickable="..."] selector in QSS picks up the
        # new property value.
        self.setProperty("clickable", "true" if self._clickable else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()

    # ------------------------------------------------------------------
    # Mouse interaction (click-to-seek)
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        """Emit ``clicked_fraction`` if the widget is in clickable mode."""
        if not self._clickable or self.width() <= 0:
            super().mousePressEvent(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        x = event.position().x()
        fraction = max(0.0, min(1.0, x / self.width()))
        self.clicked_fraction.emit(float(fraction))
        event.accept()

    # ------------------------------------------------------------------
    # Qt paint
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        # Crisp edges — no antialiasing
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        w = self.width()
        h = self.height()
        mid = h // 2

        if not self._peaks:
            # Empty state — just draw a faint centre hairline
            pen = QPen(QColor(palette.BORDER))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.drawLine(0, mid, w, mid)
            painter.end()
            return

        n_bars = w // self._STRIDE
        peaks = self._peaks

        # Interpolate/slice peaks to match available bar slots
        n_peaks = len(peaks)
        progress_x = int(self._progress * w)

        pen_full = QPen(self._color_full)
        pen_full.setWidth(self._BAR_W)
        pen_dim = QPen(self._color_dim)
        pen_dim.setWidth(self._BAR_W)
        pen_line = QPen(self._color_line)
        pen_line.setWidth(1)

        for i in range(n_bars):
            # Map bar index to a peak value via linear interpolation
            t = i / max(n_bars - 1, 1)
            idx_f = t * (n_peaks - 1)
            idx_lo = int(idx_f)
            idx_hi = min(idx_lo + 1, n_peaks - 1)
            frac = idx_f - idx_lo
            peak = peaks[idx_lo] * (1.0 - frac) + peaks[idx_hi] * frac

            bar_h = max(1, int(peak * h))
            y1 = mid - bar_h // 2
            y2 = y1 + bar_h - 1
            x = i * self._STRIDE

            # Left of progress → full; right → dim
            painter.setPen(pen_full if x <= progress_x else pen_dim)
            painter.drawLine(x, y1, x, y2)

        # Progress indicator: 1px vertical cyan line
        if self._progress > 0.0:
            painter.setPen(pen_line)
            painter.drawLine(progress_x, 0, progress_x, h - 1)

        painter.end()

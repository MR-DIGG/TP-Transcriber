"""Thin neon-blue accent lines with a soft glow halo.

These widgets are how the program signals "active surface boundary" — a 1px
bright-cyan strip with a ``QGraphicsDropShadowEffect`` cast in the same hue
so it visually bleeds a few pixels into the dark background.

Two flavours:

* :class:`NeonAccentLine` — a thin coloured strip that can be laid out as a
  horizontal or vertical separator inside a normal box layout.
* :func:`apply_neon_glow` — attaches the glow effect to any widget that
  already has a solid coloured fill (for example, a styled ``QSplitter``
  handle whose paint is driven by QSS).

Keep the blur radius small (≤ 14) so the halo reads as a *line* rather
than a wash; the goal is "TRON pin-stripe", not "neon billboard".
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QGraphicsDropShadowEffect, QWidget

# Default colour — keep this in sync with palette.ACCENT.
_NEON_BLUE = "#00F0FF"


def apply_neon_glow(
    widget: QWidget,
    *,
    color: str = _NEON_BLUE,
    blur_radius: int = 14,
    alpha: int = 200,
) -> QGraphicsDropShadowEffect:
    """Attach a centred drop-shadow effect to *widget* to fake a glow.

    Returns the effect so the caller can tweak it later if desired.
    """
    effect = QGraphicsDropShadowEffect(widget)
    qcolor = QColor(color)
    qcolor.setAlpha(alpha)
    effect.setColor(qcolor)
    effect.setBlurRadius(blur_radius)
    effect.setOffset(0, 0)
    widget.setGraphicsEffect(effect)
    return effect


class NeonAccentLine(QFrame):
    """1px-thin glowing accent strip.

    Args:
        orientation: ``Qt.Orientation.Horizontal`` (default) or
            ``Qt.Orientation.Vertical``.
        thickness: line thickness in pixels. Defaults to 1; values ≤ 2 keep
            the "thin pin-stripe" feel.
        color: hex string. Defaults to ACCENT cyan.
        glow: when True, attach a drop-shadow effect for the halo.
        parent: usual Qt parent.
    """

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Orientation.Horizontal,
        *,
        thickness: int = 1,
        color: str = _NEON_BLUE,
        glow: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("class", "NeonAccent")
        # Inline style so it overrides the global `QWidget { background-color }`
        # rule from the master stylesheet.
        self.setStyleSheet(
            f"background-color: {color}; border: none;"
        )
        self.setFrameShape(QFrame.Shape.NoFrame)

        if orientation == Qt.Orientation.Horizontal:
            self.setFixedHeight(thickness)
        else:
            self.setFixedWidth(thickness)

        if glow:
            apply_neon_glow(self, color=color)

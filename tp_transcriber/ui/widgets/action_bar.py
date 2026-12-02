"""ActionBar — the row of action buttons below the waveform / player.

Five operating modes controlled by ``set_mode()``:

    "empty"         All buttons hidden.  No banner.
    "entry"         TRANSCRIBE *or* RE-TRANSCRIBE + RENAME + DELETE visible.
                    Which transcribe-variant shows depends on the
                    ``has_transcript`` kwarg passed to ``set_mode``:
                      - has_transcript=False → "TRANSCRIBE"   (first-time)
                      - has_transcript=True  → "RE-TRANSCRIBE" (existing transcript)
                    Both emit transcribe-style signals that the controller
                    routes through the same _on_transcribe handler.
    "missing"       RENAME + DELETE visible.  ◇ MISSING SOURCE banner shown.
    "transcribing"  ◼ STOP button only — emits stop_clicked().

PLAY is no longer in this row.  Audio playback is owned by the
``AudioPlayerWidget`` that sits above the action bar.

Signals
-------
transcribe_clicked()           # emitted by TRANSCRIBE button (first-time)
re_transcribe_clicked()        # emitted by RE-TRANSCRIBE button (existing transcript)
rename_clicked()
delete_clicked()               # emitted by DELETE button in "entry" / "missing" mode
add_file_clicked()             # emitted by _AddFileScreen, forwarded by MainPane
stop_clicked()                 # emitted by ◼ STOP button in "transcribing" mode
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.ui.theme import palette

_Mode = str  # Literal["empty", "entry", "missing", "transcribing"]

# Inline QSS for the STOP button — error-magenta border/text so it reads as
# a destructive / cancel action.
_STOP_BTN_QSS = f"""
QPushButton#StopButton {{
    background-color: transparent;
    color: {palette.ERROR};
    border: 1px solid {palette.ERROR};
    padding: 8px 18px;
    font-family: "Inter", "Segoe UI", sans-serif;
    font-size: 12px;
    font-weight: 300;
    letter-spacing: 1.5px;
    min-height: 32px;
}}
QPushButton#StopButton:hover {{
    background-color: {palette.BG_ELEVATED};
    color: {palette.ERROR};
    border: 1px solid {palette.ERROR};
}}
QPushButton#StopButton:pressed {{
    background-color: {palette.BG_ELEVATED};
    color: #cc0055;
    border: 1px solid #cc0055;
}}
"""


class ActionBar(QWidget):
    """Button strip with mode-based visibility and an optional error banner."""

    transcribe_clicked = Signal()      # driven by TRANSCRIBE button (first-time)
    re_transcribe_clicked = Signal()   # driven by RE-TRANSCRIBE button (existing)
    rename_clicked = Signal()
    delete_clicked = Signal()          # driven by DELETE button
    add_file_clicked = Signal()        # legacy passthrough; emitted by _AddFileScreen
    stop_clicked = Signal()            # driven by ◼ STOP button in "transcribing" mode

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ActionBar")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        # ---- missing-source banner ------------------------------------
        self._banner = QLabel("◇  MISSING SOURCE", self)
        self._banner.setProperty("class", "MissingBanner")
        self._banner.setVisible(False)
        outer.addWidget(self._banner)

        # ---- button row -----------------------------------------------
        btn_row = QWidget(self)
        row_layout = QHBoxLayout(btn_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)

        def _btn(label: str) -> QPushButton:
            b = QPushButton(label, btn_row)
            row_layout.addWidget(b)
            return b

        # Two buttons share the same slot in "entry" mode — only one is
        # ever visible at a time, chosen by the ``has_transcript`` kwarg of
        # ``set_mode``.  When no transcript has been saved yet we show the
        # first-time TRANSCRIBE label; once a transcript exists the label
        # flips to RE-TRANSCRIBE.  This keeps the visual position of the
        # primary action button stable while still communicating the
        # difference in behaviour to the user.
        self._btn_transcribe = _btn("TRANSCRIBE")
        self._btn_re_transcribe = _btn("RE-TRANSCRIBE")
        self._btn_rename = _btn("RENAME")
        self._btn_delete = _btn("DELETE")
        self._btn_delete.setObjectName("DeleteButton")

        # ◼ STOP — only shown while a transcription is running
        self._btn_stop = _btn("◼  STOP")
        self._btn_stop.setObjectName("StopButton")
        self._btn_stop.setStyleSheet(_STOP_BTN_QSS)

        row_layout.addStretch(1)

        outer.addWidget(btn_row)

        # ---- wire signals --------------------------------------------
        self._btn_transcribe.clicked.connect(self.transcribe_clicked)
        self._btn_re_transcribe.clicked.connect(self.re_transcribe_clicked)
        self._btn_rename.clicked.connect(self.rename_clicked)
        self._btn_delete.clicked.connect(self.delete_clicked)
        self._btn_stop.clicked.connect(self.stop_clicked)

        # Start in empty mode
        self.set_mode("empty")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_mode(self, mode: _Mode, *, has_transcript: bool = True) -> None:
        """Switch button visibility and banner state.

        Mode visibility table:

        | Mode         | TRANSCRIBE* | RE-TRANSCRIBE* | RENAME | DELETE | STOP | Banner     |
        |--------------|-------------|----------------|--------|--------|------|------------|
        | empty        |      —      |        —       |   —    |   —    |  —   |     —      |
        | entry        |   ✓ / —     |     — / ✓      |   ✓    |   ✓    |  —   |     —      |
        | missing      |      —      |        —       |   ✓    |   ✓    |  —   | ◇ MISSING  |
        | transcribing |      —      |        —       |   —    |   —    |  ✓   |     —      |

        \\* In ``"entry"`` mode exactly one of TRANSCRIBE / RE-TRANSCRIBE is
        shown, selected by ``has_transcript``:
            - ``False`` → "TRANSCRIBE"   (no saved transcript yet — first run)
            - ``True``  → "RE-TRANSCRIBE" (existing transcript — re-run)

        Args:
            mode: One of ``"empty"``, ``"entry"``, ``"missing"``,
                ``"transcribing"``.  The legacy ``"file"`` mode maps to
                ``"empty"``.
            has_transcript: Only consulted in ``"entry"`` mode; chooses
                between the TRANSCRIBE and RE-TRANSCRIBE label.  Defaults
                to ``True`` so legacy callers keep the previous behaviour
                (RE-TRANSCRIBE visible in entry mode).
        """
        # Visibility table: (transcribe, re_transcribe, rename, delete, stop)
        # In "entry" mode the (transcribe, re_transcribe) pair is overridden
        # below based on has_transcript so exactly one of them is visible.
        _VISIBILITY: dict[str, tuple[bool, bool, bool, bool, bool]] = {
            "empty":         (False, False, False, False, False),
            "entry":         (False, True,  True,  True,  False),
            "missing":       (False, False, True,  True,  False),
            "transcribing":  (False, False, False, False, True),
        }

        vis = _VISIBILITY.get(mode, _VISIBILITY["empty"])
        show_transcribe = vis[0]
        show_re_transcribe = vis[1]
        if mode == "entry":
            # Flip which of the two share-a-slot buttons is visible.
            show_transcribe = not has_transcript
            show_re_transcribe = has_transcript

        self._btn_transcribe.setVisible(show_transcribe)
        self._btn_re_transcribe.setVisible(show_re_transcribe)
        self._btn_rename.setVisible(vis[2])
        self._btn_delete.setVisible(vis[3])
        self._btn_stop.setVisible(vis[4])

        self._banner.setVisible(mode == "missing")

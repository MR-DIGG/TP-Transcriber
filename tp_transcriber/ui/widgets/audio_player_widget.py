"""AudioPlayerWidget — the in-app player surface for named entries.

Composes the existing ``WaveformWidget`` with a compact transport row that
sits directly beneath it.  The waveform IS the scrubber: click anywhere on
it to seek.  The transport row carries a PLAY / PAUSE toggle button on the
left and a JetBrains-Mono ``mm:ss / mm:ss`` time readout on the right.

```
┌────────────────────────────────────────────────┐
│              WaveformWidget (80px)             │  ← click-to-seek
├────────────────────────────────────────────────┤
│  [ ▶ PLAY ]                     00:00 / 12:43  │  ← transport row
└────────────────────────────────────────────────┘
```

Public surface
--------------
``waveform`` (property)
    The underlying ``WaveformWidget``.  Exposed so existing peak-loading
    code in ``MainPane`` (the background ``_WaveformLoader``) keeps
    working unchanged.

``set_source(path: Path | None)``
    Hand the player a wav to load.  ``None`` unloads.  Always re-checks
    that the path exists on disk just before loading; if it has vanished
    since selection, the widget transitions to its disabled state and
    emits ``source_missing``.

``set_duration_hint(seconds: float | None)``
    Show the total runtime in the time readout *before* the media has
    actually loaded.  Useful because ``QMediaPlayer.duration`` only
    arrives asynchronously a moment after ``setSource``.

``set_enabled_playback(on: bool)``
    Master enable/disable.  When ``False``: the play button is greyed
    out, the waveform is not clickable, the time readout shows
    ``--:-- / --:--``, and any in-flight playback is stopped.  This is
    how the MainPane wires the "missing source" requirement.

``clear()``
    Wipe peaks, source, and time display.  Idempotent.

Signals
-------
source_missing()
    Emitted when the user clicks PLAY but the source path has vanished
    from disk.  The widget downgrades itself to the disabled state
    immediately; ``MainPane`` re-emits this so the status bar can show
    "Source missing".

playback_error(str)
    Re-emitted from the underlying ``AudioPlayer`` for surfacing to the
    status bar.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.services.audio_player import AudioPlayer
from tp_transcriber.ui.widgets.waveform_widget import WaveformWidget


# Glyph + label combined.  Keep both so the button reads at a glance even
# without colour cues — the requirement asks for "play" and "pause", and a
# button labelled "PLAY" is more discoverable than a raw glyph.
_PLAY_LABEL = "▶  PLAY"   # ▶  PLAY
_PAUSE_LABEL = "❚❚  PAUSE"  # ❚❚ PAUSE


class AudioPlayerWidget(QWidget):
    """Compound player: waveform + transport row, driven by ``AudioPlayer``."""

    source_missing = Signal()
    playback_error = Signal(str)
    # Forwarded from the underlying ``AudioPlayer`` — emitted every time
    # the playback position changes (~50 ms cadence while playing).  The
    # transcript view subscribes to this for karaoke highlighting.
    position_changed = Signal(int)   # milliseconds

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AudioPlayer")

        # ── Underlying audio service ─────────────────────────────────────
        self._player = AudioPlayer(self)

        # ── State ───────────────────────────────────────────────────────
        self._source_path: Optional[Path] = None
        self._duration_ms: int = 0
        # Holds the duration *hint* passed via ``set_duration_hint`` so
        # we can render an accurate total even before media has loaded.
        # Falls back to real duration once QMediaPlayer reports it.
        self._duration_hint_ms: int = 0
        self._enabled: bool = True

        # ── Layout ──────────────────────────────────────────────────────
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self._waveform = WaveformWidget(self)
        outer.addWidget(self._waveform)

        transport = QWidget(self)
        transport.setObjectName("PlayerTransport")
        row = QHBoxLayout(transport)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self._play_btn = QPushButton(_PLAY_LABEL, transport)
        self._play_btn.setObjectName("PlayPauseButton")
        self._play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play_btn.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        row.addWidget(self._play_btn)

        row.addStretch(1)

        self._time_label = QLabel("--:-- / --:--", transport)
        self._time_label.setObjectName("PlayerTime")
        self._time_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        # Guarantee enough room for "hh:mm:ss / hh:mm:ss" in monospace so the
        # label never clips or wraps at narrow widget widths.
        self._time_label.setMinimumWidth(150)
        row.addWidget(self._time_label)

        outer.addWidget(transport)

        # ── Wire signals ────────────────────────────────────────────────
        self._play_btn.clicked.connect(self._on_toggle_clicked)
        self._waveform.clicked_fraction.connect(self._on_waveform_scrub)
        self._player.state_changed.connect(self._on_state_changed)
        self._player.position_changed.connect(self._on_position_changed)
        self._player.duration_changed.connect(self._on_duration_changed)
        self._player.error_occurred.connect(self._on_player_error)

        # Default to enabled-but-empty — the parent will call
        # ``set_enabled_playback`` once it knows the entry status.
        self.set_enabled_playback(True)
        self._update_time_label()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def waveform(self) -> WaveformWidget:
        """The underlying waveform widget (for existing peak-loader plumbing)."""
        return self._waveform

    def set_source(self, path: Path | None) -> None:
        """Load *path* into the audio player.

        Always re-stats the file just before loading so a path that has
        gone missing since entry selection is caught here.  In that
        case the widget transitions to disabled and emits
        ``source_missing``.
        """
        if path is None:
            self._source_path = None
            self._player.set_source(None)
            self._duration_ms = 0
            self._update_time_label()
            return

        # Recheck disk existence *now*.
        if not path.exists():
            self._source_path = None
            self._player.set_source(None)
            self.set_enabled_playback(False)
            self.source_missing.emit()
            return

        self._source_path = path
        self._player.set_source(path)

    def set_duration_hint(self, seconds: float | None) -> None:
        """Display a total runtime before media has finished loading."""
        if seconds is None or seconds < 0:
            self._duration_hint_ms = 0
        else:
            self._duration_hint_ms = int(seconds * 1000)
        self._update_time_label()

    def set_enabled_playback(self, on: bool) -> None:
        """Master enable / disable for the player.

        When disabled, kills any active playback, greys the button,
        makes the waveform un-clickable, and dims the time readout.
        """
        on = bool(on)
        self._enabled = on
        if not on:
            # Tear down playback immediately.
            self._player.stop()
        self._play_btn.setEnabled(on)
        self._waveform.set_clickable(on)
        # ``[disabled]`` selector in QSS — true while the strip is off.
        self._time_label.setProperty("disabled", "true" if not on else "false")
        style = self._time_label.style()
        if style is not None:
            style.unpolish(self._time_label)
            style.polish(self._time_label)
        self._update_time_label()

    def clear(self) -> None:
        """Reset everything: stop playback, drop source, wipe peaks."""
        self._player.stop()
        self._player.set_source(None)
        self._source_path = None
        self._duration_ms = 0
        self._duration_hint_ms = 0
        self._waveform.clear()
        self._update_time_label()
        # Always show PLAY label after a clear.
        self._play_btn.setText(_PLAY_LABEL)

    # ------------------------------------------------------------------
    # Internal slots
    # ------------------------------------------------------------------

    def _on_toggle_clicked(self) -> None:
        """User pressed the PLAY/PAUSE button."""
        # Spec: re-check disk on every play attempt.  If the source has
        # disappeared since selection, downgrade and bail.
        if self._source_path is None or not self._source_path.exists():
            self._source_path = None
            self._player.set_source(None)
            self.set_enabled_playback(False)
            self.source_missing.emit()
            return
        self._player.toggle()

    def _on_waveform_scrub(self, fraction: float) -> None:
        """User clicked on the waveform to seek."""
        if not self._enabled:
            return
        # Prefer the *real* duration once known; fall back to the hint
        # so scrubbing works even in the brief window before media has
        # loaded.
        total_ms = self._duration_ms or self._duration_hint_ms
        if total_ms <= 0:
            return
        self._player.seek(int(fraction * total_ms))
        # Repaint immediately so the user gets feedback even before the
        # next position tick fires.
        self._waveform.set_progress(fraction)

    def _on_state_changed(self, state: str) -> None:
        """``AudioPlayer`` told us the playback state changed."""
        if state == "playing":
            self._play_btn.setText(_PAUSE_LABEL)
        else:
            self._play_btn.setText(_PLAY_LABEL)
            if state == "stopped":
                # End-of-media (or explicit stop) → snap progress to 0.
                self._waveform.set_progress(0.0)

    def _on_position_changed(self, ms: int) -> None:
        """Position update from the player — drive the waveform + readout.

        Also re-emits as ``position_changed`` so anything outside the
        widget (the transcript-view karaoke highlight, primarily) can
        subscribe without reaching through to the underlying
        ``AudioPlayer``.
        """
        total_ms = self._duration_ms or self._duration_hint_ms
        if total_ms > 0:
            self._waveform.set_progress(max(0.0, min(1.0, ms / total_ms)))
        self._update_time_label(current_ms=ms)
        self.position_changed.emit(int(ms))

    def _on_duration_changed(self, ms: int) -> None:
        """The media reported its true duration — replace the hint."""
        self._duration_ms = max(0, int(ms))
        self._update_time_label()

    def _on_player_error(self, msg: str) -> None:
        """Surface playback errors and disable the strip."""
        self.set_enabled_playback(False)
        self.playback_error.emit(msg)

    # ------------------------------------------------------------------
    # Time-label rendering
    # ------------------------------------------------------------------

    def _update_time_label(self, *, current_ms: int | None = None) -> None:
        """Re-render ``mm:ss / mm:ss``."""
        total_ms = self._duration_ms or self._duration_hint_ms
        if not self._enabled and current_ms is None:
            # Fully disabled state: dim placeholder.
            if total_ms > 0:
                self._time_label.setText(f"--:-- / {_fmt_ms(total_ms)}")
            else:
                self._time_label.setText("--:-- / --:--")
            return

        cur = current_ms if current_ms is not None else self._player.position_ms
        if total_ms <= 0:
            self._time_label.setText(f"{_fmt_ms(cur)} / --:--")
        else:
            self._time_label.setText(f"{_fmt_ms(cur)} / {_fmt_ms(total_ms)}")


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def _fmt_ms(ms: int) -> str:
    """Format a duration in milliseconds as ``mm:ss`` (or ``hh:mm:ss``)."""
    if ms is None or ms < 0:
        ms = 0
    total_sec = int(ms // 1000)
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"

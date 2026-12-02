"""AudioPlayer — headless QtMultimedia wrapper for WAV playback.

This service is the *audio brain* behind ``AudioPlayerWidget``.  It owns a
``QMediaPlayer`` and a ``QAudioOutput`` and exposes a small, string-typed
signal surface so the rest of the app never has to import Qt enums.

Design contract
---------------
- One signal per state transition or value update.
- Strings, not Qt enums, on the public surface.  Three states are emitted:
  ``"stopped"``, ``"playing"``, ``"paused"``.
- ``play()`` always *restarts from the beginning* when the player is in
  ``"stopped"`` state — including the natural stop that fires when audio
  reaches end-of-media.  This is the feature spec:

      "When it is done playing, it should stop. Pressing play again
      should restart it."

- ``set_source(None)`` unloads cleanly.  Safe to call repeatedly.
- The owning widget can do its own existence check before calling
  ``set_source`` so disappearing files don't surface as opaque Qt errors.

Public surface
--------------
Signals:
    state_changed(str)        — "stopped" | "playing" | "paused"
    position_changed(int)     — current position in milliseconds
    duration_changed(int)     — total duration in milliseconds
    error_occurred(str)       — human-readable error message

Methods:
    set_source(path: Path | None)
    play()                    — restarts from 0 when state is "stopped"
    pause()
    stop()
    toggle()                  — play() if not playing, pause() otherwise
    seek(ms: int)             — clamped to [0, duration]

Properties:
    state -> str
    position_ms -> int
    duration_ms -> int
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer


# Public state strings used on the signal surface.
_STATE_STOPPED = "stopped"
_STATE_PLAYING = "playing"
_STATE_PAUSED = "paused"


class AudioPlayer(QObject):
    """Headless audio player exposing a string-typed signal surface."""

    state_changed = Signal(str)        # "stopped" | "playing" | "paused"
    position_changed = Signal(int)     # ms
    duration_changed = Signal(int)     # ms
    error_occurred = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        # NOTE: ``QAudioOutput`` *must* be held on ``self``.  If it falls
        # out of scope, ``QMediaPlayer`` silently mutes itself on some Qt
        # builds — this is a known footgun.
        self._audio_out = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio_out)

        # Re-emit Qt-side events as our string-typed signals.
        #
        # NOTE: we deliberately route every Qt signal through a Python slot
        # rather than a direct signal-to-signal forward.  QMediaPlayer's
        # ``positionChanged`` and ``durationChanged`` both emit
        # ``qlonglong``; our public signals are declared ``Signal(int)``.
        # PySide6 coerces ``qlonglong → int`` happily when the target is a
        # callable, but a *signal-to-signal* chain is strict about
        # signatures and fails at connect time with::
        #
        #     RuntimeError: Failed to connect signal durationChanged(qlonglong)
        #
        # Routing through a slot side-steps the strict-typing path and
        # gives us a single place to cast to plain ``int``.
        self._player.playbackStateChanged.connect(self._on_qt_state)
        self._player.positionChanged.connect(self._on_qt_position)
        self._player.durationChanged.connect(self._on_qt_duration)
        self._player.mediaStatusChanged.connect(self._on_qt_media_status)
        self._player.errorOccurred.connect(self._on_qt_error)

        # ``QMediaPlayer.positionChanged`` only fires roughly once per
        # second by default — not smooth enough for a scrubber.  We
        # poll every 50 ms while playback is active and feed the result
        # through ``position_changed`` ourselves.  The Qt-native signal
        # is still connected so duration updates and pause-time snaps
        # are not missed.
        self._tick = QTimer(self)
        self._tick.setInterval(50)
        self._tick.timeout.connect(self._emit_position)

        self._source: Optional[Path] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_source(self, path: Path | None) -> None:
        """Load *path* as the audio source.  ``None`` unloads.

        Stops any in-flight playback first so the new source starts
        cleanly from frame 0.
        """
        # Stop whatever is happening so the state transitions are clean.
        self._tick.stop()
        if self._player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self._player.stop()

        self._source = path
        if path is None:
            self._player.setSource(QUrl())
            self.duration_changed.emit(0)
            self.position_changed.emit(0)
            return

        self._player.setSource(QUrl.fromLocalFile(str(path)))

    def play(self) -> None:
        """Begin or resume playback.

        Restarts from 0 when currently stopped (including the natural
        stop that fires when playback reaches end-of-media).
        """
        if self._player.source().isEmpty():
            return

        if self._player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            # Either never played, or naturally ended.  Either way the
            # spec is "restart from the start".
            self._player.setPosition(0)

        self._player.play()
        self._tick.start()

    def pause(self) -> None:
        """Pause playback at the current position."""
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        self._tick.stop()

    def stop(self) -> None:
        """Stop playback entirely and reset position to 0."""
        self._tick.stop()
        if self._player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self._player.stop()
        # ``stop()`` already resets internal position, but emit
        # explicitly so any consumer that hasn't received the Qt-native
        # positionChanged yet sees 0 immediately.
        self.position_changed.emit(0)

    def toggle(self) -> None:
        """Play if not playing, otherwise pause."""
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.pause()
        else:
            self.play()

    def seek(self, ms: int) -> None:
        """Seek to *ms* in the current source.  Clamped to [0, duration]."""
        duration = self._player.duration()
        if duration <= 0:
            target = max(0, int(ms))
        else:
            target = max(0, min(int(ms), duration))
        self._player.setPosition(target)
        # ``setPosition`` is asynchronous on some backends — emit the
        # target immediately so the UI doesn't lag behind the user's
        # click.
        self.position_changed.emit(target)

    # ------------------------------------------------------------------
    # Read-only properties
    # ------------------------------------------------------------------

    @property
    def state(self) -> str:
        return _qt_state_to_str(self._player.playbackState())

    @property
    def position_ms(self) -> int:
        return int(self._player.position())

    @property
    def duration_ms(self) -> int:
        return int(self._player.duration())

    # ------------------------------------------------------------------
    # Qt → string-signal bridges
    # ------------------------------------------------------------------

    def _on_qt_state(self, qt_state) -> None:
        self.state_changed.emit(_qt_state_to_str(qt_state))
        # Belt-and-braces: stop the position ticker outside playing.
        if qt_state != QMediaPlayer.PlaybackState.PlayingState:
            self._tick.stop()

    def _on_qt_position(self, ms: int) -> None:
        # The 50 ms tick is the primary driver; this catches duration
        # updates that ship a position with them, plus seek-snap events.
        self.position_changed.emit(int(ms))

    def _on_qt_duration(self, ms: int) -> None:
        # Qt emits ``qlonglong``; cast to plain ``int`` so our
        # ``Signal(int)`` is happy and downstream code never has to
        # think about 64-bit integer types.
        self.duration_changed.emit(int(ms))

    def _on_qt_media_status(self, status) -> None:
        """End-of-media → stop + position 0.

        This is the "stops when it's done" half of the spec.  The
        ``play()`` method then restarts from 0 on the next press because
        the player is in ``StoppedState`` at that point.
        """
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._player.stop()
            # ``stop()`` will fire playbackStateChanged → state_changed
            # naturally, but emit position(0) explicitly so the
            # waveform progress line snaps back to the start.
            self.position_changed.emit(0)
            self._tick.stop()

    def _on_qt_error(self, *_args) -> None:
        # ``errorOccurred`` signature differs slightly between Qt
        # versions; we don't care about the enum, just the string.
        msg = self._player.errorString() or "Audio playback error"
        self.error_occurred.emit(msg)

    def _emit_position(self) -> None:
        """Driven by the 50 ms timer while playback is active."""
        self.position_changed.emit(int(self._player.position()))


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def _qt_state_to_str(qt_state) -> str:
    """Map a Qt ``PlaybackState`` enum value to one of our public strings."""
    if qt_state == QMediaPlayer.PlaybackState.PlayingState:
        return _STATE_PLAYING
    if qt_state == QMediaPlayer.PlaybackState.PausedState:
        return _STATE_PAUSED
    return _STATE_STOPPED

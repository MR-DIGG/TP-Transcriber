"""Smoke tests for ``services.audio_player.AudioPlayer``.

These tests need a ``QApplication`` to spin the Qt event loop because
``QMediaPlayer`` and ``QAudioOutput`` are Qt objects.  They do NOT need
an actual audio output device — we exercise the state-machine and signal
plumbing only.

If PySide6's multimedia plugin can't load (some headless CI boxes), the
whole module is skipped.
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

# Skip the entire module if QtMultimedia isn't usable in this environment.
pytest.importorskip("PySide6.QtMultimedia")

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    """Module-wide QApplication so QObjects can be constructed."""
    app = QCoreApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def silent_wav(tmp_path: Path) -> Path:
    """A tiny mono 16-bit 8 kHz silent WAV — 0.25 seconds long."""
    path = tmp_path / "silent.wav"
    n_frames = 2000  # 0.25s at 8 kHz
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(struct.pack(f"<{n_frames}h", *([0] * n_frames)))
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_player_constructs_without_source(qapp):
    """Construction alone should not throw, even with no source set."""
    from tp_transcriber.services.audio_player import AudioPlayer
    p = AudioPlayer()
    assert p.state == "stopped"
    assert p.position_ms == 0


def test_set_source_then_clear(qapp, silent_wav):
    """set_source(path) then set_source(None) is a clean round-trip."""
    from tp_transcriber.services.audio_player import AudioPlayer
    p = AudioPlayer()
    p.set_source(silent_wav)
    p.set_source(None)
    # State must be stopped after unloading.
    assert p.state == "stopped"


def test_seek_clamps_to_duration(qapp, silent_wav):
    """Seeking past the end of the file must be clamped, not silently broken."""
    from tp_transcriber.services.audio_player import AudioPlayer
    p = AudioPlayer()
    p.set_source(silent_wav)
    # Even though duration may not have arrived yet, seek must not crash.
    p.seek(-500)        # before start
    p.seek(99_999_999)  # after end
    # Position is non-negative.
    assert p.position_ms >= 0


def test_state_to_string_helper(qapp):
    """The Qt-enum → string mapper covers the three public states."""
    from PySide6.QtMultimedia import QMediaPlayer
    from tp_transcriber.services.audio_player import _qt_state_to_str
    assert _qt_state_to_str(QMediaPlayer.PlaybackState.PlayingState) == "playing"
    assert _qt_state_to_str(QMediaPlayer.PlaybackState.PausedState) == "paused"
    assert _qt_state_to_str(QMediaPlayer.PlaybackState.StoppedState) == "stopped"


def test_play_on_empty_source_is_noop(qapp):
    """play() with no source loaded must not crash."""
    from tp_transcriber.services.audio_player import AudioPlayer
    p = AudioPlayer()
    p.play()  # must not raise
    assert p.state == "stopped"

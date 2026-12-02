"""Smoke tests for ``ui.widgets.audio_player_widget.AudioPlayerWidget``.

These tests are deliberately UI-light: we construct the widget, set a
synthetic duration hint, and verify that user-facing behaviour holds:

  * waveform-click → seek through to AudioPlayer
  * missing source → ``source_missing`` signal fires
  * clear() returns to PLAY label and ``--:-- / --:--`` readout

We don't exercise real playback (that would need an audio sink) — the
service-level tests in test_audio_player.py cover the QMediaPlayer
plumbing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtMultimedia")

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    app = QCoreApplication.instance() or QApplication([])
    yield app


def test_widget_constructs(qapp):
    from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
    w = AudioPlayerWidget()
    # Default state: enabled, time placeholder visible.
    assert w._time_label.text() == "--:-- / --:--"


def test_set_duration_hint_renders_total(qapp):
    from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
    w = AudioPlayerWidget()
    w.set_duration_hint(125.0)  # 2:05
    assert "/ 02:05" in w._time_label.text()


def test_clear_returns_to_play_label(qapp):
    from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
    w = AudioPlayerWidget()
    w.set_duration_hint(60.0)
    w.clear()
    assert w._time_label.text() == "--:-- / --:--"
    assert "PLAY" in w._play_btn.text()


def test_missing_source_signal_fires_on_play(qapp, tmp_path: Path):
    """Clicking play after the source has disappeared emits source_missing."""
    from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
    w = AudioPlayerWidget()

    bogus = tmp_path / "definitely_does_not_exist.wav"
    # set_source on a non-existent path should immediately downgrade and emit.
    received: list[bool] = []
    w.source_missing.connect(lambda: received.append(True))
    w.set_source(bogus)
    assert received == [True]
    # And the widget greys itself out.
    assert not w._play_btn.isEnabled()


def test_waveform_scrub_seeks_player(qapp, monkeypatch):
    """Clicking the waveform routes a seek through to AudioPlayer."""
    from tp_transcriber.ui.widgets.audio_player_widget import AudioPlayerWidget
    w = AudioPlayerWidget()
    w.set_duration_hint(100.0)  # 100s = 100_000 ms

    seek_calls: list[int] = []
    monkeypatch.setattr(w._player, "seek", lambda ms: seek_calls.append(int(ms)))

    # Simulate the waveform emitting a scrub at the halfway mark.
    w.waveform.clicked_fraction.emit(0.5)
    assert seek_calls and 49_000 <= seek_calls[0] <= 51_000

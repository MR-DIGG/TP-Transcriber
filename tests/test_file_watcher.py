"""Tests for ``services.file_watcher.WavFolderWatcher``.

These tests spin up a real ``QApplication`` and use ``QTimer`` / event-loop
processing to verify the debounced ``changed`` signal behaviour.

Strategy
--------
- We create a temporary directory, point a ``WavFolderWatcher`` at it, and
  then trigger filesystem events by touching / removing files inside it.
- The debounce timer fires after 200 ms, so we pump the Qt event loop for up
  to 500 ms and assert that ``changed`` fired *exactly once*.
- All tests are isolated: each gets a fresh watcher instance (function scope)
  so signal counters never bleed between cases.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication


# ---------------------------------------------------------------------------
# QApplication fixture (module-scoped — one instance per test run)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    """Module-scoped QApplication required by all Qt objects."""
    app = QCoreApplication.instance() or QApplication([])
    yield app


# ---------------------------------------------------------------------------
# Helper: pump the Qt event loop for *ms* milliseconds
# ---------------------------------------------------------------------------

def _pump(ms: int) -> None:
    """Process Qt events for at least *ms* milliseconds.

    Uses a QTimer to schedule a quit on the application's event loop rather
    than a busy-wait, so Qt timers fire correctly during the wait.
    """
    app = QCoreApplication.instance()
    assert app is not None, "QApplication must exist before calling _pump()"

    loop_quit = QTimer()
    loop_quit.setSingleShot(True)
    loop_quit.setInterval(ms)
    loop_quit.timeout.connect(app.quit)
    loop_quit.start()
    app.exec()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def watched_dir(tmp_path: Path) -> Path:
    """A temporary directory guaranteed to exist before the watcher starts."""
    d = tmp_path / "wavs"
    d.mkdir()
    return d


@pytest.fixture()
def watcher(qapp, watched_dir: Path):
    """A fresh WavFolderWatcher pointed at *watched_dir*."""
    from tp_transcriber.services.file_watcher import WavFolderWatcher

    w = WavFolderWatcher()
    w.set_directory(watched_dir)
    yield w
    # Clean up: stop any pending timer so it doesn't fire after the test.
    w.set_directory(None)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestWavFolderWatcher:

    def test_changed_fires_on_wav_addition(self, watcher, watched_dir: Path) -> None:
        """Touching a .wav inside the watched dir emits ``changed`` exactly once."""
        count = 0

        def on_changed():
            nonlocal count
            count += 1

        watcher.changed.connect(on_changed)

        # Create a .wav file to trigger the directory-changed event.
        (watched_dir / "recording_01.wav").touch()

        # Pump for 500 ms — the debounce fires at 200 ms, well within budget.
        _pump(500)

        assert count == 1, f"expected 1 emission, got {count}"

    def test_burst_coalesces_to_single_emission(self, watcher, watched_dir: Path) -> None:
        """Multiple rapid file creations must produce only one ``changed`` signal."""
        count = 0

        def on_changed():
            nonlocal count
            count += 1

        watcher.changed.connect(on_changed)

        # Simulate a burst: touch several files without yielding to the event loop.
        for i in range(10):
            (watched_dir / f"burst_{i:02d}.wav").touch()

        _pump(500)

        assert count == 1, f"burst should coalesce to 1 emission, got {count}"

    def test_changed_fires_on_wav_removal(self, watcher, watched_dir: Path) -> None:
        """Removing a .wav file emits ``changed``."""
        wav = watched_dir / "to_delete.wav"
        wav.touch()

        # Let the creation event settle before setting up the counter.
        _pump(400)

        count = 0

        def on_changed():
            nonlocal count
            count += 1

        watcher.changed.connect(on_changed)

        wav.unlink()
        _pump(500)

        assert count == 1

    def test_set_directory_none_stops_events(self, qapp, watched_dir: Path) -> None:
        """After ``set_directory(None)``, FS events must not emit ``changed``."""
        from tp_transcriber.services.file_watcher import WavFolderWatcher

        w = WavFolderWatcher()
        w.set_directory(watched_dir)

        count = 0

        def on_changed():
            nonlocal count
            count += 1

        w.changed.connect(on_changed)

        # Detach watcher before touching the file.
        w.set_directory(None)
        (watched_dir / "ignored.wav").touch()
        _pump(500)

        assert count == 0, f"expected 0 emissions after clear, got {count}"

    def test_directory_getter(self, qapp, watched_dir: Path) -> None:
        """``directory()`` returns the path passed to ``set_directory``."""
        from tp_transcriber.services.file_watcher import WavFolderWatcher

        w = WavFolderWatcher()
        assert w.directory() is None

        w.set_directory(watched_dir)
        assert w.directory() == watched_dir

        w.set_directory(None)
        assert w.directory() is None

    def test_set_directory_replaces_previous(self, qapp, tmp_path: Path) -> None:
        """Calling ``set_directory`` twice watches only the second directory."""
        from tp_transcriber.services.file_watcher import WavFolderWatcher

        dir_a = tmp_path / "a"
        dir_a.mkdir()
        dir_b = tmp_path / "b"
        dir_b.mkdir()

        w = WavFolderWatcher()
        w.set_directory(dir_a)
        w.set_directory(dir_b)

        assert w.directory() == dir_b

        count = 0

        def on_changed():
            nonlocal count
            count += 1

        w.changed.connect(on_changed)

        # Touch a file in the OLD directory — should NOT fire.
        (dir_a / "old.wav").touch()
        _pump(500)
        assert count == 0, "event from old dir should be ignored"

        # Touch a file in the NEW directory — SHOULD fire.
        (dir_b / "new.wav").touch()
        _pump(500)
        assert count == 1

        w.set_directory(None)

    def test_missing_directory_does_not_crash(self, qapp) -> None:
        """Pointing the watcher at a non-existent path must not raise."""
        from tp_transcriber.services.file_watcher import WavFolderWatcher

        w = WavFolderWatcher()
        nonexistent = Path("/tmp/tp_transcriber_nonexistent_12345")
        # Should not raise even if the path doesn't exist.
        w.set_directory(nonexistent)
        assert w.directory() == nonexistent
        w.set_directory(None)

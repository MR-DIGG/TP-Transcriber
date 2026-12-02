"""WavFolderWatcher — debounced Qt file-system watcher for .wav directories.

Wraps ``QFileSystemWatcher`` and coalesces rapid bursts of filesystem events
(e.g. a Finder copy of 20 wav files fires 60+ events in a few milliseconds)
into a single ``changed`` emission via a 200 ms single-shot debounce timer.

Design decisions
----------------
- We watch the **directory**, not individual files.  Watching every .wav
  individually would exhaust OS file-descriptor limits in large collections
  and is unnecessary — a directory-level event covers additions, deletions,
  and renames equally well.
- ``set_directory(None)`` clears the watcher cleanly; any previously watched
  directory is removed before a new one is added.
- If the watched directory is *removed* mid-watch, ``QFileSystemWatcher``
  emits ``directoryChanged`` with the (now-gone) path; we still start the
  debounce timer and emit ``changed`` so the consumer can re-scan and discover
  the gone state.

Public surface
--------------
Signals:
    changed()   — emitted once after a debounced filesystem event burst.

Methods:
    set_directory(path: Path | None) -> None
    directory() -> Path | None

Wave 3 contract
---------------
Wave 3 (main_window.py) will:
    1. Instantiate one ``WavFolderWatcher`` per ``MainWindow``.
    2. Call ``set_directory(path)`` from ``_open_directory``.
    3. Connect ``changed`` → ``_open_directory(current_dir)`` to trigger a
       re-scan whenever the filesystem changes under the watched folder.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal


_DEBOUNCE_MS = 200  # coalesce burst events into one emission


class WavFolderWatcher(QObject):
    """Watches one directory for .wav file additions, removals, and renames.

    Coalesces rapid bursts of filesystem events into a single ``changed``
    emission via a 200 ms debounce timer.
    """

    changed = Signal()  # emitted once after a debounced filesystem event burst

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_directory_changed)

        # Single-shot debounce timer.  Restarted on every raw FS event so
        # that only the *last* event in a burst triggers the emission.
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(_DEBOUNCE_MS)
        self._debounce.timeout.connect(self.changed)

        self._directory: Path | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_directory(self, path: Path | None) -> None:
        """Start watching *path*, or clear the watcher when *path* is ``None``.

        Removes any previously watched directory before adding the new one.
        Safe to call repeatedly with the same path.
        """
        # Remove every currently watched directory.
        existing = self._watcher.directories()
        if existing:
            self._watcher.removePaths(existing)

        # Cancel any in-flight debounce from the old directory.
        self._debounce.stop()

        self._directory = path

        if path is not None:
            # addPath returns False (and does nothing) if the path doesn't
            # exist yet.  We accept this gracefully; the caller is responsible
            # for providing a valid directory.  If it's added successfully,
            # Qt will start delivering directoryChanged events.
            self._watcher.addPath(str(path))

    def directory(self) -> Path | None:
        """Return the currently watched directory, or ``None`` if unset."""
        return self._directory

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _on_directory_changed(self, _path: str) -> None:
        """Called by Qt on any directory-level filesystem event.

        Restarts the debounce timer so that only the final event in a rapid
        burst results in a ``changed`` emission.
        """
        # Calling start() on a running QTimer restarts it from zero — this
        # is the standard Qt debounce idiom and means only the *last* event
        # in a rapid burst will actually trigger the timeout.
        self._debounce.start()

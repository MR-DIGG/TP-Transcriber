"""Ties the window, the transcription queue, Truly and the tray icon together."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from tp_transcriber.config import APP_DISPLAY_NAME, TRULY_DIR, TRULY_PORT
from tp_transcriber.core import settings as settings_store
from tp_transcriber.core.engine import Engine
from tp_transcriber.truly import connection
from tp_transcriber.truly.server import TrulyBridge, TrulyServer

log = logging.getLogger(__name__)

INSTANCE_NAME = "TPTranscriber-one-copy"


def send_to_running_copy(message: str) -> bool:
    """If TP is already running, hand it *message* and return True."""
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_NAME)
    if not sock.waitForConnected(500):
        return False
    sock.write(message.encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


class Controller(QObject):
    _quit_requested = Signal()
    _engine_changed = Signal()

    def __init__(self, app: QApplication, engine: Engine, background: bool,
                 icon: Optional[QIcon] = None, model_available=None) -> None:
        super().__init__()
        from tp_transcriber.ui.main_window import MainWindow

        self.app = app
        self.engine = engine
        self.background = background
        self.icon = icon or QIcon()
        self.settings = settings_store.load()
        self._truly_error = ""
        self._quit_when_idle = False
        self._user_opened = not background

        self.bridge = TrulyBridge(
            engine,
            get_settings=lambda: self.settings,
            model_available=model_available or (lambda size: True),
        )
        self.server = TrulyServer(
            self.bridge,
            get_secret=lambda: self.settings.truly_secret,
            on_quit=self._quit_requested.emit,
            port=TRULY_PORT,
        )
        self._quit_requested.connect(self._on_truly_quit)
        self._engine_changed.connect(self._maybe_quit)
        engine.listen(lambda kind, job: self._engine_changed.emit())

        self._local = QLocalServer(self)
        QLocalServer.removeServer(INSTANCE_NAME)
        self._local.listen(INSTANCE_NAME)
        self._local.newConnection.connect(self._on_local)

        self.window = MainWindow(engine, self.settings, truly_status=self.truly_status)
        self.window.set_background_session(background)
        self.window.truly_toggled.connect(self.set_truly)
        if not self.icon.isNull():
            self.window.setWindowIcon(self.icon)

        self.tray: Optional[QSystemTrayIcon] = None
        if background:
            self._make_tray()

        if self.settings.truly_enabled or background:
            self._start_server()
            if self.settings.truly_enabled:
                self._refresh_connection_file()
        self.window.set_truly_checked(self.settings.truly_enabled)

    # ── showing ────────────────────────────────────────────────────────
    def show_window(self) -> None:
        self._user_opened = True
        self.window.bring_to_front()

    def _make_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self.icon, self)
        tray.setToolTip(f"{APP_DISPLAY_NAME} (working for Truly)")
        menu = QMenu()
        menu.addAction("Open TP", self.show_window)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_now)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.show_window()
            if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None
        )
        tray.show()
        self.tray = tray
        self._tray_menu = menu

    def _on_local(self) -> None:
        sock = self._local.nextPendingConnection()
        if sock is None:
            return

        def _read() -> None:
            msg = bytes(sock.readAll()).decode("utf-8", "replace")
            if msg.startswith("show"):
                self.show_window()
                files = [Path(p) for p in msg.splitlines()[1:] if p.strip()]
                if files:
                    self.window.add_files(files)
            # "background": another copy was started by Truly; we serve her already.

        sock.readyRead.connect(_read)
        if sock.bytesAvailable():
            _read()

    # ── Truly ──────────────────────────────────────────────────────────
    def truly_status(self) -> str:
        if self._truly_error:
            return self._truly_error
        if self.settings.truly_enabled and self.server.running:
            return ("On. Truly can ask TP to transcribe recordings without opening this "
                    "window. She uses Fast quality unless she asks for another.")
        if self.settings.truly_enabled:
            return "On, but TP couldn't start listening for Truly."
        return "Off. Turn it on to let Truly transcribe recordings with TP."

    def _start_server(self) -> None:
        if not self.settings.truly_secret:
            self.settings.ensure_secret()
            settings_store.save(self.settings)
        try:
            self.server.start()
            self._truly_error = ""
        except OSError as exc:
            log.warning("Truly server couldn't start: %s", exc)
            self._truly_error = (f"Couldn't listen on port {TRULY_PORT} for Truly "
                                 f"(another program may be using it).")

    def _refresh_connection_file(self) -> None:
        try:
            connection.write_connection(self.settings.ensure_secret())
        except FileNotFoundError:
            self._truly_error = (f"Truly's folder wasn't found at {TRULY_DIR}, so TP "
                                 "couldn't tell her about itself.")
        except OSError as exc:
            self._truly_error = f"Couldn't write Truly's connection file: {exc}"

    def set_truly(self, on: bool) -> None:
        self._truly_error = ""
        self.settings.truly_enabled = on
        self.settings.truly_choice_made = True
        if on:
            self.settings.ensure_secret()
            self._start_server()
            self._refresh_connection_file()
            if self._truly_error and "folder wasn't found" in self._truly_error:
                QMessageBox.warning(self.window, APP_DISPLAY_NAME, self._truly_error)
        else:
            connection.remove_connection()
            if not self.background:
                self.server.stop()
        settings_store.save(self.settings)
        self.window.set_truly_checked(on)

    def _on_truly_quit(self) -> None:
        if self._user_opened and self.window.isVisible():
            log.info("Truly asked to close, but Ian is using the window; staying open")
            return
        if self.engine.busy():
            log.info("Truly asked to close; finishing the current work first")
            self._quit_when_idle = True
            return
        self.quit_now()

    def _maybe_quit(self) -> None:
        if self._quit_when_idle and not self.engine.busy():
            self.quit_now()

    def quit_now(self) -> None:
        self.window.allow_close()
        self.engine.stop_all()
        self.shutdown()
        self.app.quit()

    def shutdown(self) -> None:
        try:
            self.server.stop()
        except Exception:  # noqa: BLE001
            pass
        self.engine.close()
        if self.tray:
            self.tray.hide()

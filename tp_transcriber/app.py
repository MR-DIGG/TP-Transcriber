"""QApplication bootstrap and theme loader.

Boot order matters here:

1. ``ensure_dirs()`` so the app-data folder exists.
2. ``_setup_logging()`` — under ``pythonw.exe`` (how run.bat launches us)
   there is no console, so stdout/stderr are ``None``.  Anything that
   writes to them (tqdm download bars, Qt warnings, tracebacks) would
   otherwise raise or vanish.  We point them at a rotating log file.
3. ``_bootstrap_ffmpeg()`` — whisper shells out to ``ffmpeg`` to decode
   audio.  If it isn't on PATH we fall back to the private copy that
   ``static-ffmpeg`` manages, which setup.bat pre-downloads.
4. Qt.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from tp_transcriber.config import APP_DATA_DIR, APP_DISPLAY_NAME, ensure_dirs

log = logging.getLogger(__name__)

THEME_QSS_PATH = Path(__file__).parent / "ui" / "theme" / "style.qss"
ICON_PATH = Path(__file__).parent.parent / "assets" / "icons" / "tp_transcriber.ico"

# True when running from the bundled TP Transcriber.exe (PyInstaller).
FROZEN: bool = bool(getattr(sys, "frozen", False))
# --smoke-test: start the app, check the bundled pieces, then quit.  Used by
# the GitHub build to prove the exe actually starts.
SMOKE_TEST: bool = "--smoke-test" in sys.argv
LOG_DIR: Path = APP_DATA_DIR / "logs"
LOG_PATH: Path = LOG_DIR / "tp_transcriber.log"


# ---------------------------------------------------------------------------
# Boot helpers
# ---------------------------------------------------------------------------

def _setup_logging() -> None:
    """Log to a rotating file, plus the console when one exists."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
    )

    # pythonw.exe: no console → stdout/stderr are None.  Give third-party
    # code (tqdm, torch, Qt) somewhere harmless to write.
    if sys.stdout is None or sys.stderr is None:
        sink = open(LOG_PATH, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink

    log.info("=== %s starting (python %s) ===", APP_DISPLAY_NAME, sys.version.split()[0])
    log.info("log file: %s", LOG_PATH)


def _bootstrap_ffmpeg() -> bool:
    """Make sure an ``ffmpeg`` binary is reachable on PATH for whisper.

    Returns True if ffmpeg is available after bootstrapping.
    """
    if FROZEN:
        # The exe ships its own ffmpeg next to the bundled code.
        bundled = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "ffmpeg"
        if (bundled / "ffmpeg.exe").exists() or (bundled / "ffmpeg").exists():
            os.environ["PATH"] = str(bundled) + os.pathsep + os.environ.get("PATH", "")
    if shutil.which("ffmpeg"):
        log.info("ffmpeg: using %s", shutil.which("ffmpeg"))
        return True
    if FROZEN:
        log.error("ffmpeg not found in the bundled exe")
        return False
    try:
        import static_ffmpeg  # type: ignore

        # weak=True → no-op if the system already has ffmpeg+ffprobe;
        # otherwise prepends static-ffmpeg's private binaries to PATH
        # (downloading them the first time, which setup.bat already did).
        static_ffmpeg.add_paths(weak=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("static-ffmpeg bootstrap failed: %s", exc)
    found = shutil.which("ffmpeg")
    if found:
        log.info("ffmpeg: using private copy at %s", found)
        return True
    log.error("ffmpeg not found — transcription will fail until it is installed")
    return False


def _load_stylesheet() -> str:
    if THEME_QSS_PATH.exists():
        return THEME_QSS_PATH.read_text(encoding="utf-8")
    return ""


def _register_fonts() -> None:
    """Register bundled fonts if they exist. Falls back to system fonts otherwise."""
    from PySide6.QtGui import QFontDatabase

    fonts_dir = Path(__file__).parent.parent / "assets" / "fonts"
    if not fonts_dir.exists():
        return
    for font_path in fonts_dir.glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(font_path))
    for font_path in fonts_dir.glob("*.otf"):
        QFontDatabase.addApplicationFont(str(font_path))


def _apply_settings_at_launch() -> None:
    """Read persisted settings and seed services that read them at boot.

    Runtime re-styling of the accent colour is fragile in PySide6, so accent
    changes only take effect on the next launch (this matches the message the
    settings dialog shows the user).  Model size and language are forwarded to
    the WhisperService default by way of the worker — TranscriptionWorker
    reads ``current_settings()`` at start time, so nothing else is needed
    here.  We just *touch* ``current_settings()`` so the singleton is
    initialised before any other code path lazily reads it.
    """
    from tp_transcriber.settings import current_settings

    try:
        s = current_settings()
        log.info(
            "settings: model=%s language=%s accent=%s diarisation=%s",
            s.model_size, s.language, s.accent_color, s.enable_diarisation,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Failed to load settings; falling back to defaults: %s", exc)


def _smoke_check_bundle() -> None:
    """Import the heavy pieces and touch their data files (smoke test only).

    Raises if anything the exe needs at transcription time is missing.
    """
    import numpy
    import torch
    import whisper
    import whisper.audio
    import whisper.tokenizer

    whisper.audio.mel_filters("cpu", 80)  # needs whisper/assets/mel_filters.npz
    whisper.tokenizer.get_tokenizer(multilingual=True)  # needs tokenizer assets
    log.info(
        "smoke test: numpy %s, torch %s, whisper OK",
        numpy.__version__, torch.__version__,
    )


def _show_fatal(title: str, message: str) -> None:
    """Show an error the user can actually see, even with no console."""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, title, message)
        del app
        return
    except Exception:  # noqa: BLE001 — Qt itself may be the thing that's broken
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)  # MB_ICONERROR
            return
        except Exception:  # noqa: BLE001
            pass
    print(f"{title}\n\n{message}", file=sys.stderr or sys.stdout)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _run() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from tp_transcriber.ui.main_window import MainWindow

    _apply_settings_at_launch()
    have_ffmpeg = _bootstrap_ffmpeg()

    if SMOKE_TEST:
        if not have_ffmpeg:
            raise RuntimeError("smoke test: ffmpeg is missing")
        _smoke_check_bundle()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    if ICON_PATH.exists():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setAttribute(Qt.AA_DontUseNativeDialogs, False)

    _register_fonts()
    app.setStyleSheet(_load_stylesheet())

    window = MainWindow()
    window.show()

    if SMOKE_TEST:
        from PySide6.QtCore import QTimer

        def _finish() -> None:
            log.info("smoke test: window shown, quitting")
            app.quit()

        QTimer.singleShot(5000, _finish)
    elif not have_ffmpeg:
        QMessageBox.warning(
            window,
            "ffmpeg not found",
            "Whisper needs ffmpeg to decode audio, and none was found.\n\n"
            "Run setup.bat once (it fetches a private copy), or install "
            "ffmpeg and add it to PATH, then restart the app.",
        )

    return app.exec()


def main() -> int:
    if SMOKE_TEST:
        sys.argv = [a for a in sys.argv if a != "--smoke-test"]
    ensure_dirs()
    _setup_logging()
    try:
        return _run()
    except Exception:  # noqa: BLE001
        tb = traceback.format_exc()
        log.critical("unhandled exception at startup:\n%s", tb)
        _show_fatal(
            f"{APP_DISPLAY_NAME} failed to start",
            f"{tb.strip().splitlines()[-1]}\n\n"
            f"Full details were written to:\n{LOG_PATH}\n\n"
            + (
                "Try downloading the latest TP Transcriber.exe again."
                if FROZEN
                else "If this started after an update, double-click setup.bat "
                "to repair the install."
            ),
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Entry point.

Double-click ``run.bat`` (Windows) or run ``python main.py`` from the
project root with the virtual environment active.
"""

import multiprocessing
import sys


def _die(message: str) -> None:
    """Report a broken install visibly even when launched without a console."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None, message, "TP Transcriber - broken install", 0x10
            )
        except Exception:  # noqa: BLE001
            pass
    print(message, file=sys.stderr or sys.stdout)
    sys.exit(1)


try:
    from tp_transcriber.app import main
except ImportError as exc:
    _die(
        f"A required package is missing: {exc}\n\n"
        "Double-click setup.bat to (re)install dependencies, "
        "then start the app again with run.bat."
    )

if __name__ == "__main__":
    multiprocessing.freeze_support()  # needed inside the bundled exe
    sys.exit(main())

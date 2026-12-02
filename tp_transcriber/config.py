"""Application-wide constants and paths."""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_data_dir

APP_NAME = "TPTranscriber"
APP_DISPLAY_NAME = "TRON-scriber"

# Persistent storage location (resolved per-OS by platformdirs).
APP_DATA_DIR: Path = Path(user_data_dir(APP_NAME))
DB_DIR: Path = APP_DATA_DIR / "db"
TRANSCRIPTS_DIR: Path = APP_DATA_DIR / "transcripts"
WAVEFORMS_DIR: Path = APP_DATA_DIR / "waveforms"
DB_PATH: Path = DB_DIR / "entries.sqlite"

# Whisper defaults.
DEFAULT_MODEL_SIZE = "base"
AVAILABLE_MODELS = ("tiny", "base", "small", "medium", "large")
DEFAULT_LANGUAGE = None  # None = auto-detect

# UI defaults.
WINDOW_MIN_SIZE = (1100, 720)
SIDEBAR_WIDTH = 280


def ensure_dirs() -> None:
    """Make sure all on-disk app folders exist."""
    for d in (APP_DATA_DIR, DB_DIR, TRANSCRIPTS_DIR, WAVEFORMS_DIR):
        d.mkdir(parents=True, exist_ok=True)

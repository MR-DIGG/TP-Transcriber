"""Application-wide constants and paths."""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_data_dir, user_documents_dir

APP_NAME = "TPTranscriber"
APP_DISPLAY_NAME = "TP Transcriber"

# Settings, logs and the old library live here (unchanged from version 1, so
# the old library data is found and never moved).
APP_DATA_DIR: Path = Path(user_data_dir(APP_NAME))
SETTINGS_PATH: Path = APP_DATA_DIR / "tp_settings.json"

# Version 1 library (read only, for the one-time copy of old transcripts).
OLD_DB_PATH: Path = APP_DATA_DIR / "db" / "entries.sqlite"
OLD_TRANSCRIPTS_DIR: Path = APP_DATA_DIR / "transcripts"
EXPORT_MARKER_PATH: Path = APP_DATA_DIR / "old_library_copied.txt"

DOCUMENTS_DIR: Path = Path(user_documents_dir())
OLD_TRANSCRIPTS_EXPORT_DIR: Path = DOCUMENTS_DIR / "TP Transcripts"

# Truly (Ian's assistant) lives next to this project's other apps.
def _find_truly_dir() -> Path:
    """Truly's folder.  Windows may move Documents (e.g. into OneDrive), so
    also look in the plain home Documents folder."""
    tail = Path("Claude") / "Projects" / "Truly"
    for base in (DOCUMENTS_DIR, Path.home() / "Documents"):
        if (base / tail).is_dir():
            return base / tail
    return DOCUMENTS_DIR / tail


TRULY_DIR: Path = _find_truly_dir()
TRULY_CONNECTION_ID = "tp_transcriber"
TRULY_PORT = 7433
TRULY_NOTICE_URL = (
    f"http://127.0.0.1:7342/v1/connections/{TRULY_CONNECTION_ID}/notice"
)

# Recordings TP accepts (audio, plus the sound from videos).
AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".mp4", ".mov")

# Quality → Whisper model size.
QUALITY_MODELS = {"fast": "base", "balanced": "small", "accurate": "medium"}
QUALITY_LABELS = {"fast": "Fast", "balanced": "Balanced", "accurate": "Accurate"}

# Save-as formats → file extension.
FORMATS = {"txt": ".txt", "srt": ".srt", "vtt": ".vtt", "md": ".md"}
FORMAT_LABELS = {"txt": "TXT", "srt": "SRT", "vtt": "VTT", "md": "MD"}

# Whisper language codes offered in the Language list (None = automatic).
LANGUAGES = [
    (None, "Auto"),
    ("en", "English"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("it", "Italian"),
    ("pt", "Portuguese"),
    ("nl", "Dutch"),
    ("ja", "Japanese"),
    ("zh", "Chinese"),
    ("ko", "Korean"),
    ("ru", "Russian"),
]

# Kept for the command-line helper (cli.py).
DEFAULT_MODEL_SIZE = "base"
AVAILABLE_MODELS = ("tiny", "base", "small", "medium", "large")


def ensure_dirs() -> None:
    """Make sure the app-data folder exists."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)

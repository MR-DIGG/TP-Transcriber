"""Ian's choices, kept in a small JSON file in the app-data folder."""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Optional

from tp_transcriber.config import FORMATS, QUALITY_MODELS, SETTINGS_PATH

log = logging.getLogger(__name__)


@dataclass
class Settings:
    quality: str = "balanced"          # what the window uses
    truly_quality: str = "fast"        # what Truly uses when she doesn't say
    language: Optional[str] = None     # None = automatic
    save_format: str = "txt"
    save_folder: Optional[str] = None  # None = next to the recording
    # On unless Ian turns it off: TP puts its connection file in Truly's folder
    # by itself, and Ian approves it in Truly's dashboard (Truly guide, section 2).
    truly_enabled: bool = True
    truly_choice_made: bool = False    # True once Ian has used the checkbox
    truly_secret: str = ""
    settings_panel_open: bool = True

    def ensure_secret(self) -> str:
        if len(self.truly_secret) < 24:
            self.truly_secret = secrets.token_hex(16)  # 32 characters
        return self.truly_secret


def _clean(s: Settings) -> Settings:
    if s.quality not in QUALITY_MODELS:
        s.quality = "balanced"
    if s.truly_quality not in QUALITY_MODELS:
        s.truly_quality = "fast"
    if s.save_format not in FORMATS:
        s.save_format = "txt"
    if not s.truly_choice_made:
        # Older versions saved "off" without Ian ever choosing it.
        s.truly_enabled = True
    return s


def load(path: Path = SETTINGS_PATH) -> Settings:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(Settings)}
        return _clean(Settings(**{k: v for k, v in raw.items() if k in known}))
    except FileNotFoundError:
        return Settings()
    except Exception as exc:  # noqa: BLE001
        log.warning("settings unreadable (%s); using defaults", exc)
        return Settings()


def save(s: Settings, path: Path = SETTINGS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(s), indent=2), encoding="utf-8")
    tmp.replace(path)

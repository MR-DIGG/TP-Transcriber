"""Persistent settings layer for TP Transcriber.

Public API
----------
Settings             — user-preference dataclass
DEFAULT_KEYBINDS     — dict[str, str] of defaults for all 8 bound actions
ACTION_LABELS        — dict[str, str] mapping action key → human display label
load()               — read settings.json from APP_DATA_DIR, fall back on error
save(s)              — write settings.json atomically
current_settings()   — lazy-loaded, cached module-level singleton
update_settings(s)   — persist + refresh the cache

Wave 3 integration::

    from tp_transcriber.settings import current_settings, update_settings
    s = current_settings()       # read model_size, language, keybinds …
    update_settings(new_s)       # persist and update cache in one call
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from tp_transcriber.config import APP_DATA_DIR

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default keybinds — 8 actions
# ---------------------------------------------------------------------------

DEFAULT_KEYBINDS: dict[str, str] = {
    "transcribe_selected": "Ctrl+T",
    "play_pause":          "Space",
    "seek_back_5s":        "Left",
    "seek_forward_5s":     "Right",
    "rename_entry":        "F2",
    "delete_entry":        "Delete",
    "focus_search":        "Ctrl+F",
    "open_settings":       "Ctrl+Comma",
}

# Human-readable labels shown in the keyboard-shortcuts tab.
ACTION_LABELS: dict[str, str] = {
    "transcribe_selected": "Transcribe selected",
    "play_pause":          "Play / Pause",
    "seek_back_5s":        "Seek back 5 s",
    "seek_forward_5s":     "Seek forward 5 s",
    "rename_entry":        "Rename entry",
    "delete_entry":        "Delete entry",
    "focus_search":        "Focus search",
    "open_settings":       "Open settings",
}

# ---------------------------------------------------------------------------
# Settings dataclass
# ---------------------------------------------------------------------------

@dataclass
class Settings:
    """All persisted user preferences.

    Fields map 1-to-1 to keys in ``settings.json``.  Unknown keys round-trip
    silently (they are stripped on next save).  Missing keys fall back to the
    field defaults here.
    """

    model_size: str = "base"
    """Whisper model size.  One of: tiny | base | small | medium | large."""

    language: Optional[str] = None
    """ISO 639-1 language code for Whisper, or ``None`` for auto-detect."""

    accent_color: str = "cyan"
    """UI accent variant.  One of: cyan | magenta | amber | lime."""

    default_name_format: str = "{stem}"
    """Auto-naming template.  Available placeholders: {stem}, {date}, {time}."""

    keybinds: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_KEYBINDS)
    )
    """action_name → QKeySequence string (e.g. ``"Ctrl+T"``)."""

    enable_diarisation: bool = False
    """Whether to run pyannote speaker diarisation after each transcription.

    Off by default — pyannote.audio is an optional heavy dependency.  When
    enabled the transcription worker calls :func:`diarisation_service.diarise`
    on each finished result and tags every segment with a ``"speaker"`` key.
    Falls back silently to a no-op if pyannote isn't installed or
    ``HF_TOKEN`` is missing.
    """


# ---------------------------------------------------------------------------
# Serialisation internals
# ---------------------------------------------------------------------------

_SETTINGS_PATH: Path = APP_DATA_DIR / "settings.json"

_VALID_MODELS: frozenset[str] = frozenset({"tiny", "base", "small", "medium", "large"})
_VALID_ACCENTS: frozenset[str] = frozenset({"cyan", "magenta", "amber", "lime"})


def _coerce_keybinds(raw: object) -> dict[str, str]:
    """Return a complete keybinds dict, filling gaps from :data:`DEFAULT_KEYBINDS`."""
    merged: dict[str, str] = dict(DEFAULT_KEYBINDS)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, str):
                merged[k] = v
    return merged


# ---------------------------------------------------------------------------
# Public I/O
# ---------------------------------------------------------------------------

def load() -> Settings:
    """Read ``settings.json`` and return a :class:`Settings` instance.

    On *any* error (missing file, corrupt JSON, wrong root type) a fresh
    ``Settings()`` with all defaults is returned and a ``WARNING`` is logged.
    Unrecognised values for validated fields (``model_size``, ``accent_color``)
    are silently replaced with the field default.
    """
    if not _SETTINGS_PATH.exists():
        return Settings()

    try:
        data: object = json.loads(_SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("settings.json unreadable (%s) — using defaults", exc)
        return Settings()

    if not isinstance(data, dict):
        log.warning("settings.json has unexpected root type — using defaults")
        return Settings()

    s = Settings()

    if (v := data.get("model_size")) in _VALID_MODELS:
        s.model_size = v  # type: ignore[assignment]

    lang = data.get("language")
    if lang is None or isinstance(lang, str):
        s.language = lang

    if (v := data.get("accent_color")) in _VALID_ACCENTS:
        s.accent_color = v  # type: ignore[assignment]

    if isinstance(fmt := data.get("default_name_format"), str) and fmt:
        s.default_name_format = fmt

    s.keybinds = _coerce_keybinds(data.get("keybinds"))

    if isinstance(diar := data.get("enable_diarisation"), bool):
        s.enable_diarisation = diar

    return s


def save(s: Settings) -> None:
    """Persist *s* to ``<APP_DATA_DIR>/settings.json`` atomically.

    Creates parent directories as needed.  Writes to a ``.tmp`` sibling first
    so a crash mid-write cannot corrupt the live settings file.
    """
    _SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, object] = {
        "model_size":          s.model_size,
        "language":            s.language,
        "accent_color":        s.accent_color,
        "default_name_format": s.default_name_format,
        "keybinds":            s.keybinds,
        "enable_diarisation":  s.enable_diarisation,
    }

    tmp = _SETTINGS_PATH.parent / f"{_SETTINGS_PATH.name}.tmp"
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_SETTINGS_PATH)


# ---------------------------------------------------------------------------
# Module-level singleton cache
# ---------------------------------------------------------------------------

_cache: Optional[Settings] = None


def current_settings() -> Settings:
    """Return the cached :class:`Settings`, loading from disk on first call.

    Subsequent calls return the same object until :func:`update_settings` is
    called.  Thread-safety is *not* guaranteed; the app is single-threaded at
    the settings layer.
    """
    global _cache
    if _cache is None:
        _cache = load()
    return _cache


def update_settings(s: Settings) -> None:
    """Persist *s* to disk and replace the module-level cache.

    Wave 3 should call this after the :class:`~tp_transcriber.ui.widgets\
.settings_dialog.SettingsDialog` returns ``Accepted``, and then re-apply
    any runtime-visible settings (model size, language) to running services.
    """
    global _cache
    save(s)
    _cache = s

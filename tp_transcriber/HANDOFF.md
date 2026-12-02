# W1-A Handoff — Settings System

**Agent:** W1-A (Settings system)
**Wave:** 1

---

## Files Touched

| File | Status | Notes |
|---|---|---|
| `tp_transcriber/settings.py` | NEW | Settings dataclass + I/O layer |
| `tp_transcriber/ui/widgets/settings_dialog.py` | NEW | Tabbed QDialog |

No other files were modified.

---

## Public Symbols

### `tp_transcriber/settings.py`

| Symbol | Type | Description |
|---|---|---|
| `Settings` | `dataclass` | All persisted preferences (model_size, language, accent_color, default_name_format, keybinds) |
| `DEFAULT_KEYBINDS` | `dict[str, str]` | Default action → QKeySequence string for all 8 actions |
| `ACTION_LABELS` | `dict[str, str]` | Human-readable label per action key |
| `load() -> Settings` | function | Read from disk; returns defaults on any error |
| `save(Settings) -> None` | function | Atomic write to `<APP_DATA_DIR>/settings.json` |
| `current_settings() -> Settings` | function | Lazy-loaded cached singleton |
| `update_settings(Settings) -> None` | function | Persist + refresh singleton cache |

### `tp_transcriber/ui/widgets/settings_dialog.py`

| Symbol | Type | Description |
|---|---|---|
| `SettingsDialog` | `QDialog` subclass | Three-tab settings dialog. Call `.exec()`. Commits on Save via `update_settings`. |

---

## Wave 3 Integration Notes

```python
# Open settings from a menu action:
from tp_transcriber.ui.widgets.settings_dialog import SettingsDialog
SettingsDialog(parent=self).exec()

# Read settings at app boot (before creating WhisperService, etc.):
from tp_transcriber.settings import current_settings
s = current_settings()
whisper_service.set_model(s.model_size)
# language = s.language or None

# After a settings change takes effect:
from tp_transcriber.settings import update_settings
update_settings(new_settings)  # SettingsDialog calls this internally on Save
```

### Keybind wiring (Wave 3)

`current_settings().keybinds` is a `dict[str, str]` mapping action names to `QKeySequence` strings.
Install them as `QShortcut` instances after the main window is constructed:

```python
from PySide6.QtGui import QKeySequence, QShortcut
from tp_transcriber.settings import current_settings, ACTION_LABELS

s = current_settings()
for action_key, seq_str in s.keybinds.items():
    shortcut = QShortcut(QKeySequence(seq_str), main_window)
    shortcut.activated.connect(action_dispatch[action_key])
```

### Accent colour (Wave 3)

`current_settings().accent_color` is one of `"cyan" | "magenta" | "amber" | "lime"`.
The dialog intentionally does **not** restyle the live app — it just persists.
Wave 3 should read `accent_color` at boot and set the active accent token before
loading the stylesheet.

---

## Contracts Assumed About Other Agents

| Assumption | Source | Impact if wrong |
|---|---|---|
| `tp_transcriber.config.APP_DATA_DIR` is a `pathlib.Path` | `config.py` (read) | `save()` and `load()` will break |
| `tp_transcriber.config.ensure_dirs()` is callable | `config.py` (read) | The `__main__` harness calls it; if missing, `APP_DATA_DIR` must exist already |
| `tp_transcriber.ui.theme.palette` exports the tokens used here | `palette.py` (read) | Dialog will render with wrong colours |
| `style.qss` covers `QPushButton`, `QLineEdit`, `QScrollBar` base styles | `style.qss` (read) | Dialog inherits those; if missing, fallback Qt defaults apply |

---

## New Constants Introduced

- `_LIME_HEX = "#80FF00"` in `settings_dialog.py` — **lime accent hex is not yet in `palette.py`**.
  A future pass should add `ACCENT_LIME = "#80FF00"` to `palette.py` and import it here.

---

## No New Top-Level Dependencies

All imports are PySide6 (existing), stdlib (`json`, `copy`, `pathlib`, `logging`, `typing`),
and project-internal.  No new entries needed in `pyproject.toml`.

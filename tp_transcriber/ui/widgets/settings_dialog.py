"""Settings dialog for TP Transcriber.

Three-tab QDialog: General · Keyboard shortcuts · About.

Public surface (all Wave 3 needs)
----------------------------------
``SettingsDialog(parent=None).exec()``
    Open modally.  Internally calls :func:`~tp_transcriber.settings.update_settings`
    on Save; discards changes on Cancel.

Standalone test harness
------------------------
Run directly::

    python -m tp_transcriber.ui.widgets.settings_dialog

or (from the project root)::

    python tp_transcriber/ui/widgets/settings_dialog.py

All tabs should render; Save should round-trip to ``<APP_DATA_DIR>/settings.json``.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Path bootstrap — must run before any tp_transcriber import so that the file
# is executable both via ``python -m tp_transcriber.ui.widgets.settings_dialog``
# and via ``python tp_transcriber/ui/widgets/settings_dialog.py`` from the root.
# ---------------------------------------------------------------------------
if __name__ == "__main__" and __package__ is None:
    _proj_root = Path(__file__).resolve().parents[3]
    if str(_proj_root) not in sys.path:
        sys.path.insert(0, str(_proj_root))

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tp_transcriber.ui.theme import palette
from tp_transcriber.settings import (
    ACTION_LABELS,
    DEFAULT_KEYBINDS,
    Settings,
    current_settings,
    update_settings,
)

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_APP_VERSION = "0.1.0"  # kept in sync with pyproject.toml

# Lime has no palette token yet — flagged in HANDOFF.md for future addition.
_LIME_HEX = "#80FF00"

_MONO = '"JetBrains Mono", "Cascadia Mono", "Consolas", monospace'
_SANS = '"Inter", "Segoe UI", "SF Pro Text", sans-serif'

_LANGUAGE_OPTIONS: list[tuple[str, Optional[str]]] = [
    ("Auto-detect",      None),
    ("English",          "en"),
    ("Mandarin Chinese", "zh"),
    ("French",           "fr"),
    ("German",           "de"),
    ("Spanish",          "es"),
    ("Japanese",         "ja"),
    ("Korean",           "ko"),
    ("Portuguese",       "pt"),
    ("Russian",          "ru"),
    ("Italian",          "it"),
    ("Arabic",           "ar"),
    ("Dutch",            "nl"),
    ("Polish",           "pl"),
    ("Turkish",          "tr"),
    ("Swedish",          "sv"),
    ("Hindi",            "hi"),
    ("Indonesian",       "id"),
]

# (value, display_label, helper_text)
_MODEL_OPTIONS: list[tuple[str, str, str]] = [
    ("tiny",   "TINY",   "smallest and fastest; lower accuracy than base"),
    ("base",   "BASE",   "(default) good balance for English on CPU"),
    ("small",  "SMALL",  "better accuracy than base; about 3× slower"),
    ("medium", "MEDIUM", "much better accuracy; needs a GPU for reasonable speed"),
    ("large",  "LARGE",  "best accuracy; multilingual; very slow on CPU"),
]

# (display_label, settings_key, hex_color)
_ACCENT_OPTIONS: list[tuple[str, str, str]] = [
    ("CYAN",    "cyan",    palette.ACCENT),
    ("MAGENTA", "magenta", palette.ERROR),
    ("AMBER",   "amber",   palette.WARN),
    ("LIME",    "lime",    _LIME_HEX),
]

# ---------------------------------------------------------------------------
# Extra QSS applied only inside this dialog
# ---------------------------------------------------------------------------
# The global app stylesheet (style.qss) already covers QPushButton, QLineEdit,
# QScrollBar, etc.  This block adds/overrides only what is dialog-specific.
# All borders remain 1px; border-radius is 0 everywhere.

_DIALOG_QSS = f"""
QDialog {{
    background-color: {palette.BG_DEEP};
}}

/* ---- Tab bar ---- */
QTabWidget::pane {{
    background-color: {palette.BG_SURFACE};
    border: none;
    border-top: 1px solid {palette.BORDER};
}}

QTabBar {{
    background-color: {palette.BG_DEEP};
    alignment: left;
}}

QTabBar::tab {{
    background-color: {palette.BG_DEEP};
    color: {palette.TEXT_MUTE};
    border: none;
    border-bottom: 1px solid transparent;
    padding: 10px 28px;
    font-family: {_SANS};
    font-size: 10px;
    font-weight: 300;
    letter-spacing: 2.5px;
    min-width: 80px;
}}

QTabBar::tab:selected {{
    color: {palette.ACCENT};
    border-bottom: 1px solid {palette.ACCENT};
}}

QTabBar::tab:hover:!selected {{
    color: {palette.TEXT};
    background-color: {palette.BG_SURFACE};
}}

/* ---- Scroll areas inside tabs ---- */
QScrollArea {{
    background-color: {palette.BG_SURFACE};
    border: none;
}}

QWidget#TabContent {{
    background-color: {palette.BG_SURFACE};
}}

/* ---- Radio buttons ---- */
QRadioButton {{
    color: {palette.TEXT};
    font-family: {_SANS};
    font-size: 13px;
    spacing: 10px;
    background-color: transparent;
    border: none;
}}

QRadioButton::indicator {{
    width: 12px;
    height: 12px;
    border: 1px solid {palette.BORDER};
    border-radius: 0px;
    background-color: {palette.BG_DEEP};
}}

QRadioButton::indicator:checked {{
    background-color: {palette.ACCENT};
    border: 1px solid {palette.ACCENT};
}}

QRadioButton::indicator:hover {{
    border: 1px solid {palette.BORDER_HOT};
}}

/* ---- Combo box ---- */
QComboBox {{
    background-color: {palette.BG_SURFACE};
    color: {palette.TEXT};
    border: 1px solid {palette.BORDER};
    border-radius: 0px;
    padding: 5px 10px;
    font-family: {_SANS};
    font-size: 13px;
    min-height: 32px;
    max-width: 280px;
}}

QComboBox:hover {{
    border: 1px solid {palette.BORDER_HOT};
}}

QComboBox:focus {{
    border: 1px solid {palette.ACCENT};
}}

QComboBox::drop-down {{
    border: none;
    width: 28px;
    subcontrol-origin: padding;
    subcontrol-position: right center;
}}

QComboBox::down-arrow {{
    image: none;
}}

QComboBox QAbstractItemView {{
    background-color: {palette.BG_SURFACE};
    color: {palette.TEXT};
    border: 1px solid {palette.BORDER};
    border-radius: 0px;
    selection-background-color: {palette.BG_ELEVATED};
    selection-color: {palette.ACCENT};
    outline: none;
    padding: 2px;
}}

/* ---- Key sequence editor ---- */
QKeySequenceEdit {{
    background-color: {palette.BG_SURFACE};
    color: {palette.ACCENT};
    border: 1px solid {palette.BORDER};
    border-radius: 0px;
    padding: 4px 8px;
    font-family: {_MONO};
    font-size: 12px;
    min-height: 28px;
    min-width: 160px;
    max-width: 200px;
}}

QKeySequenceEdit:focus {{
    border: 1px solid {palette.ACCENT};
}}

/* ---- Dialog footer ---- */
QWidget#DialogFooter {{
    background-color: {palette.BG_DEEP};
    border-top: 1px solid {palette.BORDER};
}}
"""


# ---------------------------------------------------------------------------
# Private helper factories
# ---------------------------------------------------------------------------

def _section_label(text: str) -> QLabel:
    """Uppercase, spaced, dim section-header label."""
    lbl = QLabel(text.upper())
    lbl.setStyleSheet(
        f"color: {palette.TEXT_DIM}; font-family: {_SANS}; "
        f"font-size: 10px; font-weight: 300; letter-spacing: 2.5px; "
        f"background: transparent; border: none; padding: 0;"
    )
    return lbl


def _divider() -> QFrame:
    """1px horizontal hairline in ``BORDER`` colour."""
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    line.setStyleSheet(f"background-color: {palette.BORDER}; border: none;")
    return line


def _hint_label(text: str, mono: bool = False) -> QLabel:
    """Small subdued annotation label."""
    lbl = QLabel(text)
    font_family = _MONO if mono else _SANS
    lbl.setStyleSheet(
        f"color: {palette.TEXT_MUTE}; font-family: {font_family}; "
        f"font-size: 11px; background: transparent; border: none; padding: 0;"
    )
    return lbl


# ---------------------------------------------------------------------------
# Main dialog
# ---------------------------------------------------------------------------

class SettingsDialog(QDialog):
    """Tabbed settings dialog.

    Instantiate and call ``.exec()``; the dialog commits on Save via
    :func:`~tp_transcriber.settings.update_settings` and discards on Cancel.

    Wave 3 integration::

        from tp_transcriber.ui.widgets.settings_dialog import SettingsDialog
        SettingsDialog(parent=self).exec()
    """

    def __init__(self, parent: QWidget | None = None, *, store=None) -> None:
        super().__init__(parent)

        self.setWindowTitle("SETTINGS")
        self.setModal(True)
        self.setMinimumSize(700, 580)

        # Deep copy so Cancel truly discards.
        self._working: Settings = copy.deepcopy(current_settings())

        # Optional EntryStore reference — used only by the speed-test tab.
        self._store = store

        # Widget references populated during tab construction
        self._model_group: QButtonGroup
        self._model_radios: dict[str, QRadioButton] = {}
        self._model_helper_labels: dict[str, QLabel] = {}
        self._lang_combo: QComboBox
        self._accent_btns: dict[str, QPushButton] = {}
        self._format_edit: QLineEdit
        self._keybind_edits: dict[str, QKeySequenceEdit] = {}
        self._diar_checkbox: QCheckBox

        # Speed-test state
        self._speed_worker = None   # TranscriptionWorker | None
        self._speed_timer: Optional[QTimer] = None
        self._speed_start_mono: float = 0.0

        # Apply dialog-level stylesheet additions
        self.setStyleSheet(_DIALOG_QSS)

        # Root layout: tabs fill the dialog, footer is fixed-height
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._tabs = QTabWidget(self)
        root.addWidget(self._tabs, 1)

        self._tabs.addTab(self._build_general_tab(), "GENERAL")
        self._tabs.addTab(self._build_keyboard_tab(), "KEYBOARD")
        self._tabs.addTab(self._build_speed_test_tab(), "SPEED TEST")
        self._tabs.addTab(self._build_about_tab(), "ABOUT")

        root.addWidget(self._build_footer())

        # Populate all widgets from the working copy
        self._load_into_ui()

    # ------------------------------------------------------------------
    # Tab builders
    # ------------------------------------------------------------------

    def _build_general_tab(self) -> QWidget:
        """General settings: model · language · accent colour · name format."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("TabContent")
        scroll.setWidget(content)

        vbox = QVBoxLayout(content)
        vbox.setContentsMargins(28, 28, 28, 28)
        vbox.setSpacing(0)

        # ---- Model size -----------------------------------------------
        vbox.addWidget(_section_label("MODEL SIZE"))
        vbox.addSpacing(12)

        self._model_group = QButtonGroup(self)

        for value, display, helper in _MODEL_OPTIONS:
            radio = QRadioButton(display)
            self._model_group.addButton(radio)
            self._model_radios[value] = radio

            # Wrap radio + helper in a small vertical group widget
            option_w = QWidget()
            option_w.setStyleSheet("background: transparent; border: none;")
            option_vbox = QVBoxLayout(option_w)
            option_vbox.setContentsMargins(0, 0, 0, 0)
            option_vbox.setSpacing(2)
            option_vbox.addWidget(radio)

            helper_lbl = QLabel(helper)
            helper_lbl.setStyleSheet(
                f"color: {palette.TEXT_MUTE}; font-family: {_SANS}; "
                f"font-size: 11px; background: transparent; border: none; "
                f"margin-left: 22px; padding: 0;"
            )
            self._model_helper_labels[value] = helper_lbl
            option_vbox.addWidget(helper_lbl)

            vbox.addWidget(option_w)
            vbox.addSpacing(6)

            # Refresh colours + speed-test info immediately when toggled.
            radio.toggled.connect(
                lambda _checked, v=value: self._on_model_radio_toggled(v, _checked)
            )

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ---- Language -------------------------------------------------
        vbox.addWidget(_section_label("LANGUAGE"))
        vbox.addSpacing(12)

        self._lang_combo = QComboBox()
        for label, code in _LANGUAGE_OPTIONS:
            self._lang_combo.addItem(label, code)
        vbox.addWidget(self._lang_combo)

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ---- Accent colour --------------------------------------------
        vbox.addWidget(_section_label("ACCENT COLOUR"))
        vbox.addSpacing(12)

        accent_row_w = QWidget()
        accent_row_w.setStyleSheet("background: transparent; border: none;")
        accent_hl = QHBoxLayout(accent_row_w)
        accent_hl.setContentsMargins(0, 0, 0, 0)
        accent_hl.setSpacing(8)

        for display, key, hex_color in _ACCENT_OPTIONS:
            btn = QPushButton(display)
            btn.setFixedSize(96, 36)
            btn.setProperty("accentKey", key)
            btn.setProperty("accentHex", hex_color)
            self._accent_btns[key] = btn
            btn.clicked.connect(lambda _checked, k=key: self._on_accent_clicked(k))
            accent_hl.addWidget(btn)

        accent_hl.addStretch(1)
        vbox.addWidget(accent_row_w)
        vbox.addSpacing(6)

        note = _hint_label("Colour change takes effect on next launch.")
        vbox.addWidget(note)

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ---- Default entry name format --------------------------------
        vbox.addWidget(_section_label("DEFAULT ENTRY NAME FORMAT"))
        vbox.addSpacing(12)

        self._format_edit = QLineEdit()
        self._format_edit.setMaximumWidth(320)
        self._format_edit.setPlaceholderText("{stem}")
        vbox.addWidget(self._format_edit)
        vbox.addSpacing(6)

        fmt_hint = _hint_label("Available placeholders:  {stem}  ·  {date}  ·  {time}", mono=True)
        vbox.addWidget(fmt_hint)

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ---- Diarisation toggle (experimental) ------------------------
        vbox.addWidget(_section_label("SPEAKER LABELS"))
        vbox.addSpacing(12)

        self._diar_checkbox = QCheckBox("Enable speaker labels (experimental)")
        self._diar_checkbox.setStyleSheet(
            f"QCheckBox {{ color: {palette.TEXT}; font-family: {_SANS}; "
            f"font-size: 13px; spacing: 10px; background: transparent; "
            f"border: none; }}"
            f"QCheckBox::indicator {{ width: 12px; height: 12px; "
            f"border: 1px solid {palette.BORDER}; border-radius: 0px; "
            f"background-color: {palette.BG_DEEP}; }}"
            f"QCheckBox::indicator:hover {{ border: 1px solid {palette.BORDER_HOT}; }}"
            f"QCheckBox::indicator:checked {{ background-color: {palette.ACCENT}; "
            f"border: 1px solid {palette.ACCENT}; }}"
        )
        vbox.addWidget(self._diar_checkbox)
        vbox.addSpacing(6)

        diar_hint = _hint_label(
            "Requires pyannote.audio + HF_TOKEN. "
            "Tags each transcript segment with a speaker id.",
        )
        diar_hint.setWordWrap(True)
        vbox.addWidget(diar_hint)

        vbox.addStretch(1)
        return scroll

    # ------------------------------------------------------------------

    def _build_keyboard_tab(self) -> QWidget:
        """Keyboard shortcut editor — one editable row per action."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("TabContent")
        scroll.setWidget(content)

        vbox = QVBoxLayout(content)
        vbox.setContentsMargins(28, 28, 28, 28)
        vbox.setSpacing(0)

        # Column headers
        hdr_w = QWidget()
        hdr_w.setStyleSheet("background: transparent; border: none;")
        hdr_hl = QHBoxLayout(hdr_w)
        hdr_hl.setContentsMargins(0, 0, 0, 10)
        hdr_hl.setSpacing(0)
        hdr_hl.addWidget(_section_label("ACTION"), 4)
        hdr_hl.addWidget(_section_label("BINDING"), 3)
        hdr_hl.addWidget(QLabel(""), 1)   # reset column — no header text
        vbox.addWidget(hdr_w)

        vbox.addWidget(_divider())
        vbox.addSpacing(4)

        for action_key, action_label in ACTION_LABELS.items():
            vbox.addWidget(self._build_shortcut_row(action_key, action_label))

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(16)

        restore_btn = QPushButton("RESTORE ALL DEFAULTS")
        restore_btn.setMaximumWidth(260)
        restore_btn.clicked.connect(self._restore_all_keybinds)
        vbox.addWidget(restore_btn)

        vbox.addStretch(1)
        return scroll

    def _build_shortcut_row(self, action_key: str, label: str) -> QWidget:
        """Single row: action name | QKeySequenceEdit | Reset link."""
        row = QWidget()
        row.setStyleSheet("background: transparent; border: none;")
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 8, 0, 8)
        hl.setSpacing(12)

        action_lbl = QLabel(label)
        action_lbl.setStyleSheet(
            f"color: {palette.TEXT}; font-family: {_SANS}; "
            f"font-size: 13px; background: transparent; border: none;"
        )
        hl.addWidget(action_lbl, 4)

        seq_edit = QKeySequenceEdit()
        self._keybind_edits[action_key] = seq_edit
        hl.addWidget(seq_edit, 3)

        reset_btn = QPushButton("RESET")
        reset_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {palette.TEXT_MUTE}; "
            f"border: none; font-family: {_SANS}; font-size: 11px; "
            f"letter-spacing: 1px; padding: 2px 6px; min-height: 20px; "
            f"text-transform: uppercase; }}"
            f"QPushButton:hover {{ color: {palette.ACCENT}; }}"
        )
        reset_btn.clicked.connect(
            lambda _checked, k=action_key: self._reset_single_keybind(k)
        )
        hl.addWidget(reset_btn, 1)

        return row

    # ------------------------------------------------------------------

    def _build_about_tab(self) -> QWidget:
        """About tab — app identity and build info."""
        widget = QWidget()
        widget.setObjectName("TabContent")

        vbox = QVBoxLayout(widget)
        vbox.setContentsMargins(48, 48, 48, 48)
        vbox.setSpacing(0)
        vbox.addStretch(1)

        # App name
        name_lbl = QLabel("TP TRANSCRIBER")
        name_lbl.setStyleSheet(
            f"color: {palette.TEXT}; font-family: {_SANS}; "
            f"font-size: 24px; font-weight: 200; letter-spacing: 4px; "
            f"background: transparent; border: none;"
        )
        vbox.addWidget(name_lbl)

        vbox.addSpacing(8)

        # Version in accent mono
        ver_lbl = QLabel(f"v{_APP_VERSION}")
        ver_lbl.setStyleSheet(
            f"color: {palette.ACCENT}; font-family: {_MONO}; "
            f"font-size: 12px; background: transparent; border: none;"
        )
        vbox.addWidget(ver_lbl)

        vbox.addSpacing(24)
        vbox.addWidget(_divider())
        vbox.addSpacing(24)

        # Blurb
        blurb = QLabel(
            "Local-first transcription powered by OpenAI Whisper.\n"
            "Your recordings stay on your machine — no cloud, no upload.\n\n"
            "Built with Python · PySide6 · SQLite"
        )
        blurb.setStyleSheet(
            f"color: {palette.TEXT_DIM}; font-family: {_SANS}; "
            f"font-size: 13px; background: transparent; border: none; "
            f"line-height: 1.6;"
        )
        blurb.setWordWrap(True)
        vbox.addWidget(blurb)

        vbox.addStretch(2)
        return widget

    # ------------------------------------------------------------------

    def _build_speed_test_tab(self) -> QWidget:
        """Speed Tester — pick a library entry and benchmark transcription speed.

        Layout (top → bottom):
            Section label  "FILE"
            Combo box      populated from the EntryStore (or a notice if no store)
            Divider
            Section label  "MODEL"
            Model-info row (read-only — driven by current settings)
            Divider
            START button (→ becomes STOP while running)
            Progress area: elapsed timer + animated bar
            Results card: audio duration · transcription time · speed ratio
        """
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("TabContent")
        scroll.setWidget(content)

        vbox = QVBoxLayout(content)
        vbox.setContentsMargins(28, 28, 28, 28)
        vbox.setSpacing(0)

        # ── File picker ───────────────────────────────────────────────────
        vbox.addWidget(_section_label("TEST FILE"))
        vbox.addSpacing(12)

        self._speed_file_combo = QComboBox()
        self._speed_file_combo.setMinimumWidth(320)
        self._speed_file_combo.setMaximumWidth(480)
        self._speed_refresh_file_combo()
        vbox.addWidget(self._speed_file_combo)
        vbox.addSpacing(6)

        self._speed_no_files_hint = _hint_label(
            "No library entries found.  Open a folder and transcribe a file first."
        )
        self._speed_no_files_hint.setWordWrap(True)
        self._speed_no_files_hint.setVisible(self._speed_file_combo.count() == 0)
        vbox.addWidget(self._speed_no_files_hint)

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ── Model info ────────────────────────────────────────────────────
        vbox.addWidget(_section_label("MODEL (FROM SETTINGS)"))
        vbox.addSpacing(10)

        self._speed_model_info = _hint_label("", mono=True)
        self._speed_refresh_model_info()
        vbox.addWidget(self._speed_model_info)

        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ── Start / Stop button ───────────────────────────────────────────
        _btn_row_w = QWidget()
        _btn_row_w.setStyleSheet("background: transparent; border: none;")
        _btn_row_hl = QHBoxLayout(_btn_row_w)
        _btn_row_hl.setContentsMargins(0, 0, 0, 0)
        _btn_row_hl.setSpacing(10)

        self._speed_start_btn = QPushButton("▶  START TEST")
        self._speed_start_btn.setMinimumWidth(160)
        self._speed_start_btn.setMinimumHeight(36)
        self._speed_start_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {palette.ACCENT}; "
            f"border: 1px solid {palette.ACCENT}; padding: 8px 18px; "
            f"font-family: {_SANS}; font-size: 12px; font-weight: 300; "
            f"letter-spacing: 1.5px; min-height: 32px; }}"
            f"QPushButton:hover {{ background-color: {palette.BG_ELEVATED}; }}"
            f"QPushButton:pressed {{ color: {palette.ACCENT_DIM}; "
            f"border: 1px solid {palette.ACCENT_DIM}; }}"
            f"QPushButton:disabled {{ color: {palette.TEXT_MUTE}; "
            f"border: 1px solid {palette.BORDER}; }}"
        )
        self._speed_start_btn.clicked.connect(self._on_speed_start_stop)
        _btn_row_hl.addWidget(self._speed_start_btn)
        _btn_row_hl.addStretch(1)
        vbox.addWidget(_btn_row_w)

        vbox.addSpacing(16)

        # ── Progress area ─────────────────────────────────────────────────
        self._speed_progress_area = QWidget()
        self._speed_progress_area.setStyleSheet("background: transparent; border: none;")
        _prog_vbox = QVBoxLayout(self._speed_progress_area)
        _prog_vbox.setContentsMargins(0, 0, 0, 0)
        _prog_vbox.setSpacing(8)

        # Elapsed clock
        self._speed_elapsed_lbl = QLabel("● IDLE")
        self._speed_elapsed_lbl.setStyleSheet(
            f"color: {palette.TEXT_DIM}; font-family: {_MONO}; "
            f"font-size: 14px; background: transparent; border: none;"
        )
        _prog_vbox.addWidget(self._speed_elapsed_lbl)

        # Indeterminate progress bar
        self._speed_progress_bar = QProgressBar()
        self._speed_progress_bar.setRange(0, 0)   # indeterminate spin
        self._speed_progress_bar.setFixedHeight(4)
        self._speed_progress_bar.setTextVisible(False)
        self._speed_progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {palette.BG_ELEVATED}; "
            f"border: none; border-radius: 0; }}"
            f"QProgressBar::chunk {{ background-color: {palette.ACCENT}; }}"
        )
        self._speed_progress_bar.setMaximumWidth(480)
        self._speed_progress_bar.hide()
        _prog_vbox.addWidget(self._speed_progress_bar)

        vbox.addWidget(self._speed_progress_area)
        vbox.addSpacing(20)
        vbox.addWidget(_divider())
        vbox.addSpacing(20)

        # ── Results card ──────────────────────────────────────────────────
        vbox.addWidget(_section_label("RESULTS"))
        vbox.addSpacing(12)

        self._speed_results_card = QWidget()
        self._speed_results_card.setStyleSheet(
            f"background-color: {palette.BG_ELEVATED}; border: 1px solid {palette.BORDER};"
        )
        _res_vbox = QVBoxLayout(self._speed_results_card)
        _res_vbox.setContentsMargins(16, 14, 16, 14)
        _res_vbox.setSpacing(10)

        def _result_row(label: str) -> tuple[QLabel, QLabel]:
            row_w = QWidget()
            row_w.setStyleSheet("background: transparent; border: none;")
            hl = QHBoxLayout(row_w)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(8)
            lbl_key = QLabel(label)
            lbl_key.setStyleSheet(
                f"color: {palette.TEXT_MUTE}; font-family: {_SANS}; "
                f"font-size: 11px; letter-spacing: 1.5px; "
                f"background: transparent; border: none; min-width: 160px;"
            )
            lbl_val = QLabel("—")
            lbl_val.setStyleSheet(
                f"color: {palette.TEXT}; font-family: {_MONO}; "
                f"font-size: 13px; background: transparent; border: none;"
            )
            hl.addWidget(lbl_key)
            hl.addWidget(lbl_val)
            hl.addStretch(1)
            _res_vbox.addWidget(row_w)
            return lbl_key, lbl_val

        _, self._speed_res_file    = _result_row("FILE")
        _, self._speed_res_model   = _result_row("MODEL")
        _, self._speed_res_audio   = _result_row("AUDIO DURATION")
        _, self._speed_res_time    = _result_row("TRANSCRIPTION TIME")
        _, self._speed_res_ratio   = _result_row("SPEED RATIO")

        # Make the speed ratio value visually pop
        self._speed_res_ratio.setStyleSheet(
            f"color: {palette.ACCENT}; font-family: {_MONO}; "
            f"font-size: 16px; font-weight: 600; "
            f"background: transparent; border: none;"
        )

        vbox.addWidget(self._speed_results_card)
        vbox.addStretch(1)

        return scroll

    def _speed_refresh_file_combo(self) -> None:
        """Populate the file picker with library entries that have a source wav."""
        self._speed_file_combo.clear()
        if self._store is None:
            return
        try:
            entries = self._store.list_all()
        except Exception:  # noqa: BLE001
            return
        for entry in entries:
            if not entry.source_filename or not entry.source_dir:
                continue
            from pathlib import Path as _Path
            wav = _Path(entry.source_dir) / entry.source_filename
            if wav.is_file():
                label = f"{entry.name}  ·  {entry.source_filename}"
                # Store the full wav path as item data
                self._speed_file_combo.addItem(label, str(wav))

    def _speed_refresh_model_info(self) -> None:
        """Update the model info label from the current working settings."""
        model = self._working.model_size or "base"
        lang = self._working.language or "auto"
        self._speed_model_info.setText(f"model: {model}   lang: {lang}")

    # ------------------------------------------------------------------
    # Speed test — start / stop / worker handling
    # ------------------------------------------------------------------

    def _on_speed_start_stop(self) -> None:
        """Toggle between starting and stopping the speed test."""
        if self._speed_worker is not None and self._speed_worker.isRunning():
            self._speed_stop()
        else:
            self._speed_start()

    def _speed_start(self) -> None:
        """Launch a transcription worker against the selected file."""
        from pathlib import Path as _Path
        from tp_transcriber.workers.transcription_worker import TranscriptionWorker

        idx = self._speed_file_combo.currentIndex()
        if idx < 0:
            return
        wav_path_str = self._speed_file_combo.itemData(idx)
        if not wav_path_str:
            return
        wav_path = _Path(wav_path_str)
        if not wav_path.is_file():
            self._speed_elapsed_lbl.setText("✕  FILE NOT FOUND")
            return

        model_size = self._working.model_size or "base"
        language = self._working.language

        # Reset results display
        self._speed_res_file.setText(wav_path.name)
        self._speed_res_model.setText(model_size)
        self._speed_res_audio.setText("—")
        self._speed_res_time.setText("—")
        self._speed_res_ratio.setText("—")

        # Update button to STOP state
        self._speed_start_btn.setText("◼  STOP TEST")
        self._speed_start_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {palette.ERROR}; "
            f"border: 1px solid {palette.ERROR}; padding: 8px 18px; "
            f"font-family: {_SANS}; font-size: 12px; font-weight: 300; "
            f"letter-spacing: 1.5px; min-height: 32px; }}"
            f"QPushButton:hover {{ background-color: {palette.BG_ELEVATED}; }}"
        )

        # Start indeterminate progress bar
        self._speed_progress_bar.show()
        self._speed_elapsed_lbl.setText("◌  TRANSCRIBING  ·  00:00")

        # Wall-clock ticker via QTimer (safe in a modal QDialog — it has an event loop)
        self._speed_start_mono = time.monotonic()
        self._speed_timer = QTimer(self)
        self._speed_timer.setInterval(500)
        self._speed_timer.timeout.connect(self._speed_tick)
        self._speed_timer.start()

        # Spawn worker
        worker = TranscriptionWorker(
            path=wav_path,
            model_size=model_size,
            language=language,
            parent=self,
        )
        self._speed_worker = worker
        worker.finished_.connect(self._on_speed_finished)
        worker.failed.connect(self._on_speed_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _speed_stop(self) -> None:
        """Abort the running speed test."""
        if self._speed_timer:
            self._speed_timer.stop()
            self._speed_timer = None

        worker = self._speed_worker
        if worker is not None:
            for sig in ("started_", "segment", "progress", "progress_elapsed",
                        "finished_", "failed", "finished"):
                try:
                    getattr(worker, sig).disconnect()
                except (RuntimeError, TypeError):
                    pass
            if worker.isRunning():
                worker.terminate()
                worker.wait(3000)
        self._speed_worker = None

        self._speed_progress_bar.hide()
        self._speed_elapsed_lbl.setText("● STOPPED")
        self._speed_reset_start_btn()

    def _speed_tick(self) -> None:
        """Update the elapsed clock label every 500 ms."""
        elapsed = int(time.monotonic() - self._speed_start_mono)
        mm, ss = divmod(elapsed, 60)
        self._speed_elapsed_lbl.setText(f"◌  TRANSCRIBING  ·  {mm:02d}:{ss:02d}")

    def _on_speed_finished(self, payload: dict) -> None:
        """Worker finished — compute and display results."""
        if self._speed_timer:
            self._speed_timer.stop()
            self._speed_timer = None

        elapsed = time.monotonic() - self._speed_start_mono
        self._speed_worker = None

        audio_dur = float(payload.get("duration_sec", 0.0))
        model_used = self._working.model_size or "base"

        # Format times
        def _fmt(sec: float) -> str:
            total = max(0, int(sec))
            frac = sec - int(sec)
            ms = int(frac * 10)
            mm, ss = divmod(total, 60)
            return f"{mm:02d}:{ss:02d}.{ms}"

        ratio_str = "—"
        if elapsed > 0 and audio_dur > 0:
            ratio = audio_dur / elapsed
            ratio_str = f"{ratio:.2f}× real-time"
            # Colour the ratio: green-ish (accent) if fast, amber if borderline, red if slow
            if ratio >= 1.0:
                ratio_color = palette.ACCENT
            elif ratio >= 0.5:
                ratio_color = palette.WARN
            else:
                ratio_color = palette.ERROR
            self._speed_res_ratio.setStyleSheet(
                f"color: {ratio_color}; font-family: {_MONO}; "
                f"font-size: 16px; font-weight: 600; "
                f"background: transparent; border: none;"
            )

        self._speed_res_audio.setText(_fmt(audio_dur) if audio_dur else "—")
        self._speed_res_time.setText(_fmt(elapsed))
        self._speed_res_ratio.setText(ratio_str)
        self._speed_res_model.setText(model_used)

        self._speed_progress_bar.hide()
        self._speed_elapsed_lbl.setText(
            f"✓  DONE  ·  {_fmt(elapsed)}"
        )
        self._speed_reset_start_btn()

    def _on_speed_failed(self, message: str) -> None:
        """Worker raised an exception — show the error."""
        if self._speed_timer:
            self._speed_timer.stop()
            self._speed_timer = None
        self._speed_worker = None
        self._speed_progress_bar.hide()
        self._speed_elapsed_lbl.setText(f"✕  ERROR: {message[:80]}")
        self._speed_reset_start_btn()

    def _speed_reset_start_btn(self) -> None:
        """Restore the START TEST button to its initial (idle) style."""
        self._speed_start_btn.setText("▶  START TEST")
        self._speed_start_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {palette.ACCENT}; "
            f"border: 1px solid {palette.ACCENT}; padding: 8px 18px; "
            f"font-family: {_SANS}; font-size: 12px; font-weight: 300; "
            f"letter-spacing: 1.5px; min-height: 32px; }}"
            f"QPushButton:hover {{ background-color: {palette.BG_ELEVATED}; }}"
            f"QPushButton:pressed {{ color: {palette.ACCENT_DIM}; "
            f"border: 1px solid {palette.ACCENT_DIM}; }}"
            f"QPushButton:disabled {{ color: {palette.TEXT_MUTE}; "
            f"border: 1px solid {palette.BORDER}; }}"
        )

    # ------------------------------------------------------------------

    def _build_footer(self) -> QWidget:
        """Fixed-height Save / Cancel bar."""
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        footer.setFixedHeight(58)

        hl = QHBoxLayout(footer)
        hl.setContentsMargins(20, 0, 20, 0)
        hl.setSpacing(8)
        hl.addStretch(1)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setMinimumWidth(110)
        cancel_btn.clicked.connect(self.reject)
        hl.addWidget(cancel_btn)

        save_btn = QPushButton("SAVE")
        save_btn.setMinimumWidth(110)
        save_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {palette.ACCENT}; "
            f"border: 1px solid {palette.ACCENT}; padding: 8px 18px; "
            f"font-family: {_SANS}; font-size: 12px; font-weight: 300; "
            f"letter-spacing: 1.5px; text-transform: uppercase; min-height: 32px; }}"
            f"QPushButton:hover {{ background-color: {palette.BG_ELEVATED}; "
            f"color: {palette.ACCENT}; border: 1px solid {palette.ACCENT}; }}"
            f"QPushButton:pressed {{ background-color: {palette.BG_ELEVATED}; "
            f"color: {palette.ACCENT_DIM}; border: 1px solid {palette.ACCENT_DIM}; }}"
        )
        save_btn.clicked.connect(self._on_save)
        hl.addWidget(save_btn)

        return footer

    # ------------------------------------------------------------------
    # UI ↔ Settings bridge
    # ------------------------------------------------------------------

    def _load_into_ui(self) -> None:
        """Populate every widget from ``self._working``."""
        s = self._working

        # Model radios
        radio = self._model_radios.get(s.model_size)
        if radio is not None:
            radio.setChecked(True)
        # Colour the selected model row in accent immediately
        self._refresh_model_radios(s.model_size)

        # Language combo — match by code
        for i, (_, code) in enumerate(_LANGUAGE_OPTIONS):
            if code == s.language:
                self._lang_combo.setCurrentIndex(i)
                break
        else:
            self._lang_combo.setCurrentIndex(0)  # auto-detect fallback

        # Accent colour buttons
        self._refresh_accent_buttons(s.accent_color)

        # Name format
        self._format_edit.setText(s.default_name_format)

        # Keybinds
        for action_key, seq_edit in self._keybind_edits.items():
            binding = s.keybinds.get(action_key, DEFAULT_KEYBINDS.get(action_key, ""))
            seq_edit.setKeySequence(QKeySequence(binding))

        # Diarisation toggle
        self._diar_checkbox.setChecked(bool(getattr(s, "enable_diarisation", False)))

    def _collect_from_ui(self) -> Settings:
        """Build a fresh :class:`~tp_transcriber.settings.Settings` from widget state."""
        # Model
        model_size = "base"
        for value, radio in self._model_radios.items():
            if radio.isChecked():
                model_size = value
                break

        # Language
        idx = self._lang_combo.currentIndex()
        language: Optional[str] = _LANGUAGE_OPTIONS[idx][1] if idx >= 0 else None

        # Accent (tracked in _working, updated live by _on_accent_clicked)
        accent_color = self._working.accent_color

        # Name format
        fmt = self._format_edit.text().strip() or "{stem}"

        # Keybinds
        keybinds: dict[str, str] = {}
        for action_key, seq_edit in self._keybind_edits.items():
            keybinds[action_key] = seq_edit.keySequence().toString()

        return Settings(
            model_size=model_size,
            language=language,
            accent_color=accent_color,
            default_name_format=fmt,
            keybinds=keybinds,
            enable_diarisation=self._diar_checkbox.isChecked(),
        )

    # ------------------------------------------------------------------
    # Model size radio styling
    # ------------------------------------------------------------------

    def _on_model_radio_toggled(self, value: str, checked: bool) -> None:
        """Called when any model radio button is toggled."""
        if checked:
            self._refresh_model_radios(value)
            # Also update the working model_size so the speed test tab reads it.
            self._working.model_size = value
            try:
                self._speed_refresh_model_info()
            except AttributeError:
                pass  # Speed test tab not yet built at __init__ time

    def _refresh_model_radios(self, selected_value: str | None = None) -> None:
        """Restyle model radio buttons so the active choice is accent-coloured.

        When *selected_value* is ``None`` the currently-checked radio is
        detected automatically (used at load time).
        """
        if selected_value is None:
            for value, radio in self._model_radios.items():
                if radio.isChecked():
                    selected_value = value
                    break

        # Resolve the current accent hex for the selected model row.
        accent_hex = self._working_accent_hex()

        for value, radio in self._model_radios.items():
            is_selected = (value == selected_value)
            # Radio text: accent when selected, muted otherwise
            text_color = accent_hex if is_selected else palette.TEXT
            radio.setStyleSheet(
                f"QRadioButton {{ color: {text_color}; font-family: {_SANS}; "
                f"font-size: 13px; spacing: 10px; background-color: transparent; "
                f"border: none; font-weight: {'400' if is_selected else '300'}; }}"
                f"QRadioButton::indicator {{ width: 12px; height: 12px; "
                f"border: 1px solid {accent_hex if is_selected else palette.BORDER}; "
                f"border-radius: 0px; background-color: {palette.BG_DEEP}; }}"
                f"QRadioButton::indicator:checked {{ background-color: {accent_hex}; "
                f"border: 1px solid {accent_hex}; }}"
                f"QRadioButton::indicator:hover {{ border: 1px solid {palette.BORDER_HOT}; }}"
            )
            # Helper text: slightly brighter when selected
            helper_lbl = self._model_helper_labels.get(value)
            if helper_lbl:
                helper_color = palette.TEXT_DIM if is_selected else palette.TEXT_MUTE
                helper_lbl.setStyleSheet(
                    f"color: {helper_color}; font-family: {_SANS}; "
                    f"font-size: 11px; background: transparent; border: none; "
                    f"margin-left: 22px; padding: 0;"
                )

    def _working_accent_hex(self) -> str:
        """Return the hex colour for the accent currently tracked in _working."""
        for _display, key, hex_color in _ACCENT_OPTIONS:
            if key == self._working.accent_color:
                return hex_color
        return palette.ACCENT   # fallback to default cyan

    # ------------------------------------------------------------------
    # Accent colour picker
    # ------------------------------------------------------------------

    def _on_accent_clicked(self, key: str) -> None:
        self._working.accent_color = key
        self._refresh_accent_buttons(key)
        # Re-apply model radio colours so they pick up the new accent hex
        self._refresh_model_radios()

    def _refresh_accent_buttons(self, selected_key: str) -> None:
        """Restyle all four accent buttons to reflect the current selection."""
        for key, btn in self._accent_btns.items():
            hex_color: str = btn.property("accentHex")
            if key == selected_key:
                # Filled: colour background, deep text
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {hex_color}; "
                    f"color: {palette.BG_DEEP}; "
                    f"border: 1px solid {hex_color}; "
                    f"font-family: {_SANS}; font-size: 11px; font-weight: 500; "
                    f"letter-spacing: 1.5px; }}"
                    f"QPushButton:hover {{ background-color: {hex_color}; }}"
                )
            else:
                # Outline only: colour text and border, transparent fill
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: transparent; "
                    f"color: {hex_color}; "
                    f"border: 1px solid {hex_color}; "
                    f"font-family: {_SANS}; font-size: 11px; font-weight: 300; "
                    f"letter-spacing: 1.5px; }}"
                    f"QPushButton:hover {{ background-color: {palette.BG_ELEVATED}; }}"
                )

    # ------------------------------------------------------------------
    # Keyboard shortcut helpers
    # ------------------------------------------------------------------

    def _reset_single_keybind(self, action_key: str) -> None:
        default = DEFAULT_KEYBINDS.get(action_key, "")
        seq_edit = self._keybind_edits.get(action_key)
        if seq_edit is not None:
            seq_edit.setKeySequence(QKeySequence(default))

    def _restore_all_keybinds(self) -> None:
        for action_key, seq_edit in self._keybind_edits.items():
            seq_edit.setKeySequence(QKeySequence(DEFAULT_KEYBINDS.get(action_key, "")))

    # ------------------------------------------------------------------
    # Commit
    # ------------------------------------------------------------------

    def _on_save(self) -> None:
        # Stop any running speed test so we don't leave a dangling thread.
        if self._speed_worker is not None and self._speed_worker.isRunning():
            self._speed_stop()
        s = self._collect_from_ui()
        update_settings(s)
        self.accept()

    def reject(self) -> None:
        """Cancel — also stop any in-flight speed-test worker."""
        if self._speed_worker is not None and self._speed_worker.isRunning():
            self._speed_stop()
        super().reject()


# ---------------------------------------------------------------------------
# Standalone test harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # sys.path already fixed at module top (see bootstrap block above).
    from tp_transcriber.config import ensure_dirs

    ensure_dirs()

    app = QApplication(sys.argv)

    # Load the master stylesheet so the dialog inherits correct base styles
    _qss = Path(__file__).resolve().parent.parent / "theme" / "style.qss"
    if _qss.exists():
        app.setStyleSheet(_qss.read_text(encoding="utf-8"))

    dlg = SettingsDialog()
    result = dlg.exec()

    if result == QDialog.DialogCode.Accepted:
        from tp_transcriber.settings import current_settings as _cs
        s = _cs()
        print("✓ Settings saved:")
        print(f"  model_size         = {s.model_size}")
        print(f"  language           = {s.language!r}")
        print(f"  accent_color       = {s.accent_color}")
        print(f"  default_name_format= {s.default_name_format!r}")
        print(f"  keybinds           = {s.keybinds}")
    else:
        print("✗ Dialog cancelled — no changes written.")

    sys.exit(0)

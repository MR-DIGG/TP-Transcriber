"""SidebarControls — sleek inline sort + group cycler strip.

Visual layout (single thin row, ~32px tall):

    sort  DATE  ·  group  NONE

"DATE" and "NONE" are small cycler buttons: left-click advances through
the available options.  The labels "sort" and "group" are dim, the active
value is slightly brighter.  No dropdowns, no borders — just thin text.

Parameterised so the same widget works for both DIRECTORY (wav files)
and LIBRARY (entries) tabs.

Signals:
    sort_changed(str)    emits the key of the newly-active sort option
    group_changed(str)   emits the key of the newly-active group option

Public methods:
    set_sort(key: str) -> None
    set_group(key: str) -> None
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QWidget

from tp_transcriber.ui.theme import palette


# ---------------------------------------------------------------------------
# Default option lists (shared with sidebar.py for consistency)
# ---------------------------------------------------------------------------

LIBRARY_SORT_OPTIONS: list[tuple[str, str]] = [
    ("date",     "DATE"),
    ("name",     "NAME"),
    ("duration", "DURATION"),
    ("language", "LANGUAGE"),
    ("none",     "NONE"),
]

LIBRARY_GROUP_OPTIONS: list[tuple[str, str]] = [
    ("none",     "NONE"),
    ("month",    "MONTH"),
    ("language", "LANGUAGE"),
]

DIRECTORY_SORT_OPTIONS: list[tuple[str, str]] = [
    ("name",     "NAME"),
    ("duration", "DURATION"),
    ("size",     "SIZE"),
    ("none",     "NONE"),
]

DIRECTORY_GROUP_OPTIONS: list[tuple[str, str]] = [
    ("none", "NONE"),
]


# ---------------------------------------------------------------------------
# _CyclerButton — minimal clickable value that cycles through options
# ---------------------------------------------------------------------------

_CYCLER_QSS_ACTIVE = f"""
QPushButton {{
    background: transparent;
    color: {palette.TEXT_DIM};
    border: none;
    border-bottom: 1px solid transparent;
    padding: 0 2px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    font-weight: 400;
    letter-spacing: 1.5px;
    min-height: 16px;
    max-height: 16px;
}}
QPushButton:hover {{
    color: {palette.ACCENT};
    border-bottom: 1px solid {palette.ACCENT};
}}
"""

_CYCLER_QSS_DISABLED = f"""
QPushButton {{
    background: transparent;
    color: {palette.TEXT_MUTE};
    border: none;
    padding: 0 2px;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    font-weight: 400;
    letter-spacing: 1.5px;
    min-height: 16px;
    max-height: 16px;
}}
"""


class _CyclerButton(QPushButton):
    """A thin flat button that cycles through labelled options on click.

    When *options* has only one entry the button is rendered in a more
    muted style and clicking it has no effect (the value cannot change).
    """

    cycled = Signal(str)  # emits the key of the newly-active option

    def __init__(
        self,
        options: list[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        label = options[0][1] if options else "—"
        super().__init__(label, parent)
        self._options = options
        self._current_idx = 0
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_style()
        self.clicked.connect(self._on_click)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def current_key(self) -> str:
        """Return the key of the currently-displayed option."""
        if not self._options:
            return ""
        return self._options[self._current_idx][0]

    def set_key(self, key: str) -> None:
        """Switch to the option identified by *key* without emitting cycled."""
        for i, (k, label) in enumerate(self._options):
            if k == key:
                self._current_idx = i
                self.setText(label)
                return

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _apply_style(self) -> None:
        if len(self._options) > 1:
            self.setStyleSheet(_CYCLER_QSS_ACTIVE)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setStyleSheet(_CYCLER_QSS_DISABLED)
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _on_click(self) -> None:
        if len(self._options) <= 1:
            return
        self._current_idx = (self._current_idx + 1) % len(self._options)
        self.setText(self._options[self._current_idx][1])
        self.cycled.emit(self._options[self._current_idx][0])


# ---------------------------------------------------------------------------
# _DropdownButton — same visual as _CyclerButton, popup menu instead of cycle
# ---------------------------------------------------------------------------

_DROPDOWN_MENU_QSS = f"""
QMenu {{
    background: {palette.BG_ELEVATED};
    color: {palette.TEXT_DIM};
    border: 1px solid {palette.BORDER};
    border-radius: 0;
    padding: 4px 0;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    letter-spacing: 1px;
}}
QMenu::item {{
    background: transparent;
    color: {palette.TEXT_DIM};
    padding: 4px 16px;
    border: none;
}}
QMenu::item:selected {{
    background: {palette.BG_DEEP};
    color: {palette.ACCENT};
}}
QMenu::item:disabled {{
    color: {palette.TEXT_MUTE};
}}
QMenu::separator {{
    height: 1px;
    background: {palette.BORDER};
    margin: 4px 0;
}}
"""


class _DropdownButton(QPushButton):
    """A thin flat button that pops a small menu of labelled options.

    The rest-state visual is identical to :class:`_CyclerButton` so the
    sleek inline strip aesthetic is preserved — the only behavioural
    difference is that clicking opens a menu instead of advancing to the
    next option.  A small "▾" glyph follows the active value so the
    user notices that this is a dropdown rather than a cycler.

    Options can be replaced at runtime via :meth:`set_options` — useful
    for the LIBRARY group selector, whose option set grows as the user
    adds tags and tag groups.
    """

    chosen = Signal(str)  # emits the key of the newly-active option

    # Internal sentinel used to mark a header / separator entry in the
    # option list.  Keys starting with this string render as a disabled
    # divider with the label text (no signal on click).
    _HEADER_PREFIX = "__hdr__"

    def __init__(
        self,
        options: list[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        # Initial label = first non-header option, or "—" if none.
        first_label = "—"
        first_idx = -1
        for i, (k, lbl) in enumerate(options):
            if not k.startswith(self._HEADER_PREFIX):
                first_label = lbl
                first_idx = i
                break
        super().__init__(f"{first_label} ▾", parent)
        self._options: list[tuple[str, str]] = options
        self._current_idx: int = first_idx
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_style()
        self.clicked.connect(self._show_menu)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def current_key(self) -> str:
        """Return the key of the currently-displayed option."""
        if self._current_idx < 0 or not self._options:
            return ""
        return self._options[self._current_idx][0]

    def set_key(self, key: str) -> None:
        """Switch to the option identified by *key* without emitting ``chosen``."""
        for i, (k, label) in enumerate(self._options):
            if k == key:
                self._current_idx = i
                self.setText(f"{label} ▾")
                return

    def set_options(self, options: list[tuple[str, str]]) -> None:
        """Replace the option list.  Preserves current selection by key
        if the same key still exists; otherwise falls back to the first
        non-header entry.
        """
        prev_key = self.current_key()
        self._options = options
        # Try to preserve the previous selection
        for i, (k, label) in enumerate(options):
            if k == prev_key and not k.startswith(self._HEADER_PREFIX):
                self._current_idx = i
                self.setText(f"{label} ▾")
                self._apply_style()
                return
        # Otherwise reset to the first non-header option
        for i, (k, label) in enumerate(options):
            if not k.startswith(self._HEADER_PREFIX):
                self._current_idx = i
                self.setText(f"{label} ▾")
                self._apply_style()
                return
        # Empty / all-headers fallback
        self._current_idx = -1
        self.setText("— ▾")
        self._apply_style()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _apply_style(self) -> None:
        # Count selectable options (non-headers) to decide active vs disabled
        selectable = sum(
            1 for k, _ in self._options if not k.startswith(self._HEADER_PREFIX)
        )
        if selectable > 1:
            self.setStyleSheet(_CYCLER_QSS_ACTIVE)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setStyleSheet(_CYCLER_QSS_DISABLED)
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _show_menu(self) -> None:
        if not self._options:
            return
        menu = QMenu(self)
        menu.setStyleSheet(_DROPDOWN_MENU_QSS)
        for key, label in self._options:
            if key.startswith(self._HEADER_PREFIX):
                # Disabled header / section divider
                if label == "":
                    menu.addSeparator()
                else:
                    hdr = QAction(label, menu)
                    hdr.setEnabled(False)
                    menu.addAction(hdr)
                continue
            act = QAction(label, menu)
            # Bind key into the lambda via default arg to avoid late-binding
            act.triggered.connect(lambda _checked=False, k=key, l=label: self._select(k, l))
            menu.addAction(act)
        # Position menu under the button, left-aligned with it
        global_pos = self.mapToGlobal(self.rect().bottomLeft())
        menu.exec(global_pos)

    def _select(self, key: str, label: str) -> None:
        """Apply *key* as the new selection and emit ``chosen``."""
        for i, (k, _) in enumerate(self._options):
            if k == key:
                self._current_idx = i
                break
        self.setText(f"{label} ▾")
        self.chosen.emit(key)


# ---------------------------------------------------------------------------
# _DotSeparator — a small middle-dot spacer between the two cyclers
# ---------------------------------------------------------------------------

_DOT_QSS = f"""
QLabel {{
    color: {palette.TEXT_MUTE};
    background: transparent;
    font-size: 10px;
    padding: 0 4px;
}}
"""

_LABEL_QSS = f"""
QLabel {{
    color: {palette.TEXT_MUTE};
    background: transparent;
    font-family: "Inter", "Segoe UI", "SF Pro Text", sans-serif;
    font-size: 10px;
    font-weight: 300;
    letter-spacing: 1.5px;
}}
"""


# ---------------------------------------------------------------------------
# SidebarControls — the public widget
# ---------------------------------------------------------------------------

class SidebarControls(QWidget):
    """A single-row strip:  sort  [VALUE]  ·  group  [VALUE]

    Both VALUE slots are :class:`_CyclerButton` instances that cycle through
    their respective option lists on click.

    Args:
        sort_options:  List of (key, display_label) pairs for the sort cycler.
                       Defaults to :data:`LIBRARY_SORT_OPTIONS`.
        group_options: List of (key, display_label) pairs for the group cycler.
                       Defaults to :data:`LIBRARY_GROUP_OPTIONS`.
                       If only one option is supplied the button is rendered
                       in a muted, non-interactive style.
        parent:        Optional Qt parent widget.

    Signals:
        sort_changed(str)   – emitted when the user cycles the sort value.
        group_changed(str)  – emitted when the user cycles the group value.
    """

    sort_changed = Signal(str)
    group_changed = Signal(str)

    def __init__(
        self,
        sort_options: list[tuple[str, str]] | None = None,
        group_options: list[tuple[str, str]] | None = None,
        parent: QWidget | None = None,
        *,
        group_as_dropdown: bool = False,
    ) -> None:
        """
        Args:
            sort_options:        Cycler options for the SORT selector.
            group_options:       Initial options for the GROUP selector.
            parent:              Optional Qt parent.
            group_as_dropdown:   When True, the GROUP selector is rendered
                                 as a :class:`_DropdownButton` (popup menu
                                 on click) instead of a cycler.  Visual is
                                 identical at rest — only the click behavior
                                 changes.  The LIBRARY pane uses this so
                                 the user can pick from a long, dynamic
                                 list of tag-based groups.
        """
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "SidebarControls { background: transparent; border: none; }"
        )

        sort_opts = sort_options if sort_options is not None else LIBRARY_SORT_OPTIONS
        group_opts = group_options if group_options is not None else LIBRARY_GROUP_OPTIONS
        self._group_as_dropdown = group_as_dropdown

        self._build_ui(sort_opts, group_opts)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_sort(self, key: str) -> None:
        """Programmatically select the sort key without emitting sort_changed."""
        self._sort_btn.set_key(key)

    def set_group(self, key: str) -> None:
        """Programmatically select the group key without emitting group_changed."""
        self._group_btn.set_key(key)

    def set_group_options(self, options: list[tuple[str, str]]) -> None:
        """Replace the GROUP selector's option list at runtime.

        Only meaningful when the selector is a :class:`_DropdownButton`
        (i.e. ``group_as_dropdown=True``).  No-op for the cycler variant
        because a fully-dynamic cycler tends to confuse users.
        """
        if isinstance(self._group_btn, _DropdownButton):
            self._group_btn.set_options(options)

    # ------------------------------------------------------------------
    # Internal — construction
    # ------------------------------------------------------------------

    def _build_ui(
        self,
        sort_opts: list[tuple[str, str]],
        group_opts: list[tuple[str, str]],
    ) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 6, 16, 6)
        row.setSpacing(0)

        # "sort" label
        sort_lbl = QLabel("sort", self)
        sort_lbl.setStyleSheet(_LABEL_QSS)
        row.addWidget(sort_lbl)

        # Small space between label and cycler
        row.addSpacing(4)

        # Sort cycler button
        self._sort_btn = _CyclerButton(sort_opts, self)
        self._sort_btn.cycled.connect(self.sort_changed)
        row.addWidget(self._sort_btn)

        # Middle-dot separator
        dot = QLabel("·", self)
        dot.setStyleSheet(_DOT_QSS)
        row.addWidget(dot)

        # "group" label
        group_lbl = QLabel("group", self)
        group_lbl.setStyleSheet(_LABEL_QSS)
        row.addWidget(group_lbl)

        row.addSpacing(4)

        # Group selector — either a cycler (default) or a dropdown
        # (when group_as_dropdown=True at construction).  Both classes
        # implement set_key / current_key / set_options-ish APIs so the
        # surrounding code does not need to special-case them.
        if self._group_as_dropdown:
            self._group_btn = _DropdownButton(group_opts, self)
            self._group_btn.chosen.connect(self.group_changed)
        else:
            self._group_btn = _CyclerButton(group_opts, self)
            self._group_btn.cycled.connect(self.group_changed)
        row.addWidget(self._group_btn)

        # Trailing stretch keeps labels left-aligned
        row.addStretch(1)


# ---------------------------------------------------------------------------
# __main__ harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from pathlib import Path

    from PySide6.QtWidgets import (
        QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget,
    )

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    _qss = Path(__file__).parents[2] / "theme" / "style.qss"
    if _qss.exists():
        app.setStyleSheet(_qss.read_text())

    win = QMainWindow()
    win.setWindowTitle("SidebarControls — new cycler harness")
    win.setFixedSize(300, 160)
    win.setStyleSheet(f"QMainWindow {{ background: {palette.BG_SURFACE}; }}")

    central = QWidget()
    central.setStyleSheet(f"background: {palette.BG_SURFACE};")
    vl = QVBoxLayout(central)
    vl.setContentsMargins(0, 0, 0, 0)
    win.setCentralWidget(central)

    header = QLabel("LIBRARY  (5)")
    header.setStyleSheet(
        f"color: {palette.TEXT_DIM}; font-size: 11px; letter-spacing: 2px; "
        f"padding: 14px 16px 6px 16px; background: transparent;"
    )
    vl.addWidget(header)

    lib_ctrl = SidebarControls()
    lib_ctrl.sort_changed.connect(lambda k: print(f"[lib] sort  → {k!r}"))
    lib_ctrl.group_changed.connect(lambda k: print(f"[lib] group → {k!r}"))
    vl.addWidget(lib_ctrl)

    sep = QLabel("DIRECTORY  (3)")
    sep.setStyleSheet(
        f"color: {palette.TEXT_DIM}; font-size: 11px; letter-spacing: 2px; "
        f"padding: 10px 16px 6px 16px; background: transparent;"
    )
    vl.addWidget(sep)

    dir_ctrl = SidebarControls(
        sort_options=DIRECTORY_SORT_OPTIONS,
        group_options=DIRECTORY_GROUP_OPTIONS,
    )
    dir_ctrl.sort_changed.connect(lambda k: print(f"[dir] sort  → {k!r}"))
    vl.addWidget(dir_ctrl)

    vl.addStretch(1)
    win.show()
    sys.exit(app.exec())

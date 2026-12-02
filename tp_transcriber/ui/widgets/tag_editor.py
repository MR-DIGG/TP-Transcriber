"""TagEditor — the per-entry tag panel in the MainPane.

Visual layout (thin horizontal strip, ~28 px tall):

    TAGS   #urgent ×   #q4-review ×   [ + ADD TAG ]

* "TAGS" header label in tracked uppercase, dim, matching the NOTES
  header treatment in main_pane.py.
* Existing tags are rendered as ``TagChip`` instances.
* "+ ADD TAG" button toggles inline editing: it becomes a thin
  ``QLineEdit`` with autocomplete drawn from the full library tag list.
* Pressing Enter on a non-empty value emits ``tag_added(name)``.
* Pressing Escape or losing focus while empty cancels the edit.
* Removing a chip emits ``tag_removed(tag_id)``.

The widget is purely a view + intent emitter — the controller (MainWindow)
is responsible for translating these intents into ``EntryStore`` calls
and then calling ``set_tags`` with the fresh list to refresh the row.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from tp_transcriber.models.tag import Tag, TagGroup
from tp_transcriber.ui.theme import palette
from tp_transcriber.ui.widgets.tag_chip import TagChip


# ---------------------------------------------------------------------------
# QSS
# ---------------------------------------------------------------------------

_HDR_QSS = f"""
QWidget#TagEditorBar {{
    background-color: {palette.BG_SURFACE};
    border-top: 1px solid {palette.BORDER};
    border-bottom: 1px solid {palette.BORDER};
}}
QLabel#TagEditorLabel {{
    color: {palette.TEXT_MUTE};
    background: transparent;
    border: none;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 2px;
    padding: 0 12px;
}}
"""

_ADD_BTN_QSS = f"""
QPushButton#TagAddBtn {{
    background: transparent;
    color: {palette.TEXT_DIM};
    border: 1px dashed {palette.BORDER};
    border-radius: 0;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 1.5px;
    padding: 0 10px;
    min-height: 22px;
    max-height: 22px;
}}
QPushButton#TagAddBtn:hover {{
    color: {palette.ACCENT};
    border: 1px dashed {palette.ACCENT};
}}
QPushButton#TagAddBtn:disabled {{
    color: {palette.TEXT_MUTE};
    border: 1px dashed {palette.BORDER};
}}
"""

_INPUT_QSS = f"""
QLineEdit#TagInput {{
    background: {palette.BG_ELEVATED};
    color: {palette.TEXT};
    border: 1px solid {palette.ACCENT};
    border-radius: 0;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 11px;
    letter-spacing: 0.5px;
    padding: 0 6px;
    min-height: 22px;
    max-height: 22px;
    selection-background-color: {palette.ACCENT_DIM};
}}
"""

_EMPTY_HINT_QSS = f"""
QLabel#TagEditorEmpty {{
    color: {palette.TEXT_MUTE};
    background: transparent;
    border: none;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 10px;
    letter-spacing: 1px;
    padding: 0 6px;
    font-style: italic;
}}
"""


# ---------------------------------------------------------------------------
# TagEditor
# ---------------------------------------------------------------------------

class TagEditor(QWidget):
    """A horizontal tag bar pinned above the audio player.

    Signals:
        tag_added(str):   user committed a new tag name (raw text).
        tag_removed(int): user clicked × on the chip carrying ``tag_id``.

    Public methods:
        set_tags(tags, groups=None):  render chips for the entry's tags.
        set_all_tags(tags):           refresh the autocomplete pool.
        clear():                      remove all chips (entry deselected).
    """

    tag_added = Signal(str)
    tag_removed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TagEditorBar")
        self.setStyleSheet(_HDR_QSS)
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        # State
        self._all_tag_names: list[str] = []
        self._groups_by_id: dict[int, str] = {}
        # Re-entry guard: hiding the QLineEdit synchronously fires a
        # focusOut event in some Qt builds, which can re-enter _cancel_add
        # via the cancelled signal.  The guard makes the second call a no-op.
        self._collapsing_input: bool = False

        # ── Row layout ────────────────────────────────────────────────
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 12, 0)
        self._row.setSpacing(6)

        self._header_label = QLabel("TAGS", self)
        self._header_label.setObjectName("TagEditorLabel")
        self._row.addWidget(self._header_label)

        # Placeholder hint shown when an entry has zero tags.
        self._empty_hint = QLabel("// untagged", self)
        self._empty_hint.setObjectName("TagEditorEmpty")
        self._empty_hint.setStyleSheet(_EMPTY_HINT_QSS)
        self._row.addWidget(self._empty_hint)

        # ── Trailing stretch keeps the ADD control flush-right ────────
        # We insert chips between the empty hint and the trailing stretch
        # via _insert_chip below.
        self._chip_stretch_index: int = self._row.count()
        self._row.addStretch(1)

        # ── ADD TAG control: button ↔ inline QLineEdit in a stack ─────
        self._add_stack = QStackedWidget(self)
        self._add_stack.setFixedHeight(24)

        self._add_btn = QPushButton("+ ADD TAG", self._add_stack)
        self._add_btn.setObjectName("TagAddBtn")
        self._add_btn.setStyleSheet(_ADD_BTN_QSS)
        self._add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_btn.clicked.connect(self._begin_add)

        self._add_input = _TagLineEdit(self._add_stack)
        self._add_input.setObjectName("TagInput")
        self._add_input.setStyleSheet(_INPUT_QSS)
        self._add_input.setPlaceholderText("new tag…")
        self._add_input.setFixedWidth(160)
        self._add_input.committed.connect(self._on_input_committed)
        self._add_input.cancelled.connect(self._cancel_add)

        self._add_stack.addWidget(self._add_btn)    # index 0
        self._add_stack.addWidget(self._add_input)  # index 1
        self._add_stack.setCurrentIndex(0)
        self._row.addWidget(self._add_stack)

        # Chips currently displayed (so we can clear them cleanly).
        self._chips: list[TagChip] = []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_tags(
        self,
        tags: list[Tag],
        groups: list[TagGroup] | None = None,
    ) -> None:
        """Replace the current chip set with one chip per entry in *tags*.

        Args:
            tags:    The Tags currently attached to the open entry.
            groups:  Optional list of all TagGroup rows so chips can show
                     their group label.  When None the chip suppresses
                     the group hint.
        """
        # Update the id → group-name lookup for chip rendering
        if groups is not None:
            self._groups_by_id = {g.id: g.name for g in groups if g.id is not None}

        # Remove any existing chips
        for chip in self._chips:
            chip.setParent(None)
            chip.deleteLater()
        self._chips.clear()

        # Insert new chips just before the trailing stretch
        insert_at = self._chip_stretch_index
        for tag in tags:
            group_name = self._groups_by_id.get(tag.group_id) if tag.group_id else None
            chip = TagChip(tag, group_name=group_name, parent=self)
            # Closure over tag id — captures by value via default arg
            chip.remove_clicked.connect(
                lambda _checked=False, t=tag: self._on_chip_removed(t)
            )
            self._row.insertWidget(insert_at, chip)
            self._chips.append(chip)
            insert_at += 1
        # Move the recorded insert index back to before the stretch so
        # the next set_tags() places chips in the correct position.
        # (No state change needed — _chip_stretch_index is constant.)

        # Toggle "// untagged" hint
        self._empty_hint.setVisible(len(tags) == 0)

    def set_all_tags(self, tags: list[Tag]) -> None:
        """Refresh the autocomplete pool used by the inline input."""
        self._all_tag_names = sorted({t.name for t in tags}, key=str.lower)
        # Rebuild the completer model so the new names are reachable.
        completer = QCompleter(self._all_tag_names, self._add_input)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._add_input.setCompleter(completer)

    def clear(self) -> None:
        """Remove every chip (called when no entry is open)."""
        self.set_tags([], None)
        self._cancel_add()

    # ------------------------------------------------------------------
    # Internal — add-tag UX
    # ------------------------------------------------------------------

    def _begin_add(self) -> None:
        """Swap the [+ ADD TAG] button for the inline QLineEdit and focus it."""
        self._add_input.clear()
        self._add_stack.setCurrentIndex(1)
        self._add_input.setFocus(Qt.FocusReason.MouseFocusReason)

    def _cancel_add(self) -> None:
        """Swap the QLineEdit back for the [+ ADD TAG] button."""
        if self._collapsing_input:
            return
        self._collapsing_input = True
        try:
            self._add_input.blockSignals(True)
            self._add_input.clear()
            self._add_input.blockSignals(False)
            self._add_stack.setCurrentIndex(0)
        finally:
            self._collapsing_input = False

    def _on_input_committed(self, text: str) -> None:
        """User pressed Enter — emit ``tag_added`` and reset the input."""
        if self._collapsing_input:
            return
        clean = (text or "").strip().lstrip("#").strip()
        if clean:
            self.tag_added.emit(clean)
        self._cancel_add()

    def _on_chip_removed(self, tag: Tag) -> None:
        """Forward a chip × click as ``tag_removed(tag_id)``."""
        if tag.id is not None:
            self.tag_removed.emit(tag.id)


# ---------------------------------------------------------------------------
# _TagLineEdit — QLineEdit that emits explicit commit / cancel signals
# ---------------------------------------------------------------------------

class _TagLineEdit(QLineEdit):
    """QLineEdit that emits ``committed(text)`` on Return and
    ``cancelled()`` on Escape or focus-out while empty.
    """

    committed = Signal(str)
    cancelled = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.committed.emit(self.text())
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # type: ignore[override]
        # If the user clicks away with text in the box, treat as commit so
        # they don't lose what they typed.  An empty box is a cancel.
        text = self.text().strip()
        if text:
            self.committed.emit(self.text())
        else:
            self.cancelled.emit()
        super().focusOutEvent(event)

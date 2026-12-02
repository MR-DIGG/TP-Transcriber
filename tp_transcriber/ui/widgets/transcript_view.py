"""TranscriptView — monospace transcript display with five overlapping capabilities.

1. **Word-level smooth wave with momentum** — the cyan glow wave targets the
   centre of the currently-playing *word* (not just the segment), and an
   animation timer lerps the painted position toward the target at ~60 Hz with
   ≈18 % damping per tick so motion feels like it has inertia.

2. **Inline edits in neon orange** — two edit types stored in an external JSON
   file; original ``.txt`` is never modified.  Strikeouts render with
   ``QTextCharFormat.setFontStrikeOut`` in ``TEXT_DIM``; additions render with
   ``EDIT_ORANGE`` foreground.  Edit char positions are in "base doc space" —
   i.e., positions in the fully rendered document before any additions are
   inserted.

3. **Search highlight** — ``begin_search(query)`` finds all occurrences,
   highlights them with ``ACCENT_DIM``; the active match gets full ``ACCENT``
   background.  ``search_next`` / ``search_prev`` cycle them.  Speaker labels
   are excluded from the search surface.  ``match_count_changed(int, int)``
   keeps external UI in sync.

4. **Click-to-seek hover mode** — ``set_seek_mode(True)`` switches to a
   crosshair cursor, underlines hovered segments with a 1 px ``ACCENT`` line,
   and emits ``seek_requested(ms)`` on click.  Audio is **not** auto-played.

5. **Speaker labels** — segments with a ``"speaker"`` field get a bold
   ``TEXT_DIM`` prefix (e.g. ``SPEAKER_00: ``).  Labels are decorative: they
   are excluded from both the search and edit surfaces.

Public API
----------
::

    # content
    def set_segments(self, segments: list[dict]) -> None
    def append_segment(self, text: str) -> None
    def set_full_text(self, text: str) -> None

    # playback highlight
    def set_playhead_ms(self, ms: int) -> None
    def clear_highlight(self) -> None

    # search
    def begin_search(self, query: str) -> None
    def search_next(self) -> None
    def search_prev(self) -> None
    def end_search(self) -> None
    match_count_changed = Signal(int, int)   # (current_1based, total)

    # click-to-seek mode
    def set_seek_mode(self, on: bool) -> None
    seek_requested = Signal(int)   # ms

    # inline edits
    def set_edits(self, edits: list[dict]) -> None
    edits_changed = Signal(list)   # full edits list (Wave 3 persists)

    # legacy / compat
    def set_editable(self, editable: bool) -> None
    edited_text = Signal(str)      # Ctrl/Cmd+S in edit mode

Edit dict schema
----------------
::

    {"type": "strikeout", "char_start": int, "char_end": int}
    {"type": "addition",  "anchor_char": int, "text": str}

All char positions are in **base doc space**: positions in the rendered
document after speaker labels are inserted, but *before* any addition text is
inserted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QKeySequence,
    QPainter,
    QResizeEvent,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QTextEdit, QWidget

from tp_transcriber.ui.theme import palette


# ---------------------------------------------------------------------------
# Internal data structures
# ---------------------------------------------------------------------------

@dataclass
class _SegRange:
    """Character range + timing of a single whisper segment in the document."""

    char_start: int    # inclusive, in doc space
    char_end: int      # exclusive, in doc space
    time_start: float  # seconds
    time_end: float    # seconds


@dataclass
class _WordRange:
    """Character range + timing of a single word within a segment."""

    time_start: float
    time_end: float
    char_start: int    # inclusive, in doc space
    char_end: int      # exclusive, in doc space


# ---------------------------------------------------------------------------
# Transparent overlay widget
# ---------------------------------------------------------------------------

class _GlowOverlay(QWidget):
    """Paints the moving wave glow and the seek-mode hover underline.

    Placed as a child of the viewport so it stays anchored to the visible
    text area across scrolling.  ``WA_TransparentForMouseEvents`` is set so
    clicks/selection pass through to the underlying QTextEdit unchanged.
    """

    _FADE_IN_SEC: float = 0.15   # ramp from 0 → full alpha over this many seconds
    _PEAK_ALPHA: int = 180        # max alpha (0-255) at the wave crest

    def __init__(self, owner: "TranscriptView") -> None:
        super().__init__(owner.viewport())
        self._owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # ------------------------------------------------------------------
    # Qt override
    # ------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_wave(painter)
        self._paint_seek_hover(painter)
        painter.end()

    # ------------------------------------------------------------------
    # Wave — crisp rectangle tracer
    # ------------------------------------------------------------------

    def _paint_wave(self, painter: QPainter) -> None:
        """Paint a sharp rectangular highlight over the current word.

        When word-level timestamps are available the rectangle exactly covers
        the current word's character bounds (no soft gradient, no oval bleed).
        When only segment data is present the rect is centred on the animated
        ``_paint_x / _paint_y`` position with a fixed proportional size.

        In both cases the shape is a solid-filled rectangle with 1 px accent
        lines along the top and bottom edges.  Antialiasing is disabled so the
        edges are perfectly crisp.
        """
        owner = self._owner
        if not owner._anim_has_target:
            return
        seg = owner._current_segment()
        if seg is None:
            return

        # Fade-in alpha ramp from segment start.
        time_in_seg = owner._playhead_sec - seg.time_start
        if self._FADE_IN_SEC > 0:
            alpha_factor = max(0.0, min(1.0, time_in_seg / self._FADE_IN_SEC))
        else:
            alpha_factor = 1.0
        if alpha_factor <= 0.0:
            return

        accent = QColor(palette.ACCENT)
        peak = int(self._PEAK_ALPHA * alpha_factor)
        r, g, b = accent.red(), accent.green(), accent.blue()

        fm = owner.fontMetrics()
        font_h = max(1, fm.height())
        vp_h = owner.viewport().height()

        # ── Try word-level exact bounds ───────────────────────────────────
        word = owner._word_at_time(owner._playhead_sec) if owner._word_doc_ranges else None
        if word is not None:
            doc = owner.document()
            c0 = QTextCursor(doc)
            c0.setPosition(word.char_start)
            c1 = QTextCursor(doc)
            c1.setPosition(min(word.char_end, doc.characterCount() - 1))
            r0 = owner.cursorRect(c0)
            r1 = owner.cursorRect(c1)

            # Skip drawing if the word is completely outside the visible area.
            if r0.top() > vp_h or r1.bottom() < 0:
                return

            if r0.top() == r1.top():
                # ── Single-line word: exact rect ──────────────────────────
                x0 = r0.left()
                y0 = r0.top()
                rect_w = max(4, r1.left() - r0.left())
                rect_h = r0.height()
            else:
                # ── Wrapping word (rare): fall back to animated position ──
                cx = owner._paint_x
                cy = owner._paint_y
                if cy < 0 or cy > vp_h:
                    return
                char_w = fm.horizontalAdvance("m") or max(8, font_h // 2)
                rect_w = max(40, int(char_w * 5))
                rect_h = font_h
                x0 = int(cx - rect_w / 2)
                y0 = int(cy - rect_h / 2)
        else:
            # ── No word data: animated centre with fixed proportional size ─
            cx = owner._paint_x
            cy = owner._paint_y
            if cy < 0 or cy > vp_h:
                return
            char_w = fm.horizontalAdvance("m") or max(8, font_h // 2)
            rect_w = max(60, int(char_w * 7))
            rect_h = max(font_h, int(font_h * 1.1))
            x0 = int(cx - rect_w / 2)
            y0 = int(cy - rect_h / 2)

        # ── Draw: crisp rectangle — no antialiasing, no gradient ─────────
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        fill_c = QColor(r, g, b, int(peak * 0.28))
        painter.setBrush(fill_c)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(x0, y0, rect_w, rect_h)

        border_c = QColor(r, g, b, peak)
        painter.setPen(border_c)
        painter.drawLine(x0, y0, x0 + rect_w - 1, y0)
        painter.drawLine(x0, y0 + rect_h - 1, x0 + rect_w - 1, y0 + rect_h - 1)

    # ------------------------------------------------------------------
    # Seek hover — line under cursor, resolved at paint time
    # ------------------------------------------------------------------

    def _paint_seek_hover(self, painter: QPainter) -> None:
        """Paint the seek-mode hover indicator on the line under the cursor.

        Design intent
        -------------
        The hover is the user's "where will I seek if I click here?"
        targeting reticle.  Two competing requirements:

        1. **Stay anchored to the mouse.**  Painting an entire wrapping
           segment put the bottom of the highlight nowhere near the
           cursor.
        2. **Survive scrolling without jitter.**  A previous design
           cached ``_seek_hover_doc_pos`` in mouse/scroll handlers and
           rendered via ``cursorRect`` here.  That split the
           ``cursorForPosition`` → ``cursorRect`` round-trip across two
           event-loop turns, so the two could disagree on the layout
           snapshot during a scroll — the cached doc-pos would resolve
           to a *pre-scroll* row, and ``cursorRect`` at paint time
           would map it back to that pre-scroll row's *current*
           position, leaving the highlight on the row above (or below)
           the cursor.

        The fix is to do **both** calls right here, atomically: read
        ``QCursor.pos()`` at paint time, run ``cursorForPosition`` to
        resolve the row, and immediately get its ``cursorRect``.  Both
        sides of the round-trip see the exact same scroll state, so
        the highlight cannot lag a frame behind the cursor.

        Shape: one solid rectangle from ``LEFT`` to ``RIGHT`` at the
        height of the line directly under the cursor, plus a 1 px
        accent underline along the bottom of that row.
        """
        owner = self._owner
        if not owner._seek_mode:
            return

        doc = owner.document()
        if doc.characterCount() == 0:
            return

        vp = owner.viewport()
        global_pt = QCursor.pos()
        vp_pt = vp.mapFromGlobal(global_pt)
        if not vp.rect().contains(vp_pt):
            return  # mouse has wandered off — no reticle to draw

        # ── Single atomic snapshot of the layout under the mouse ─────
        # cursorForPosition translates the *current* viewport point to
        # a document cursor; cursorRect on that same cursor returns the
        # row rect in the *same* layout snapshot.  No state-tracking
        # across event-loop boundaries, so scroll timing cannot split
        # the two operations into mismatched coordinate frames.
        cursor = owner.cursorForPosition(vp_pt)
        r = owner.cursorRect(cursor)
        line_h = max(1, r.height())

        accent = QColor(palette.ACCENT)
        r_a, g_a, b_a = accent.red(), accent.green(), accent.blue()
        vp_w = vp.width()
        LEFT = 2
        RIGHT = max(LEFT + 1, vp_w - 2)

        fill = QColor(r_a, g_a, b_a, 55)
        underline = QColor(r_a, g_a, b_a, 210)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setBrush(fill)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(LEFT, r.top(), RIGHT - LEFT, line_h)
        painter.setPen(underline)
        painter.drawLine(
            LEFT, r.top() + line_h - 1,
            RIGHT - 1, r.top() + line_h - 1,
        )


# ---------------------------------------------------------------------------
# TranscriptView
# ---------------------------------------------------------------------------

class TranscriptView(QTextEdit):
    """Monospace transcript display with streaming append, karaoke highlight,
    word-smooth wave animation, inline edits, search, and click-to-seek.
    """

    # ── Signals ─────────────────────────────────────────────────────────
    edited_text = Signal(str)          # Ctrl/Cmd+S in editable mode → full text
    match_count_changed = Signal(int, int)  # (current_1based, total)
    seek_requested = Signal(int)       # ms — emitted on click in seek mode
    edits_changed = Signal(list)       # full edits list — Wave 3 persists this

    # Active-segment background tint — noticeably brighter than BG_DEEP so the
    # highlighted block is clearly visible behind the glow overlay.
    # BG_SURFACE (#12121A) was too close to BG_DEEP (#0A0A0F); this cyan-tinted
    # dark blue gives much better contrast without washing out the text.
    _ACTIVE_BG = QColor(18, 18, 42)

    # Animation damping: 18 % of remaining distance each 16 ms tick.
    _DAMP = 0.18

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TranscriptView")
        self.setReadOnly(True)
        self.setAcceptRichText(False)

        # Comfortable ~1.4× line height.
        self._block_fmt = QTextBlockFormat()
        self._block_fmt.setLineHeight(140, 1)  # 1 = ProportionalHeight

        # Double-click enters edit mode.
        self.mouseDoubleClickEvent = self._on_double_click  # type: ignore[method-assign]

        # ── Document state ───────────────────────────────────────────────
        self._segments_raw: list[dict] = []

        # Base doc ranges — char positions after labels but before edits.
        self._seg_base_ranges: list[_SegRange] = []
        self._word_base_ranges: list[_WordRange] = []
        self._label_base_ranges: list[tuple[int, int]] = []  # (start, end) per label

        # Doc ranges — char positions after edits are applied.
        self._seg_doc_ranges: list[_SegRange] = []
        self._word_doc_ranges: list[_WordRange] = []
        self._label_doc_ranges: list[tuple[int, int]] = []

        # Edits list (in base doc space).
        self._edits: list[dict] = []

        # ── Playback state ───────────────────────────────────────────────
        self._current_idx: int = -1
        self._playhead_sec: float = 0.0

        # Format used to clear an active-segment background tint.
        #
        # We deliberately use ``NoBrush`` (rather than a solid BG_DEEP
        # fill) so the cleared character range carries *no* character-
        # level background.  The widget's CSS background (``BG_DEEP``)
        # then shows through, which is exactly what unplayed segments
        # render against.  Painting an explicit ``BG_DEEP`` char-level
        # brush over the same RGB renders subtly differently in Qt's
        # text-frame compositor on some platforms — that's what
        # produced the "tracer leaves a black background behind it"
        # effect the user reported: played segments looked darker /
        # flatter than the still-unplayed text around them.
        self._clear_bg_fmt = QTextCharFormat()
        self._clear_bg_fmt.setBackground(QBrush(Qt.BrushStyle.NoBrush))

        # ── Wave animation ───────────────────────────────────────────────
        # _target_x/y  — where the wave *wants* to be (set each playhead tick)
        # _paint_x/y   — where it is currently painted (lerped toward target)
        self._target_x: float = 0.0
        self._target_y: float = 0.0
        self._paint_x: float = 0.0
        self._paint_y: float = 0.0
        self._anim_has_target: bool = False  # False → overlay draws nothing

        # Track the last seen scroll positions so _anim_tick can detect a
        # manual scroll between playhead ticks and re-anchor the tracer
        # to the current word's *new* viewport position instead of lerping
        # from the pre-scroll coordinates (which would make the tracer
        # appear to fly off-screen or disappear briefly).  Initialised to
        # -1 so the very first tick treats the position as "changed" and
        # establishes a baseline.
        self._last_scroll_y: int = -1
        self._last_scroll_x: int = -1

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)   # ~60 Hz
        self._anim_timer.timeout.connect(self._anim_tick)
        self._anim_timer.start()

        # ── Search state ─────────────────────────────────────────────────
        self._search_query: str = ""
        self._search_cursors: list[QTextCursor] = []
        self._search_idx: int = -1

        self._fmt_search_active = QTextCharFormat()
        self._fmt_search_active.setBackground(QColor(palette.ACCENT))

        self._fmt_search_dim = QTextCharFormat()
        self._fmt_search_dim.setBackground(QColor(palette.ACCENT_DIM))

        # Use NoBrush for the same reason as ``_clear_bg_fmt`` above —
        # a transparent char-level background reads identically to the
        # widget's CSS background, whereas an explicit BG_DEEP fill can
        # subtly differ.
        self._fmt_search_clear = QTextCharFormat()
        self._fmt_search_clear.setBackground(QBrush(Qt.BrushStyle.NoBrush))

        # ── Seek mode ────────────────────────────────────────────────────
        self._seek_mode: bool = False
        self._seek_hover_seg_idx: int = -1
        # Document character position currently under the cursor (seek mode).
        # Used to resolve word-level hover precision in _paint_seek_hover.
        self._seek_hover_doc_pos: int = -1

        # ── Glow overlay ─────────────────────────────────────────────────
        self._overlay = _GlowOverlay(self)
        self._overlay.resize(self.viewport().size())
        self._overlay.show()

        # Both scroll directions feed a single handler that
        #   (a) re-detects the seek-mode hover from the *current* mouse
        #       position so the targeting reticle follows the mouse even
        #       when the user scrolls without moving the cursor, and
        #   (b) immediately re-anchors the playback tracer to the new
        #       viewport position of the current word, so the user never
        #       sees the tracer floating where the word used to be.
        # The handler also calls _overlay.update() so the new positions
        # are painted before the next anim tick.
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.horizontalScrollBar().valueChanged.connect(self._on_scrolled)

    # ======================================================================
    # Public API — content
    # ======================================================================

    def set_segments(self, segments: list[dict]) -> None:
        """Replace content from timed whisper segments.

        Reads ``start``, ``end``, ``text``, optional ``speaker``, and optional
        ``words`` (list of ``{start, end, text}`` dicts) from each segment.
        Clears existing edits (Wave 3 should call ``set_edits`` afterward to
        re-apply any saved edits for this entry).
        """
        self._segments_raw = list(segments)
        self._edits = []
        self._reset_search_internal()
        self._reset_playback_state()
        self._full_render()

    def append_segment(self, text: str) -> None:
        """Append *text* and scroll to the bottom (used during live streaming).

        Does not register segment timing — call ``set_segments`` once the
        full result is available to arm the highlight system.
        """
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        existing = self.toPlainText()
        if existing and not existing.endswith((" ", "\n")):
            cursor.insertText(" ")
        cursor.setBlockFormat(self._block_fmt)
        cursor.insertText(text)
        self.setTextCursor(cursor)
        self._scroll_to_bottom()

    def set_full_text(self, text: str) -> None:
        """Replace the entire document; clears segment and edit tracking."""
        self._segments_raw = []
        self._edits = []
        self._seg_base_ranges = []
        self._word_base_ranges = []
        self._label_base_ranges = []
        self._seg_doc_ranges = []
        self._word_doc_ranges = []
        self._label_doc_ranges = []
        self._reset_search_internal()
        self._reset_playback_state()

        self.setPlainText(text)
        all_c = QTextCursor(self.document())
        all_c.select(QTextCursor.SelectionType.Document)
        all_c.setBlockFormat(self._block_fmt)
        self._scroll_to_bottom()
        self._overlay.update()

    # ======================================================================
    # Public API — playback highlight
    # ======================================================================

    def set_playhead_ms(self, ms: int) -> None:
        """Drive the karaoke highlight and wave animation from an audio position.

        Finds the segment (and word, if available) containing *ms*/1000 seconds,
        updates the static background tint on segment change, and updates the
        animation target so the wave glides to the new word position.
        """
        self._playhead_sec = max(0.0, ms / 1000.0)

        if not self._seg_doc_ranges:
            self._anim_has_target = False
            self._overlay.update()
            return

        new_idx = self._segment_index_at(self._playhead_sec)

        if new_idx != self._current_idx:
            # Repaint background tints.
            if 0 <= self._current_idx < len(self._seg_doc_ranges):
                self._apply_bg_to_range(
                    self._seg_doc_ranges[self._current_idx], self._clear_bg_fmt
                )
            if 0 <= new_idx < len(self._seg_doc_ranges):
                active_fmt = QTextCharFormat()
                active_fmt.setBackground(self._ACTIVE_BG)
                self._apply_bg_to_range(self._seg_doc_ranges[new_idx], active_fmt)
                self._ensure_segment_visible(self._seg_doc_ranges[new_idx])
            self._current_idx = new_idx

        # Update animation target.
        center = self._compute_wave_target()
        if center is not None:
            tx, ty = center
            if not self._anim_has_target:
                # First activation — snap immediately instead of flying from (0, 0).
                self._paint_x = tx
                self._paint_y = ty
                self._anim_has_target = True
            self._target_x = tx
            self._target_y = ty
        else:
            self._anim_has_target = False

        self._overlay.update()

    def clear_highlight(self) -> None:
        """Remove segment background and hide the wave (e.g. on stop)."""
        if 0 <= self._current_idx < len(self._seg_doc_ranges):
            self._apply_bg_to_range(
                self._seg_doc_ranges[self._current_idx], self._clear_bg_fmt
            )
        self._current_idx = -1
        self._playhead_sec = 0.0
        self._anim_has_target = False
        self._overlay.update()

    # ======================================================================
    # Public API — search
    # ======================================================================

    def begin_search(self, query: str) -> None:
        """Find all occurrences of *query* and highlight them.

        Speaker labels are excluded.  The first match is made active.
        Emits ``match_count_changed(1, total)`` or ``(0, 0)`` if no hits.
        """
        self._reset_search_internal()
        if not query:
            self.match_count_changed.emit(0, 0)
            return

        self._search_query = query
        doc = self.document()
        cursor = doc.find(query, 0)

        while not cursor.isNull():
            pos = cursor.selectionStart()
            if not self._is_in_label_range(pos):
                # Store a copy with the selection preserved.
                stored = QTextCursor(cursor)
                self._search_cursors.append(stored)
                # Apply dim highlight via a copy (doesn't lose selection on `stored`).
                dim_copy = QTextCursor(cursor)
                dim_copy.mergeCharFormat(self._fmt_search_dim)
            cursor = doc.find(query, cursor)

        if self._search_cursors:
            self._search_idx = 0
            self._highlight_active_match()
            self._scroll_to_match(0)

        total = len(self._search_cursors)
        current = self._search_idx + 1 if total > 0 else 0
        self.match_count_changed.emit(current, total)

    def search_next(self) -> None:
        """Advance to the next search match."""
        if not self._search_cursors:
            return
        self._search_idx = (self._search_idx + 1) % len(self._search_cursors)
        self._highlight_active_match()
        self._scroll_to_match(self._search_idx)
        self.match_count_changed.emit(self._search_idx + 1, len(self._search_cursors))

    def search_prev(self) -> None:
        """Go back to the previous search match."""
        if not self._search_cursors:
            return
        self._search_idx = (self._search_idx - 1) % len(self._search_cursors)
        self._highlight_active_match()
        self._scroll_to_match(self._search_idx)
        self.match_count_changed.emit(self._search_idx + 1, len(self._search_cursors))

    def end_search(self) -> None:
        """Clear all search highlights."""
        self._reset_search_internal()
        self.match_count_changed.emit(0, 0)

    # ======================================================================
    # Public API — seek mode
    # ======================================================================

    def set_seek_mode(self, on: bool) -> None:
        """Toggle click-to-seek mode.

        When *on*: cursor becomes a crosshair, hovering over a segment draws a
        thin 1 px ``ACCENT`` underline, and clicking emits ``seek_requested(ms)``.
        Audio is NOT auto-played — the caller must connect the signal to the
        player's seek slot only (not play).

        When *off*: restore the normal IBeam cursor and cancel any hover state.
        """
        self._seek_mode = on
        vp = self.viewport()
        if on:
            vp.setCursor(Qt.CursorShape.CrossCursor)
            self.setMouseTracking(True)
            vp.setMouseTracking(True)
            # Seed the hover state from the *current* mouse position so
            # the targeting reticle shows up immediately when the user
            # toggles seek mode without having to wiggle the mouse.  If
            # the cursor isn't currently over the viewport we leave the
            # state cleared and wait for the next mouseMoveEvent.
            global_pt = QCursor.pos()
            vp_pt = vp.mapFromGlobal(global_pt)
            if vp.rect().contains(vp_pt):
                self._seek_hover_seg_idx = self._seg_idx_at_viewport_point(vp_pt)
                self._seek_hover_doc_pos = self.cursorForPosition(vp_pt).position()
            else:
                self._seek_hover_seg_idx = -1
                self._seek_hover_doc_pos = -1
        else:
            vp.setCursor(Qt.CursorShape.IBeamCursor)
            self.setMouseTracking(False)
            vp.setMouseTracking(False)
            self._seek_hover_seg_idx = -1
            self._seek_hover_doc_pos = -1
        self._overlay.update()

    # ======================================================================
    # Public API — inline edits
    # ======================================================================

    def set_edits(self, edits: list[dict]) -> None:
        """Apply an edits list (loaded from ``{id}.edits.json``) to the document.

        Triggers a full document rebuild from ``_segments_raw`` + the new edits,
        so any previously applied edits are replaced cleanly.
        Wave 3 should call this after ``set_segments`` to restore saved edits.

        Fast path: if the new edits list is empty *and* no edits are currently
        applied, there is nothing to do and a re-render would be pure waste.
        ``MainWindow._present_entry`` calls ``set_edits(_read_edits(entry))``
        immediately after ``set_segments(...)``; for the common case of an
        entry the user has not manually edited, ``_read_edits`` returns ``[]``
        and ``self._edits`` is already ``[]`` (cleared inside
        ``set_segments``).  Without this short-circuit, every entry selection
        triggers ``_full_render`` twice in a row, doubling the visible delay.

        The short-circuit also dodges a latent wipe-after-``set_full_text``
        bug: ``set_full_text`` leaves ``_segments_raw`` empty, and an
        unconditional ``_full_render`` would call ``self.clear()`` and
        discard the plain-text body that was just installed.
        """
        new_edits = list(edits)
        if not new_edits and not self._edits:
            return
        self._edits = new_edits
        self._reset_search_internal()
        self._full_render()

    # Legacy compat — set_editable / edited_text kept from previous API.
    def set_editable(self, editable: bool) -> None:
        """Toggle whether the user can type in the transcript."""
        self.setReadOnly(not editable)

    # ======================================================================
    # Internal — document rendering
    # ======================================================================

    def _full_render(self) -> None:
        """Rebuild the entire document from ``_segments_raw`` + ``_edits``.

        Must be called on the UI thread.  Preserves the current vertical scroll
        position so the view doesn't jump unexpectedly on re-renders.

        Performance note
        ----------------
        The previous implementation called ``QTextCursor.insertText`` once per
        word.  ``QTextDocument`` does O(N) bookkeeping on each insertion, so
        with whisper's ``word_timestamps=True`` (always on) the cost grew to
        roughly O(N²) and a 1-hour transcript (10–30 k words) froze the UI
        thread for tens of seconds whenever the user clicked an entry.

        The current version assembles the document text and all per-segment /
        per-word / per-label character ranges in pure Python first, then does
        a single bulk ``setPlainText`` followed by one ``mergeCharFormat`` per
        speaker label.  Pure-Python string building is O(N); the bulk
        ``setPlainText`` takes Qt's optimised text-load path.  Total cost
        drops from many seconds to a few ms regardless of transcript length.
        """
        vscroll = self.verticalScrollBar().value()

        # Reset cached ranges — they get rebuilt below.
        self._seg_base_ranges = []
        self._word_base_ranges = []
        self._label_base_ranges = []

        if not self._segments_raw:
            self.clear()
            self._sync_doc_ranges_from_base()
            self._overlay.update()
            return

        # ── PASS 1: assemble full text + char ranges in pure Python ──────
        # Position counting in Python (``pos += len(chunk)``) lines up
        # exactly with Qt's character positions after ``setPlainText`` —
        # Qt counts visible chars and block separators each as one
        # position, matching Python's ``len("...\n...")`` behaviour.
        parts: list[str] = []
        pos: int = 0
        seg_ranges: list[_SegRange] = []
        word_ranges: list[_WordRange] = []
        label_ranges: list[tuple[int, int]] = []

        for raw in self._segments_raw:
            if not isinstance(raw, dict):
                continue
            try:
                t_start = float(raw.get("start", 0))
                t_end = float(raw.get("end", 0))
                text = str(raw.get("text", ""))
            except (TypeError, ValueError):
                continue

            spk = raw.get("speaker")
            speaker: Optional[str] = spk if isinstance(spk, str) and spk else None

            words_raw_v = raw.get("words")
            words_raw: list = words_raw_v if isinstance(words_raw_v, list) else []

            # Speaker label (decorative; excluded from search/edit surfaces).
            if speaker:
                label_text = f"{speaker}: "
                label_start = pos
                parts.append(label_text)
                pos += len(label_text)
                label_ranges.append((label_start, pos))

            seg_start = pos

            if words_raw:
                for wd in words_raw:
                    if not isinstance(wd, dict):
                        continue
                    try:
                        w_start = float(wd["start"])
                        w_end = float(wd["end"])
                        w_text = str(wd["text"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    word_cs = pos
                    parts.append(w_text)
                    pos += len(w_text)
                    word_ranges.append(
                        _WordRange(
                            time_start=w_start,
                            time_end=w_end,
                            char_start=word_cs,
                            char_end=pos,
                        )
                    )
            else:
                parts.append(text)
                pos += len(text)

            seg_ranges.append(
                _SegRange(
                    char_start=seg_start,
                    char_end=pos,
                    time_start=t_start,
                    time_end=t_end,
                )
            )

        full_text = "".join(parts)

        # ── PASS 2: one bulk write to the document ───────────────────────
        self.setPlainText(full_text)

        self._seg_base_ranges = seg_ranges
        self._word_base_ranges = word_ranges
        self._label_base_ranges = label_ranges

        # ── PASS 3: apply formatting to the (small) set of label ranges ──
        if label_ranges:
            label_fmt = QTextCharFormat()
            label_fmt.setForeground(QColor(palette.TEXT_DIM))
            label_fmt.setFontWeight(700)  # bold for speaker IDs
            doc = self.document()
            for ls, le in label_ranges:
                c = QTextCursor(doc)
                c.setPosition(ls)
                c.setPosition(le, QTextCursor.MoveMode.KeepAnchor)
                c.mergeCharFormat(label_fmt)

        # Apply line-height block format to the whole document in one pass.
        all_c = QTextCursor(self.document())
        all_c.select(QTextCursor.SelectionType.Document)
        all_c.setBlockFormat(self._block_fmt)

        # Apply edits on top of the base document.
        self._apply_edits_to_document()

        # Park at the top for a freshly loaded entry; preserve scroll otherwise.
        if vscroll == 0:
            top = QTextCursor(self.document())
            top.movePosition(QTextCursor.MoveOperation.Start)
            self.setTextCursor(top)
        self.verticalScrollBar().setValue(vscroll)
        self._overlay.update()

    def _apply_edits_to_document(self) -> None:
        """Apply ``_edits`` to the already-rendered base document.

        Updates ``_seg_doc_ranges``, ``_word_doc_ranges``, and
        ``_label_doc_ranges`` to reflect the shifted positions after additions.
        """
        if not self._edits:
            self._sync_doc_ranges_from_base()
            return

        additions: list[dict] = sorted(
            [e for e in self._edits if e.get("type") == "addition"],
            key=lambda e: e.get("anchor_char", 0),
        )
        strikeouts: list[dict] = [
            e for e in self._edits if e.get("type") == "strikeout"
        ]

        # ── Additions — insert orange text left-to-right ─────────────────
        edit_orange_fmt = QTextCharFormat()
        edit_orange_fmt.setForeground(QColor(palette.EDIT_ORANGE))

        applied: list[tuple[int, int]] = []  # (base_anchor_char, text_len)
        cumulative_offset = 0
        doc_len = self.document().characterCount()

        for add in additions:
            base_anchor: int = add.get("anchor_char", 0)
            add_text: str = add.get("text", "")
            if not add_text:
                continue
            doc_anchor = base_anchor + cumulative_offset
            doc_anchor = max(0, min(doc_anchor, doc_len - 1 + cumulative_offset))
            c = QTextCursor(self.document())
            c.setPosition(doc_anchor)
            c.insertText(add_text, edit_orange_fmt)
            cumulative_offset += len(add_text)
            applied.append((base_anchor, len(add_text)))

        # ── Strikeouts — apply with adjusted positions ────────────────────
        strikeout_fmt = QTextCharFormat()
        strikeout_fmt.setFontStrikeOut(True)
        strikeout_fmt.setForeground(QColor(palette.TEXT_DIM))

        for so in strikeouts:
            base_start: int = so.get("char_start", 0)
            base_end: int = so.get("char_end", 0)
            off_start = sum(ln for a, ln in applied if a <= base_start)
            off_end = sum(ln for a, ln in applied if a <= base_end)
            doc_start = base_start + off_start
            doc_end = base_end + off_end
            c = QTextCursor(self.document())
            c.setPosition(doc_start)
            c.setPosition(doc_end, QTextCursor.MoveMode.KeepAnchor)
            c.mergeCharFormat(strikeout_fmt)

        # ── Recompute doc ranges accounting for all additions ─────────────
        def _to_doc(base_pos: int) -> int:
            """Convert a base-doc position to a post-edit doc position."""
            return base_pos + sum(ln for a, ln in applied if a <= base_pos)

        self._seg_doc_ranges = [
            _SegRange(
                char_start=_to_doc(s.char_start),
                char_end=_to_doc(s.char_end),
                time_start=s.time_start,
                time_end=s.time_end,
            )
            for s in self._seg_base_ranges
        ]
        self._word_doc_ranges = [
            _WordRange(
                time_start=w.time_start,
                time_end=w.time_end,
                char_start=_to_doc(w.char_start),
                char_end=_to_doc(w.char_end),
            )
            for w in self._word_base_ranges
        ]
        self._label_doc_ranges = [
            (_to_doc(ls), _to_doc(le))
            for (ls, le) in self._label_base_ranges
        ]

    def _sync_doc_ranges_from_base(self) -> None:
        """When there are no edits, doc ranges == base ranges."""
        self._seg_doc_ranges = list(self._seg_base_ranges)
        self._word_doc_ranges = list(self._word_base_ranges)
        self._label_doc_ranges = list(self._label_base_ranges)

    # ======================================================================
    # Internal — animation
    # ======================================================================

    def _anim_tick(self) -> None:
        """16 ms timer callback: lerp the painted position toward the target.

        Before moving, the tick checks whether the scroll position changed
        since the last frame.  When it has, we re-resolve the target word's
        viewport position and *snap* the painted position to it — both
        ``_target_*`` and ``_paint_*``.  Without the snap the lerp would
        animate the tracer across the screen from its old pre-scroll
        coordinates, which (especially during fast scrolling) makes it look
        like the tracer is disappearing or chasing the user.

        We also recompute the target every tick even when the scroll
        didn't change, so layout reflows (font load, container resize,
        edits applied mid-playback) can't strand the tracer at a stale
        viewport position.
        """
        if not self._anim_has_target:
            return

        # Detect scroll movement since the previous tick.
        vbar_y = self.verticalScrollBar().value()
        hbar_x = self.horizontalScrollBar().value()
        scrolled = (
            vbar_y != self._last_scroll_y
            or hbar_x != self._last_scroll_x
        )
        self._last_scroll_y = vbar_y
        self._last_scroll_x = hbar_x

        # Re-resolve the target each frame; the current word's viewport
        # position is the source of truth, the cached _target_* is just a
        # convenience.  If the word can no longer be located, leave the
        # previous values in place rather than zeroing them out — the
        # overlay's own visibility check will skip drawing if needed.
        center = self._compute_wave_target()
        if center is not None:
            new_tx, new_ty = center
            if scrolled:
                # Snap both target AND painted position so we don't lerp
                # the tracer from its pre-scroll coordinates.
                self._target_x = new_tx
                self._target_y = new_ty
                self._paint_x = new_tx
                self._paint_y = new_ty
                self._overlay.update()
                return
            self._target_x = new_tx
            self._target_y = new_ty

        dx = (self._target_x - self._paint_x) * self._DAMP
        dy = (self._target_y - self._paint_y) * self._DAMP
        if abs(dx) < 0.5 and abs(dy) < 0.5:
            self._paint_x = self._target_x
            self._paint_y = self._target_y
        else:
            self._paint_x += dx
            self._paint_y += dy
        self._overlay.update()

    def _compute_wave_target(self) -> Optional[tuple[float, float]]:
        """Return the target (x, y) for the wave crest in viewport coordinates.

        Tries word-level precision first; falls back to segment interpolation.
        """
        if self._current_idx < 0 or self._current_idx >= len(self._seg_doc_ranges):
            return None

        # ── Word-level lookup ─────────────────────────────────────────────
        if self._word_doc_ranges:
            word = self._word_at_time(self._playhead_sec)
            if word is not None:
                mid = (word.char_start + word.char_end) // 2
                mid = min(mid, self.document().characterCount() - 1)
                c = QTextCursor(self.document())
                c.setPosition(mid)
                rect = self.cursorRect(c)
                return (float(rect.center().x()), float(rect.center().y()))

        # ── Segment interpolation fallback ────────────────────────────────
        seg = self._seg_doc_ranges[self._current_idx]
        if seg.char_end <= seg.char_start or seg.time_end <= seg.time_start:
            return None
        duration = seg.time_end - seg.time_start
        progress = max(0.0, min(1.0, (self._playhead_sec - seg.time_start) / duration))
        seg_len = seg.char_end - seg.char_start
        offset = max(0, min(seg_len - 1, int(progress * seg_len)))
        c = QTextCursor(self.document())
        c.setPosition(seg.char_start + offset)
        rect = self.cursorRect(c)
        return (float(rect.center().x()), float(rect.center().y()))

    # ======================================================================
    # Internal — segment / word lookups
    # ======================================================================

    def _segment_index_at(self, sec: float) -> int:
        for i, seg in enumerate(self._seg_doc_ranges):
            if seg.time_start <= sec < seg.time_end:
                return i
        return -1

    def _word_at_time(self, sec: float) -> Optional[_WordRange]:
        for word in self._word_doc_ranges:
            if word.time_start <= sec < word.time_end:
                return word
        return None

    def _current_segment(self) -> Optional[_SegRange]:
        """Return the currently active _SegRange or None."""
        if self._current_idx < 0 or self._current_idx >= len(self._seg_doc_ranges):
            return None
        return self._seg_doc_ranges[self._current_idx]

    def _apply_bg_to_range(self, seg: _SegRange, fmt: QTextCharFormat) -> None:
        c = QTextCursor(self.document())
        c.setPosition(seg.char_start)
        c.setPosition(seg.char_end, QTextCursor.MoveMode.KeepAnchor)
        c.mergeCharFormat(fmt)

    def _ensure_segment_visible(self, seg: _SegRange) -> None:
        c = QTextCursor(self.document())
        c.setPosition(seg.char_start)
        r_start = self.cursorRect(c)
        c.setPosition(max(seg.char_start, seg.char_end - 1))
        r_end = self.cursorRect(c)
        vp = self.viewport().rect()
        if r_start.bottom() < vp.top() or r_end.top() > vp.bottom():
            c.setPosition(seg.char_start)
            self.setTextCursor(c)
            self.ensureCursorVisible()

    def _reset_playback_state(self) -> None:
        self._current_idx = -1
        self._playhead_sec = 0.0
        self._anim_has_target = False

    # ======================================================================
    # Internal — search helpers
    # ======================================================================

    def _reset_search_internal(self) -> None:
        """Clear search highlights without emitting match_count_changed."""
        for stored in self._search_cursors:
            c2 = QTextCursor(stored)
            c2.mergeCharFormat(self._fmt_search_clear)
        self._search_cursors = []
        self._search_idx = -1
        self._search_query = ""

    def _highlight_active_match(self) -> None:
        """Paint the active match ACCENT, all others ACCENT_DIM."""
        for i, stored in enumerate(self._search_cursors):
            fmt = self._fmt_search_active if i == self._search_idx else self._fmt_search_dim
            c2 = QTextCursor(stored)
            c2.mergeCharFormat(fmt)

    def _scroll_to_match(self, idx: int) -> None:
        if 0 <= idx < len(self._search_cursors):
            self.setTextCursor(self._search_cursors[idx])
            self.ensureCursorVisible()

    def _is_in_label_range(self, pos: int) -> bool:
        for ls, le in self._label_doc_ranges:
            if ls <= pos < le:
                return True
        return False

    # ======================================================================
    # Internal — seek mode helpers
    # ======================================================================

    def _seg_idx_at_viewport_point(self, vp_point: QPoint) -> int:
        """Return the segment index whose char range contains *vp_point*, or -1."""
        cursor = self.cursorForPosition(vp_point)
        doc_pos = cursor.position()
        for i, seg in enumerate(self._seg_doc_ranges):
            if seg.char_start <= doc_pos < seg.char_end:
                return i
        return -1

    # ======================================================================
    # Internal — scroll handler
    # ======================================================================

    def _on_scrolled(self) -> None:
        """Scrollbar moved — repaint and re-anchor the playback tracer.

        Two responsibilities:

        (a) **Seek-mode hover**: just schedule a repaint.  The hover
            rect is resolved entirely inside ``_paint_seek_hover`` from
            the live ``QCursor.pos()`` at paint time, so we don't need
            to (and intentionally don't) snapshot any state here.
            Doing the ``cursorForPosition`` lookup in this slot used
            to be tempting, but it splits the
            ``cursorForPosition`` → ``cursorRect`` round-trip across
            two event-loop turns: the layout state seen at *scroll*
            time can differ from the layout state seen at *paint*
            time, leaving the highlight on the row above or below the
            cursor.  Letting paint do both halves of the round-trip
            fixes that completely.

        (b) **Playback tracer**: re-anchor ``_target_x/y`` /
            ``_paint_x/y`` to the current word's new viewport coords
            so the tracer follows the scroll without waiting for the
            next anim tick.  ``scrollContentsBy`` already does this
            for scroll deltas; this slot covers paths that bypass
            ``scrollContentsBy`` — programmatic ``setValue``,
            ``ensureCursorVisible``, layout reflows.
        """
        if self._anim_has_target:
            center = self._compute_wave_target()
            if center is not None:
                self._target_x, self._target_y = center
                self._paint_x, self._paint_y = center
                # Keep the scroll-baseline used by _anim_tick in sync
                # so the next tick doesn't double-treat this as a
                # fresh scroll and snap again.
                self._last_scroll_y = self.verticalScrollBar().value()
                self._last_scroll_x = self.horizontalScrollBar().value()

        self._overlay.update()

    # ======================================================================
    # Qt event overrides
    # ======================================================================

    def resizeEvent(self, event: QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._overlay.resize(self.viewport().size())
        self._overlay.update()

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # type: ignore[override]
        super().scrollContentsBy(dx, dy)
        # Snap the wave tracer to its recomputed viewport position so it stays
        # anchored to the current word even when the user manually scrolls
        # during playback.  Without this, _paint_x/_paint_y would remain at
        # the pre-scroll viewport coordinates until the next position_changed
        # tick (~50 ms later), making the tracer appear to drift or vanish.
        if self._anim_has_target:
            center = self._compute_wave_target()
            if center is not None:
                self._target_x, self._target_y = center
                self._paint_x, self._paint_y = center
        self._overlay.update()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        """Ctrl/Cmd+S while editable → emit edited_text."""
        save_seq = QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_S)
        if QKeySequence(event.keyCombination()) == save_seq:
            if not self.isReadOnly():
                self.edited_text.emit(self.toPlainText())
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._seek_mode:
            # Mouse events on a QAbstractScrollArea (which QTextEdit is)
            # are delivered with ``event.position()`` already in
            # *viewport* coordinates — Qt's scroll-area event filter
            # forwards them as-is from the viewport widget.  The
            # previous code piped this through
            # ``viewport().mapFrom(self, ...)`` which then subtracted
            # the QTextEdit's border + padding offset (~17 px), shifting
            # the resolved doc position diagonally up-and-left from the
            # actual cursor — that's the "way off of the mouse" report.
            vp_pt = event.position().toPoint()
            new_seg_idx = self._seg_idx_at_viewport_point(vp_pt)
            new_doc_pos = self.cursorForPosition(vp_pt).position()
            if (new_seg_idx != self._seek_hover_seg_idx
                    or new_doc_pos != self._seek_hover_doc_pos):
                self._seek_hover_seg_idx = new_seg_idx
                self._seek_hover_doc_pos = new_doc_pos
                self._overlay.update()
            return
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if self._seek_mode:
            if event.button() == Qt.MouseButton.LeftButton:
                # Same coordinate fix as mouseMoveEvent — event.position()
                # is already in viewport coords for QAbstractScrollArea
                # mouse events, so no re-mapping is needed.
                vp_pt = event.position().toPoint()
                idx = self._seg_idx_at_viewport_point(vp_pt)
                if 0 <= idx < len(self._seg_doc_ranges):
                    ms = int(self._seg_doc_ranges[idx].time_start * 1000)
                    self.seek_requested.emit(ms)
            return  # do NOT propagate — audio must NOT auto-play on seek click
        super().mousePressEvent(event)

    # ======================================================================
    # Internal — misc
    # ======================================================================

    def _scroll_to_bottom(self) -> None:
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_double_click(self, event) -> None:
        """Enter edit mode on double-click."""
        self.setReadOnly(False)
        QTextEdit.mouseDoubleClickEvent(self, event)


# ===========================================================================
# __main__ demo harness
# ===========================================================================

if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
    from PySide6.QtCore import QTimer as _QTimer

    # ── Fake segment data with word-level timestamps ─────────────────────
    DEMO_SEGMENTS: list[dict] = [
        {
            "start": 0.0,
            "end": 6.0,
            "text": " Hello world this is a demonstration of the transcript view.",
            "speaker": "SPEAKER_00",
            "words": [
                {"start": 0.10, "end": 0.50, "text": " Hello"},
                {"start": 0.60, "end": 1.00, "text": " world"},
                {"start": 1.10, "end": 1.35, "text": " this"},
                {"start": 1.40, "end": 1.55, "text": " is"},
                {"start": 1.60, "end": 1.75, "text": " a"},
                {"start": 1.80, "end": 2.50, "text": " demonstration"},
                {"start": 2.60, "end": 2.80, "text": " of"},
                {"start": 2.90, "end": 3.05, "text": " the"},
                {"start": 3.10, "end": 3.60, "text": " transcript"},
                {"start": 3.70, "end": 4.10, "text": " view."},
            ],
        },
        {
            "start": 6.5,
            "end": 14.0,
            "text": " We support word-level highlights, search, inline edits, and click-to-seek.",
            "speaker": "SPEAKER_01",
            "words": [
                {"start": 6.60, "end": 6.70, "text": " We"},
                {"start": 6.80, "end": 7.10, "text": " support"},
                {"start": 7.20, "end": 7.50, "text": " word-level"},
                {"start": 7.60, "end": 8.00, "text": " highlights,"},
                {"start": 8.10, "end": 8.40, "text": " search,"},
                {"start": 8.50, "end": 8.80, "text": " inline"},
                {"start": 8.90, "end": 9.20, "text": " edits,"},
                {"start": 9.30, "end": 9.50, "text": " and"},
                {"start": 9.60, "end": 10.20, "text": " click-to-seek."},
            ],
        },
        {
            "start": 14.5,
            "end": 20.0,
            "text": " Neon orange additions appear inline without modifying the source file.",
            "speaker": "SPEAKER_00",
            # No words array — tests segment-level interpolation fallback.
        },
    ]

    DEMO_EDITS: list[dict] = [
        # Strikeout on "world" in segment 0 (approx chars 13–18 in base doc).
        # Exact positions depend on speaker label; this demos the round-trip.
        {"type": "strikeout", "char_start": 24, "char_end": 30},
        # Addition after "Hello" (approx position 18 in base doc).
        {"type": "addition", "anchor_char": 18, "text": " [REDACTED]"},
    ]

    app = QApplication(sys.argv)
    app.setStyleSheet(
        f"""
        QWidget {{
            background-color: {palette.BG_DEEP};
            color: {palette.TEXT};
            font-family: 'Inter', sans-serif;
            font-size: 13px;
        }}
        #TranscriptView {{
            background-color: {palette.BG_SURFACE};
            font-family: 'JetBrains Mono', 'Cascadia Mono', monospace;
            font-size: 13px;
            border: 1px solid {palette.BORDER};
            border-radius: 0;
        }}
        QPushButton {{
            background-color: {palette.BG_ELEVATED};
            color: {palette.TEXT};
            border: 1px solid {palette.BORDER};
            border-radius: 0;
            padding: 5px 12px;
        }}
        QPushButton:hover {{
            border-color: {palette.ACCENT};
        }}
        QLabel {{
            color: {palette.TEXT_DIM};
            font-size: 11px;
            padding: 2px 6px;
        }}
        """
    )

    win = QMainWindow()
    win.setWindowTitle("TranscriptView — W2-B Demo Harness")
    win.resize(900, 640)

    root = QWidget()
    vlay = QVBoxLayout(root)
    vlay.setContentsMargins(16, 16, 16, 16)
    vlay.setSpacing(8)

    # ── Status label ─────────────────────────────────────────────────────
    status_label = QLabel("Playhead: 0.0 s | matches: —")
    vlay.addWidget(status_label)

    # ── TranscriptView ───────────────────────────────────────────────────
    tv = TranscriptView()
    tv.setMinimumHeight(320)
    vlay.addWidget(tv)

    # ── Controls ─────────────────────────────────────────────────────────
    controls = QWidget()
    hlay = QHBoxLayout(controls)
    hlay.setContentsMargins(0, 0, 0, 0)
    hlay.setSpacing(6)

    def make_btn(label: str) -> QPushButton:
        b = QPushButton(label)
        hlay.addWidget(b)
        return b

    btn_load = make_btn("Load Segments")
    btn_play = make_btn("Simulate Playhead")
    btn_stop = make_btn("Stop / Clear")
    btn_edits = make_btn("Apply Edits")
    btn_clear_edits = make_btn("Clear Edits")
    btn_search = make_btn("Search 'is'")
    btn_next = make_btn("Next Match")
    btn_prev = make_btn("Prev Match")
    btn_end_search = make_btn("End Search")
    btn_seek = make_btn("Seek Mode: OFF")

    hlay.addStretch()
    vlay.addWidget(controls)

    win.setCentralWidget(root)

    # ── State ─────────────────────────────────────────────────────────────
    playhead_ms: list[int] = [0]
    seek_mode_on: list[bool] = [False]
    playback_active: list[bool] = [False]

    playback_timer = _QTimer()
    playback_timer.setInterval(80)  # ~12 ticks per second, slow enough to see

    def on_load() -> None:
        tv.set_segments(DEMO_SEGMENTS)
        status_label.setText("Segments loaded — press 'Simulate Playhead'")

    def on_play() -> None:
        if not playback_active[0]:
            playhead_ms[0] = 0
            playback_active[0] = True
            playback_timer.start()
            btn_play.setText("Pause")
        else:
            playback_active[0] = False
            playback_timer.stop()
            btn_play.setText("Simulate Playhead")

    def tick_playhead() -> None:
        playhead_ms[0] += 80
        if playhead_ms[0] > 20_000:
            playhead_ms[0] = 0
        tv.set_playhead_ms(playhead_ms[0])
        status_label.setText(f"Playhead: {playhead_ms[0] / 1000:.2f} s")

    playback_timer.timeout.connect(tick_playhead)

    def on_stop() -> None:
        playback_active[0] = False
        playback_timer.stop()
        btn_play.setText("Simulate Playhead")
        tv.clear_highlight()
        status_label.setText("Stopped")

    def on_apply_edits() -> None:
        tv.set_edits(DEMO_EDITS)
        status_label.setText("Edits applied (strikeout + orange addition)")

    def on_clear_edits() -> None:
        tv.set_edits([])
        status_label.setText("Edits cleared")

    def on_search() -> None:
        tv.begin_search("is")

    def on_next() -> None:
        tv.search_next()

    def on_prev() -> None:
        tv.search_prev()

    def on_end_search() -> None:
        tv.end_search()

    def on_seek_toggle() -> None:
        seek_mode_on[0] = not seek_mode_on[0]
        tv.set_seek_mode(seek_mode_on[0])
        btn_seek.setText(f"Seek Mode: {'ON' if seek_mode_on[0] else 'OFF'}")

    tv.match_count_changed.connect(
        lambda cur, tot: status_label.setText(
            f"Match {cur} of {tot}" if tot else "No matches"
        )
    )
    tv.seek_requested.connect(
        lambda ms: status_label.setText(f"Seek requested → {ms} ms (audio not played)")
    )
    tv.edits_changed.connect(
        lambda edits: status_label.setText(f"edits_changed fired ({len(edits)} items)")
    )

    btn_load.clicked.connect(on_load)
    btn_play.clicked.connect(on_play)
    btn_stop.clicked.connect(on_stop)
    btn_edits.clicked.connect(on_apply_edits)
    btn_clear_edits.clicked.connect(on_clear_edits)
    btn_search.clicked.connect(on_search)
    btn_next.clicked.connect(on_next)
    btn_prev.clicked.connect(on_prev)
    btn_end_search.clicked.connect(on_end_search)
    btn_seek.clicked.connect(on_seek_toggle)

    # Auto-load segments on startup.
    on_load()

    win.show()
    sys.exit(app.exec())

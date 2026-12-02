"""QThread wrapper around WhisperService so the UI never blocks.

Signals
-------
started_()
    Emitted just before transcription begins (after model load).
    Named ``started_`` to avoid shadowing ``QThread.started``.

segment(dict)
    One Whisper segment dict: {id, start, end, text, tokens, …}.
    When word_timestamps is on (always the case in this worker), each dict
    also contains a ``"words"`` key: ``[{"start": float, "end": float,
    "text": str}, …]``.  When diarisation ran successfully, a ``"speaker"``
    key (e.g. ``"SPEAKER_00"``) is also present.
    Emitted for every segment after the full transcription returns, in order.
    (Whisper is not streaming — we replay segments post-hoc.)

progress(int, int)
    ``(done_seconds, total_seconds)`` derived from ``segment["end"]``
    and the WAV duration probed before transcription starts.
    Both values are int (floored). ``total_seconds`` is 0 if the
    duration could not be determined.

progress_elapsed(int)
    Seconds elapsed since transcription started.  Emitted every ~1 s
    while the blocking whisper call is running.  Wave 3 should connect this
    to a status-bar label, e.g.::

        worker.progress_elapsed.connect(self._update_elapsed_label)

    and format it as ``"TRANSCRIBING · {elapsed:02d}:{elapsed % 60:02d}"``.

finished_(dict)
    The full Whisper result dict, extended with:
      - ``word_count``         (int)   whitespace-token count of result["text"]
      - ``suggested_filename`` (str)   human-ish default entry name from path stem
      - ``duration_sec``       (float) total WAV duration (0.0 if unavailable)
    ``result["segments"]`` carries the enriched shape: each segment has a
    ``"words"`` list (per-word timing) and, when diarisation ran, a
    ``"speaker"`` string.  Wave 3 can persist this list directly as the
    ``{id}.segments.json`` sidecar without further processing.
    The worker does NOT write to disk — the integration layer owns persistence.

failed(str)
    Exception message if anything raises during run().

Usage
-----
    worker = TranscriptionWorker(path, model_size="base", language="en")
    worker.segment.connect(transcript_view.append_segment)
    worker.progress.connect(status_bar.update_progress)
    worker.progress_elapsed.connect(status_bar.update_elapsed)
    worker.finished_.connect(on_transcription_done)
    worker.failed.connect(on_error)
    worker.start()
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from tp_transcriber.services.whisper_service import whisper_service

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _compute_word_count(text: str) -> int:
    """Count whitespace-separated tokens in *text*."""
    return len(text.split()) if text.strip() else 0


def _suggest_filename(wav_path: Path) -> str:
    """Derive a human-readable default entry name from a WAV path stem.

    Examples
    --------
    ``recording_03.wav``   →  ``"Recording 03"``
    ``Q4-strategy-mtg.wav`` →  ``"Q4 Strategy Mtg"``
    ``daily standup.wav``  →  ``"Daily Standup"``
    """
    stem = wav_path.stem
    # Replace underscores and hyphens with spaces, collapse runs
    name = re.sub(r"[_\-]+", " ", stem).strip()
    # Title-case, but preserve all-caps words (e.g. "Q4")
    name = " ".join(
        word.title() if not word.isupper() else word
        for word in name.split()
    )
    return name or stem


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

class TranscriptionWorker(QThread):
    """Run whisper transcription on a background thread and stream results."""

    # ``started_`` avoids shadowing the built-in ``QThread.started`` signal.
    started_         = Signal()          # emitted just before transcription begins
    segment          = Signal(dict)      # one Whisper segment (+ words + optional speaker)
    progress         = Signal(int, int)  # (done_sec, total_sec)
    progress_elapsed = Signal(int)       # seconds elapsed since transcription started
    finished_        = Signal(dict)      # full result + word_count + suggested_filename
    failed           = Signal(str)       # exception message

    def __init__(
        self,
        path: Path,
        model_size: str = "base",
        language: Optional[str] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.path = path
        self.model_size = model_size
        self.language = language

    def run(self) -> None:  # noqa: D401 — QThread entry point
        # ── Elapsed-time ticker ─────────────────────────────────────────────
        # QTimer requires an active Qt event loop on the calling thread.
        # Because this run() method is a plain blocking call (no exec()), we
        # use a lightweight Python daemon thread instead.  PySide6 signal
        # emission is thread-safe — the delivery is automatically queued to
        # the connected slot's thread.
        _stop_ticker = threading.Event()
        _start_mono = time.monotonic()

        def _ticker_body() -> None:
            while not _stop_ticker.wait(1.0):
                elapsed = int(time.monotonic() - _start_mono)
                self.progress_elapsed.emit(elapsed)

        _ticker = threading.Thread(
            target=_ticker_body,
            daemon=True,
            name="tp-elapsed-ticker",
        )

        try:
            # ── 1. Probe duration before we touch whisper ───────────────────
            # _wav_duration is a stable private helper in audio_scanner.
            # Coordinate with the audio_scanner agent if you'd rather promote
            # it to public (e.g. rename to wav_duration).
            from tp_transcriber.services.audio_scanner import _wav_duration  # type: ignore

            try:
                total_sec = int(_wav_duration(self.path))
            except Exception:
                total_sec = 0

            # ── 2. Signal that work is starting ────────────────────────────
            self.started_.emit()

            # ── 3. Start the elapsed ticker, then run transcription ─────────
            _ticker.start()

            result = whisper_service.transcribe(
                self.path,
                size=self.model_size,
                language=self.language,
                word_timestamps=True,  # always on; Wave 2-B needs word-level timing
            )

            # ── 4. Optional diarisation ─────────────────────────────────────
            # Runs only when the user has enabled diarisation in settings AND
            # pyannote.audio + an HF token are available.  Any failure is
            # caught and logged; the segments are returned unchanged on error.
            try:
                from tp_transcriber.settings import current_settings  # type: ignore
                s = current_settings()
                if getattr(s, "enable_diarisation", False):
                    from tp_transcriber.services.diarisation import (
                        diarisation_service,
                    )
                    if diarisation_service.is_available():
                        result["segments"] = diarisation_service.diarise(
                            self.path, result["segments"]
                        )
            except Exception as exc:  # noqa: BLE001
                log.warning("Diarisation step skipped: %s", exc)

            # ── 5. Replay segments, emitting progress ───────────────────────
            for seg in result.get("segments", []):
                seg_dict = dict(seg)            # ensure plain dict, not whisper obj
                self.segment.emit(seg_dict)
                done_sec = int(seg_dict.get("end", 0))
                self.progress.emit(done_sec, total_sec)

            # ── 6. Emit enriched payload ────────────────────────────────────
            # result["segments"] already carries word-level timing ("words" key
            # per segment) and, when diarisation ran, "speaker" keys.  Wave 3
            # can persist this list directly as {id}.segments.json without
            # further processing.
            full_text: str = result.get("text", "")
            payload: dict = {
                **result,
                "word_count": _compute_word_count(full_text),
                "suggested_filename": _suggest_filename(self.path),
                "duration_sec": float(total_sec),
            }
            self.finished_.emit(payload)

        except Exception as exc:  # noqa: BLE001 — surface everything to UI
            self.failed.emit(str(exc))
        finally:
            # Always stop the ticker, even on exception, so the thread doesn't
            # linger after the worker finishes.
            _stop_ticker.set()
            _ticker.join(timeout=2.0)

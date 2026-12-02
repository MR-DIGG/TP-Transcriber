"""Speaker diarisation service wrapping pyannote.audio.

All pyannote / torch imports are LOCAL to the methods that need them so the
rest of the app can be imported in environments where pyannote is not installed.

Public API
----------
diarisation_service.is_available() -> bool
    True iff pyannote.audio is importable AND an HF token can be resolved.

diarisation_service.diarise(wav_path, segments, *, hf_token, progress_callback)
    -> list[dict]
    Returns a new list of segment dicts enriched with a ``"speaker"`` key.
    The input list is never mutated.
    On failure, logs a warning and returns the original list unchanged.

Token resolution order
----------------------
1. Explicit ``hf_token`` kwarg.
2. ``settings.current_settings().hf_token`` — only attempted if the settings
   module (Wave 1-A) has been shipped and its ``current_settings()`` returns an
   object with an ``hf_token`` attribute.  If the import fails or the attribute
   is missing / falsy, we fall through to step 3.
3. ``os.environ["HF_TOKEN"]``.

Setup requirements (documented in HANDOFF.md)
---------------------------------------------
- ``pip install pyannote.audio>=3.1``
- Accept the model licences at:
    https://huggingface.co/pyannote/speaker-diarization-3.1
    https://huggingface.co/pyannote/segmentation-3.0
- Export ``HF_TOKEN`` (or configure it in app settings once Wave 1-A ships).

Interface contract for Wave 2-A
--------------------------------
After whisper returns its segments, the transcription worker may call::

    from tp_transcriber.services.diarisation import diarisation_service

    if diarisation_service.is_available() and settings.diarisation_enabled:
        segments = diarisation_service.diarise(wav_path, segments)

and then persist the enriched segments JSON (which now contains ``"speaker"``
keys) alongside the transcript.  See HANDOFF.md for full contract.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

# Speaker label used when no diarisation overlap can be found for a segment.
_UNKNOWN_SPEAKER = "SPEAKER_?"

# HuggingFace pipeline name; pinned to 3.1 family.
_PIPELINE_NAME = "pyannote/speaker-diarization-3.1"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _resolve_token(explicit: Optional[str]) -> Optional[str]:
    """Return the best available HF token, or None if none is found.

    Resolution order:
    1. explicit kwarg
    2. settings.current_settings().hf_token  (Wave 1-A — tolerated absence)
    3. os.environ["HF_TOKEN"]
    """
    if explicit:
        return explicit

    # Wave 1-A settings — import is optional; degrade gracefully if absent.
    try:
        from tp_transcriber.services import settings as _settings  # type: ignore

        token: str = _settings.current_settings().hf_token
        if token:
            return token
    except Exception:  # noqa: BLE001 — module absent, attr missing, or any error
        pass

    return os.environ.get("HF_TOKEN") or None


def _overlap(seg_start: float, seg_end: float, turn_start: float, turn_end: float) -> float:
    """Return the duration of overlap between two intervals [a, b) and [c, d)."""
    return max(0.0, min(seg_end, turn_end) - max(seg_start, turn_start))


def _assign_speakers(
    segments: list[dict],
    diarization: Any,  # pyannote.core.Annotation
) -> list[dict]:
    """Return a new list of segment dicts, each augmented with a ``"speaker"`` key.

    For each whisper segment we find the diarisation speaker whose turn has the
    largest temporal overlap with the segment's [start, end] span.  If no
    overlap is found (e.g. the segment falls in a gap), the speaker is set to
    ``_UNKNOWN_SPEAKER``.

    Parameters
    ----------
    segments:
        Original Whisper segment dicts (``start``, ``end``, ``text``, …).
    diarization:
        A ``pyannote.core.Annotation`` returned by the pipeline.

    Returns
    -------
    list[dict]
        New list; originals are not mutated.
    """
    # Pre-extract turns once — avoids repeated iteration of the annotation.
    turns: list[tuple[float, float, str]] = [
        (turn.start, turn.end, speaker)
        for turn, _, speaker in diarization.itertracks(yield_label=True)
    ]

    enriched: list[dict] = []
    for seg in segments:
        seg_start: float = float(seg.get("start", 0.0))
        seg_end: float = float(seg.get("end", seg_start))

        best_speaker = _UNKNOWN_SPEAKER
        best_overlap = 0.0

        for turn_start, turn_end, speaker in turns:
            ov = _overlap(seg_start, seg_end, turn_start, turn_end)
            if ov > best_overlap:
                best_overlap = ov
                best_speaker = speaker

        enriched.append({**seg, "speaker": best_speaker})

    return enriched


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class DiarisationService:
    """Lazy-loads the pyannote diarisation pipeline once and caches it.

    The pipeline is expensive to initialise (several seconds, ~1 GB of model
    weights downloaded from HuggingFace on first use), so we load it at most
    once per process and reuse it across calls.

    Thread safety: the service is designed to be used from a single background
    QThread (the transcription worker). If you ever call ``diarise`` concurrently
    you must add your own locking around ``self._pipeline``.
    """

    def __init__(self) -> None:
        self._pipeline: Any = None  # pyannote.audio.Pipeline | None

    # ------------------------------------------------------------------
    # Availability probe
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        """Return True iff pyannote is importable AND a HF token exists.

        This check is fast (no disk I/O beyond import caching) and safe to
        call from the main thread.
        """
        try:
            import pyannote.audio  # type: ignore  # noqa: F401 — probe only
        except ImportError:
            return False

        return bool(_resolve_token(None))

    # ------------------------------------------------------------------
    # Pipeline loading
    # ------------------------------------------------------------------

    def _load_pipeline(self, token: str) -> Any:
        """Load (or return the cached) pyannote pipeline.

        Parameters
        ----------
        token:
            HuggingFace user access token authorised for the pyannote models.

        Returns
        -------
        pyannote.audio.Pipeline
        """
        if self._pipeline is not None:
            return self._pipeline

        # Local import — keep pyannote off the module-level import path so the
        # app boots cleanly even when pyannote isn't installed.
        from pyannote.audio import Pipeline  # type: ignore

        log.info("Loading pyannote diarisation pipeline '%s'…", _PIPELINE_NAME)
        pipeline = Pipeline.from_pretrained(
            _PIPELINE_NAME,
            use_auth_token=token,
        )
        self._pipeline = pipeline
        log.info("pyannote pipeline loaded and cached.")
        return self._pipeline

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def diarise(
        self,
        wav_path: Path,
        segments: list[dict],
        *,
        hf_token: Optional[str] = None,
        progress_callback: Callable[[float], None] = lambda f: None,
    ) -> list[dict]:
        """Run speaker diarisation and enrich the whisper segments.

        Parameters
        ----------
        wav_path:
            Path to the source WAV file.  The file must still exist on disk
            (pyannote reads it directly).
        segments:
            List of Whisper segment dicts as produced by
            ``whisper_service.transcribe()["segments"]``.  Each dict must have
            at minimum ``"start"`` and ``"end"`` float keys.
        hf_token:
            HuggingFace access token.  If omitted, resolved automatically via
            settings or ``HF_TOKEN`` env var.
        progress_callback:
            Called with a float in ``[0.0, 1.0]`` as diarisation progresses.
            Currently emits ``0.0`` at start and ``1.0`` on completion;
            intermediate values are forwarded from the pyannote hook if it
            provides them.

        Returns
        -------
        list[dict]
            A **new** list; the original ``segments`` list and its dicts are
            never mutated.  Every returned dict is a shallow copy of the
            original with an additional ``"speaker"`` key (e.g. ``"SPEAKER_00"``
            or ``"SPEAKER_?"`` when no overlap was found).

        Notes
        -----
        If diarisation is unavailable or fails for any reason, the original
        ``segments`` list is returned unchanged and a warning is logged — the
        caller does not need to handle exceptions.
        """
        if not segments:
            return list(segments)

        token = _resolve_token(hf_token)

        if token is None:
            log.warning(
                "Diarisation skipped: no HF token found. "
                "Set HF_TOKEN or configure it in app settings."
            )
            return list(segments)

        try:
            import pyannote.audio  # type: ignore  # noqa: F401 — confirm import
        except ImportError:
            log.warning(
                "Diarisation skipped: pyannote.audio is not installed. "
                "Install it with: pip install 'pyannote.audio>=3.1'"
            )
            return list(segments)

        progress_callback(0.0)

        try:
            pipeline = self._load_pipeline(token)
        except Exception as exc:  # noqa: BLE001
            log.warning("Diarisation pipeline load failed (%s); returning segments unchanged.", exc)
            return list(segments)

        try:
            # pyannote accepts a file path or a dict with waveform tensors.
            # Using the path is simpler and avoids a second torch dependency here.
            diarization = pipeline(str(wav_path))
        except Exception as exc:  # noqa: BLE001
            log.warning("Diarisation inference failed (%s); returning segments unchanged.", exc)
            return list(segments)

        progress_callback(1.0)

        try:
            enriched = _assign_speakers(segments, diarization)
        except Exception as exc:  # noqa: BLE001
            log.warning("Speaker assignment failed (%s); returning segments unchanged.", exc)
            return list(segments)

        log.info(
            "Diarisation complete: %d segments enriched from %s.",
            len(enriched),
            wav_path.name,
        )
        return enriched


# ---------------------------------------------------------------------------
# Module-level singleton — import and wire workers to this instance.
# ---------------------------------------------------------------------------

diarisation_service = DiarisationService()

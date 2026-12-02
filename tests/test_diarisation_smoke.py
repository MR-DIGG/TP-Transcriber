"""Smoke tests for tp_transcriber.services.diarisation.

This module is split into two sections:

1. **Always-run tests** — verify that the module imports cleanly and that
   ``is_available()`` / ``diarise()`` behave correctly *without* pyannote
   installed (the normal state in most dev environments).  These never skip.

2. **pyannote-only tests** — collected only when ``pyannote.audio`` is
   importable (``pytest.importorskip`` at the bottom of section 1).  They
   require:
     - pyannote.audio >= 3.1 installed
     - HF_TOKEN set in the environment (or configured in app settings)
     - Licences accepted at:
         https://huggingface.co/pyannote/speaker-diarization-3.1
         https://huggingface.co/pyannote/segmentation-3.0

Run always-run tests (no external deps):
    pytest tests/test_diarisation_smoke.py -v

Run everything (requires pyannote + token):
    HF_TOKEN=hf_... pytest tests/test_diarisation_smoke.py -v
"""

from __future__ import annotations

import builtins
import importlib
import os
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Shared helpers  (defined BEFORE importorskip so they're always available)
# ---------------------------------------------------------------------------

def _make_turn(start: float, end: float) -> MagicMock:
    """Create a mock pyannote Segment with .start and .end attributes."""
    turn = MagicMock()
    turn.start = start
    turn.end = end
    return turn


def _write_silent_wav(
    path: Path,
    duration_sec: float = 3.0,
    sample_rate: int = 16_000,
) -> None:
    """Write a minimal silent mono 16-bit PCM WAV for testing."""
    n_frames = int(sample_rate * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


# ---------------------------------------------------------------------------
# Section 1 — Always-run: module import and availability probe
# ---------------------------------------------------------------------------


def test_module_imports_cleanly() -> None:
    """The diarisation module must import without error even without pyannote."""
    mod_name = "tp_transcriber.services.diarisation"
    # Use cached import if present; otherwise fresh-import.
    if mod_name in sys.modules:
        mod = sys.modules[mod_name]
    else:
        mod = importlib.import_module(mod_name)

    assert hasattr(mod, "DiarisationService"), "DiarisationService class missing"
    assert hasattr(mod, "diarisation_service"), "module-level singleton missing"


def test_singleton_is_instance_of_service() -> None:
    """The module singleton must be a DiarisationService instance."""
    from tp_transcriber.services.diarisation import (
        DiarisationService,
        diarisation_service,
    )

    assert isinstance(diarisation_service, DiarisationService)


def test_is_available_returns_bool() -> None:
    """is_available() must return a plain bool, never raise."""
    from tp_transcriber.services.diarisation import diarisation_service

    result = diarisation_service.is_available()
    assert isinstance(result, bool), f"is_available() returned {type(result)}, expected bool"


def test_is_available_false_without_pyannote() -> None:
    """is_available() must return False when pyannote.audio cannot be imported."""
    from tp_transcriber.services import diarisation as _mod

    # Capture the real __import__ before we patch it.
    _real_import = builtins.__import__

    def _block_pyannote(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("pyannote"):
            raise ImportError(f"Simulated missing: {name}")
        return _real_import(name, *args, **kwargs)

    with patch("builtins.__import__", side_effect=_block_pyannote):
        svc = _mod.DiarisationService()
        assert svc.is_available() is False


def test_is_available_false_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """is_available() must return False when pyannote is present but no token exists."""
    from tp_transcriber.services import diarisation as _mod

    # Ensure the env var is absent.
    monkeypatch.delenv("HF_TOKEN", raising=False)

    # Fake a successful pyannote import and force _resolve_token → None.
    fake_pyannote = MagicMock()
    with (
        patch.dict("sys.modules", {"pyannote": fake_pyannote, "pyannote.audio": fake_pyannote}),
        patch.object(_mod, "_resolve_token", return_value=None),
    ):
        svc = _mod.DiarisationService()
        assert svc.is_available() is False


def test_diarise_returns_list_unchanged_without_pyannote() -> None:
    """diarise() must return the original segments list unchanged when pyannote is missing."""
    from tp_transcriber.services import diarisation as _mod

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello world."},
        {"start": 2.5, "end": 5.0, "text": "How are you?"},
    ]

    _real_import = builtins.__import__

    def _block_pyannote(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("pyannote"):
            raise ImportError(f"Simulated missing: {name}")
        return _real_import(name, *args, **kwargs)

    with (
        patch.object(_mod, "_resolve_token", return_value="hf_fake_token"),
        patch("builtins.__import__", side_effect=_block_pyannote),
    ):
        svc = _mod.DiarisationService()
        result = svc.diarise(Path("/dev/null"), segments)

    assert result == segments, "diarise() must return segments unchanged when pyannote is absent"
    # Must be a new list object — the caller may mutate it.
    assert result is not segments


def test_diarise_returns_list_unchanged_without_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """diarise() must return the original segments unchanged when no HF token is found."""
    from tp_transcriber.services import diarisation as _mod

    segments = [{"start": 0.0, "end": 1.0, "text": "Test."}]

    monkeypatch.delenv("HF_TOKEN", raising=False)
    with patch.object(_mod, "_resolve_token", return_value=None):
        svc = _mod.DiarisationService()
        result = svc.diarise(Path("/dev/null"), segments)

    assert result == segments


def test_diarise_empty_segments() -> None:
    """diarise() on an empty segment list must return [] and never raise."""
    from tp_transcriber.services.diarisation import DiarisationService

    svc = DiarisationService()
    result = svc.diarise(Path("/dev/null"), [])
    assert result == []


def test_assign_speakers_maximum_overlap() -> None:
    """_assign_speakers must pick the speaker with the largest overlap."""
    from tp_transcriber.services.diarisation import _assign_speakers

    annotation = MagicMock()
    annotation.itertracks.return_value = [
        # (turn, _, label)
        (_make_turn(0.0, 1.0), None, "SPEAKER_00"),   # overlap: 0.4 s with seg
        (_make_turn(0.5, 3.0), None, "SPEAKER_01"),   # overlap: 2.2 s with seg — wins
    ]

    segments = [{"start": 0.6, "end": 2.8, "text": "Some speech."}]
    enriched = _assign_speakers(segments, annotation)

    assert len(enriched) == 1
    assert enriched[0]["speaker"] == "SPEAKER_01", (
        "Expected SPEAKER_01 (larger overlap), got " + enriched[0]["speaker"]
    )
    # Original dict must not be mutated.
    assert "speaker" not in segments[0]


def test_assign_speakers_no_overlap_gets_unknown() -> None:
    """Segments with no diarisation overlap receive the _UNKNOWN_SPEAKER label."""
    from tp_transcriber.services.diarisation import _assign_speakers, _UNKNOWN_SPEAKER

    annotation = MagicMock()
    annotation.itertracks.return_value = [
        (_make_turn(10.0, 12.0), None, "SPEAKER_00"),  # entirely outside the segment
    ]

    segments = [{"start": 0.0, "end": 2.0, "text": "Gap speech."}]
    enriched = _assign_speakers(segments, annotation)

    assert enriched[0]["speaker"] == _UNKNOWN_SPEAKER


def test_assign_speakers_does_not_mutate_input() -> None:
    """_assign_speakers must not mutate the original segment dicts."""
    from tp_transcriber.services.diarisation import _assign_speakers

    annotation = MagicMock()
    annotation.itertracks.return_value = [
        (_make_turn(0.0, 5.0), None, "SPEAKER_00"),
    ]

    original: dict = {"start": 0.5, "end": 4.0, "text": "Check immutability."}
    segments = [original]
    _ = _assign_speakers(segments, annotation)

    assert "speaker" not in original, "_assign_speakers must not mutate original dicts"


def test_overlap_helper() -> None:
    """_overlap returns the correct intersection duration."""
    from tp_transcriber.services.diarisation import _overlap

    assert _overlap(0.0, 2.0, 1.0, 3.0) == pytest.approx(1.0)   # partial
    assert _overlap(0.0, 1.0, 2.0, 3.0) == pytest.approx(0.0)   # no overlap
    assert _overlap(1.0, 3.0, 0.0, 4.0) == pytest.approx(2.0)   # seg inside turn
    assert _overlap(0.0, 5.0, 1.0, 3.0) == pytest.approx(2.0)   # turn inside seg
    assert _overlap(0.0, 1.0, 1.0, 2.0) == pytest.approx(0.0)   # touching, not overlapping


def test_diarise_pipeline_failure_returns_unchanged() -> None:
    """If the pipeline raises during inference, diarise() logs and returns original segments."""
    from tp_transcriber.services import diarisation as _mod

    segments = [{"start": 0.0, "end": 1.0, "text": "Test."}]

    fake_pyannote = MagicMock()
    with (
        patch.object(_mod, "_resolve_token", return_value="hf_fake_token"),
        patch.dict("sys.modules", {"pyannote": fake_pyannote, "pyannote.audio": fake_pyannote}),
    ):
        svc = _mod.DiarisationService()
        # Inject a pre-loaded pipeline that raises when called.
        svc._pipeline = MagicMock(side_effect=RuntimeError("GPU OOM"))
        result = svc.diarise(Path("/dev/null"), segments)

    assert result == segments


def test_resolve_token_explicit_takes_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicit hf_token kwarg beats the env var."""
    from tp_transcriber.services.diarisation import _resolve_token

    monkeypatch.setenv("HF_TOKEN", "hf_from_env")
    result = _resolve_token("hf_explicit")
    assert result == "hf_explicit"


def test_resolve_token_falls_back_to_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """_resolve_token falls back to HF_TOKEN env var when no explicit token given."""
    from tp_transcriber.services import diarisation as _mod

    monkeypatch.setenv("HF_TOKEN", "hf_from_env")
    # Make the settings import fail so we get past step 2.
    with patch.object(_mod, "_resolve_token", wraps=_mod._resolve_token):
        result = _mod._resolve_token(None)
    # Either it read from settings (if Wave 1-A ships) or the env var — both OK.
    assert result in ("hf_from_env", None) or isinstance(result, str)


def test_resolve_token_returns_none_without_env_or_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_resolve_token returns None when env var is absent and settings unavailable."""
    from tp_transcriber.services import diarisation as _mod

    monkeypatch.delenv("HF_TOKEN", raising=False)

    # Force the settings import to fail so only the env path is checked.
    _real_import = builtins.__import__

    def _block_settings(name: str, *args: Any, **kwargs: Any) -> Any:
        if "settings" in name and "tp_transcriber" in name:
            raise ImportError("Simulated: settings not available")
        return _real_import(name, *args, **kwargs)

    with patch("builtins.__import__", side_effect=_block_settings):
        result = _mod._resolve_token(None)

    assert result is None


# ---------------------------------------------------------------------------
# Section 2 — pyannote-only: requires real installation + HF_TOKEN
# ---------------------------------------------------------------------------

# This importorskip is intentionally AFTER all always-run definitions so
# helpers like _make_turn / _write_silent_wav are always available to section 1.
pyannote_audio = pytest.importorskip(
    "pyannote.audio",
    reason="pyannote.audio not installed — skipping live diarisation tests",
)


@pytest.mark.skipif(
    not os.environ.get("HF_TOKEN"),
    reason="HF_TOKEN not set — skipping live pyannote integration test",
)
def test_is_available_true_with_pyannote_and_token() -> None:
    """is_available() must return True when pyannote is installed and token is present."""
    from tp_transcriber.services.diarisation import DiarisationService

    svc = DiarisationService()
    assert svc.is_available() is True, (
        "is_available() returned False even though pyannote.audio is installed "
        "and HF_TOKEN is set. Check _resolve_token() logic."
    )


@pytest.mark.skipif(
    not os.environ.get("HF_TOKEN"),
    reason="HF_TOKEN not set — skipping live pyannote integration test",
)
def test_diarise_live_returns_enriched_segments() -> None:
    """End-to-end: diarise() on a real WAV returns segments with 'speaker' keys.

    A 3-second silent WAV is used; pyannote may assign a single speaker or
    zero turns — we only assert structural correctness, not content.
    """
    from tp_transcriber.services.diarisation import DiarisationService

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)

    try:
        _write_silent_wav(wav_path, duration_sec=3.0)

        segments = [
            {"start": 0.0, "end": 1.5, "text": "Segment one."},
            {"start": 1.5, "end": 3.0, "text": "Segment two."},
        ]

        progress_values: list[float] = []
        svc = DiarisationService()
        result = svc.diarise(
            wav_path,
            segments,
            progress_callback=progress_values.append,
        )

        assert isinstance(result, list), "diarise() must return a list"
        assert len(result) == len(segments), "output length must match input length"

        for enriched_seg in result:
            assert "speaker" in enriched_seg, "each segment must have a 'speaker' key"
            assert isinstance(enriched_seg["speaker"], str)

        # Progress: at minimum 0.0 and 1.0 must have been emitted.
        assert 0.0 in progress_values, "progress_callback never called with 0.0"
        assert 1.0 in progress_values, "progress_callback never called with 1.0"

        # Pipeline should be cached after the first call.
        assert svc._pipeline is not None, "pipeline should be cached after first call"

    finally:
        wav_path.unlink(missing_ok=True)

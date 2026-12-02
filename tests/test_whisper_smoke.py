"""Smoke test: generate a 1-second silent WAV and run the tiny Whisper model.

The test is automatically skipped when ``openai-whisper`` (or its ``torch``
dependency) is not installed, so the test suite stays green in environments
that only have the core app dependencies.

Run manually once whisper is installed:

    pytest tests/test_whisper_smoke.py -v

What it proves
--------------
- WhisperService.transcribe() can be called successfully.
- The result dict has the documented ``text`` and ``segments`` keys.
- The tiny model round-trips without crashing.

Note: a 1-second silent WAV typically produces an empty ``text`` string and
zero segments — that is correct behaviour.  We only assert structure, not
content.
"""

from __future__ import annotations

import tempfile
import wave
from pathlib import Path

import pytest

# Skip the entire module if whisper (or torch) isn't available.
whisper = pytest.importorskip("whisper", reason="openai-whisper not installed")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_silent_wav(
    path: Path,
    duration_sec: float = 1.0,
    sample_rate: int = 16_000,
) -> None:
    """Write a minimal silent mono 16-bit PCM WAV file."""
    n_frames = int(sample_rate * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)          # 16-bit samples
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_whisper_tiny_returns_expected_keys() -> None:
    """WhisperService.transcribe() on a silent 1-s WAV returns the right shape."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)

    try:
        _write_silent_wav(wav_path, duration_sec=1.0)

        # Use a fresh service instance so this test is isolated.
        from tp_transcriber.services.whisper_service import WhisperService

        svc = WhisperService()
        result = svc.transcribe(wav_path, size="tiny")

        assert isinstance(result, dict), "transcribe() must return a dict"
        assert "text" in result, "result dict must contain 'text'"
        assert "segments" in result, "result dict must contain 'segments'"
        assert isinstance(result["text"], str), "'text' must be a str"
        assert isinstance(result["segments"], list), "'segments' must be a list"

    finally:
        wav_path.unlink(missing_ok=True)


def test_model_is_downloaded_tiny() -> None:
    """After ensure_loaded('tiny'), model_is_downloaded('tiny') must be True."""
    from tp_transcriber.services.whisper_service import WhisperService

    svc = WhisperService()
    svc.ensure_loaded("tiny")                   # triggers download if needed
    assert svc.model_is_downloaded("tiny"), (
        "model_is_downloaded() returned False after loading the tiny model. "
        "Check _whisper_cache_dir() logic."
    )


def test_suggest_filename_helper() -> None:
    """_suggest_filename produces clean title-cased strings."""
    from tp_transcriber.workers.transcription_worker import _suggest_filename

    assert _suggest_filename(Path("recording_03.wav")) == "Recording 03"
    assert _suggest_filename(Path("Q4-strategy.wav")) == "Q4 Strategy"
    assert _suggest_filename(Path("daily standup.wav")) == "Daily Standup"
    # Degenerate: no separators
    assert _suggest_filename(Path("recording.wav")) == "Recording"


def test_word_count_helper() -> None:
    """_compute_word_count counts whitespace-separated tokens."""
    from tp_transcriber.workers.transcription_worker import _compute_word_count

    assert _compute_word_count("") == 0
    assert _compute_word_count("   ") == 0
    assert _compute_word_count("hello world") == 2
    assert _compute_word_count("  one  two  three  ") == 3

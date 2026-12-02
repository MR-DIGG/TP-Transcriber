"""Wraps openai-whisper: model loading, caching, download progress, and transcribe.

All whisper / torch imports are LOCAL to each method so the rest of the app
can be imported in environments where those heavy packages aren't installed yet.

Public API
----------
whisper_service.model_is_downloaded(size) -> bool
whisper_service.download_model(size, progress_callback)
whisper_service.ensure_loaded(size) -> model
whisper_service.transcribe(path, size, language, word_timestamps) -> dict

Production callers should run `transcribe` inside a `TranscriptionWorker`
(QThread) so the UI stays responsive. The CLI may call it directly.
"""

from __future__ import annotations

import logging
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Cache-directory helpers
# ---------------------------------------------------------------------------

def _whisper_cache_dir() -> Path:
    """Return the directory whisper uses to cache downloaded model weights.

    Mirrors whisper's own logic:
      - Honour ``XDG_CACHE_HOME`` on all platforms (whisper/torch do the same)
      - On Windows fall back to ``%USERPROFILE%\\.cache``
      - Otherwise fall back to ``~/.cache``
    Then append the ``whisper`` subdirectory.
    """
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        base = Path(xdg)
    elif sys.platform == "win32":
        home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        base = Path(home) / ".cache"
    else:
        base = Path.home() / ".cache"
    return base / "whisper"


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

def _probe_cuda_usable() -> bool:
    """Return True only if CUDA is *actually* runnable on this machine.

    ``torch.cuda.is_available()`` is the obvious check but it returns True
    even when the installed PyTorch wheel has no kernel image for the
    locally-installed GPU — the classic case being a new Blackwell card
    (compute capability sm_120, e.g. RTX 5070 Ti) paired with a PyTorch
    build that tops out at sm_90.  In that scenario the device is *visible*
    but ``model.to('cuda')`` fails with::

        CUDA error: no kernel image is available for execution on the device

    To detect that situation before whisper crashes mid-load we run a tiny
    tensor op on CUDA — a 1-element allocation plus a fill.  Both must
    succeed; otherwise we declare CUDA unusable and the service falls back
    to CPU.  Any exception (ImportError, RuntimeError, AssertionError,
    OSError on driver init) counts as "unusable".
    """
    try:
        import torch  # type: ignore  # local — avoid hard dep at import time
    except Exception:  # noqa: BLE001
        return False

    try:
        if not torch.cuda.is_available():
            return False
        # Materialise a tiny tensor on the device — this is what flushes
        # out the "no kernel image" failure before the model load does.
        probe = torch.empty(1, device="cuda")
        probe.fill_(0)
        # Force a synchronise so any asynchronous CUDA error surfaces here
        # rather than later, inside whisper.
        torch.cuda.synchronize()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("CUDA probe failed (%s); falling back to CPU.", exc)
        return False


class WhisperService:
    """Lazy-loads the Whisper model, caches it in memory, supports swapping."""

    def __init__(self) -> None:
        self._model: Any = None
        self._loaded_size: Optional[str] = None
        self._device: Optional[str] = None  # "cuda" | "cpu" once loaded

    # ------------------------------------------------------------------
    # Forced reset
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Drop the cached model so the next ``ensure_loaded`` rebuilds it.

        Use this after a forced thread termination (e.g. the user clicked
        STOP while whisper was mid-transcription on a background worker).
        ``QThread.terminate()`` on Windows kills the thread mid-call
        without unwinding the C++ stack — that can leave the cached
        whisper model and its torch tensors in a half-initialised state,
        so the *next* call to ``model.transcribe(...)`` raises an
        otherwise-mysterious internal error.

        Reset is cheap when no model is loaded (it just clears already-
        empty fields), so callers can invoke it unconditionally after
        any forced termination.  Best-effort tensor cleanup is attempted
        on the way out but never raised — the goal is "next transcribe
        works", not "guaranteed VRAM freed".
        """
        # Best-effort: if torch is around and we had a CUDA model, clear
        # the cuda allocator cache so the next load has the GPU memory.
        try:
            if self._device == "cuda":
                import torch  # type: ignore  # local — same pattern as elsewhere

                self._model = None
                torch.cuda.empty_cache()
            else:
                self._model = None
        except Exception:  # noqa: BLE001
            self._model = None
        self._loaded_size = None
        self._device = None

    # ------------------------------------------------------------------
    # Model presence detection
    # ------------------------------------------------------------------

    def model_is_downloaded(self, size: str) -> bool:
        """Return True if the model weight file exists in the local cache.

        Uses ``whisper._MODELS`` to resolve the expected on-disk filename.
        If the whisper internal API changes, degrades gracefully to False
        rather than raising.
        """
        try:
            import whisper  # type: ignore  # local import — keep it here

            models: dict[str, str] = getattr(whisper, "_MODELS", {})
            if size not in models:
                return False
            url = models[size]
            filename = os.path.basename(url)          # e.g. "base.pt"
            cache_file = _whisper_cache_dir() / filename
            return cache_file.is_file() and cache_file.stat().st_size > 0
        except Exception:  # noqa: BLE001
            # whisper not installed, or _MODELS changed shape — degrade quietly
            return False

    # ------------------------------------------------------------------
    # Download with progress reporting
    # ------------------------------------------------------------------

    def download_model(
        self,
        size: str,
        progress_callback: Callable[[int, int], None] = lambda done, total: None,
    ) -> None:
        """Download model weights to the whisper cache directory.

        Parameters
        ----------
        size:
            Model name — one of ``tiny | base | small | medium | large``
            (and their ``.en`` variants if whisper exposes them).
        progress_callback:
            Called periodically with ``(bytes_done: int, bytes_total: int)``.
            ``bytes_total`` may be -1 if the server omits Content-Length.

        Raises
        ------
        RuntimeError
            If ``openai-whisper`` is not importable.
        ValueError
            If ``size`` is not a known model name.
        """
        try:
            import whisper  # type: ignore  # local import
        except ImportError as exc:
            raise RuntimeError(
                "openai-whisper is not installed. "
                "Install it with: pip install openai-whisper"
            ) from exc

        models: dict[str, str] = getattr(whisper, "_MODELS", {})
        if size not in models:
            available = sorted(models) if models else ["tiny", "base", "small", "medium", "large"]
            raise ValueError(
                f"Unknown model size {size!r}. "
                f"Available sizes: {available}"
            )

        url = models[size]
        filename = os.path.basename(url)
        cache_dir = _whisper_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest = cache_dir / filename

        # Already fully present — report 100% and return immediately.
        if dest.is_file() and dest.stat().st_size > 0:
            size_bytes = dest.stat().st_size
            progress_callback(size_bytes, size_bytes)
            return

        def _reporthook(block_num: int, block_size: int, total_size: int) -> None:
            done = block_num * block_size
            if total_size > 0:
                done = min(done, total_size)
            progress_callback(done, total_size)

        tmp_dest = dest.with_suffix(".download")
        try:
            urllib.request.urlretrieve(url, str(tmp_dest), reporthook=_reporthook)
            tmp_dest.rename(dest)
        except Exception:
            # Clean up any partial download so a retry starts fresh.
            if tmp_dest.exists():
                try:
                    tmp_dest.unlink()
                except OSError:
                    pass
            raise

    # ------------------------------------------------------------------
    # Model loading / in-place swapping
    # ------------------------------------------------------------------

    def ensure_loaded(self, size: str = "base") -> Any:
        """Load (or swap) the Whisper model. Returns the model instance.

        The model is cached in memory. Requesting a different ``size``
        unloads the previous instance and loads the new one in place —
        the old reference is simply dropped (GC + torch handles memory).

        Device selection
        ----------------
        We probe CUDA at load time (see ``_probe_cuda_usable``).  If the
        probe passes, the model is loaded on ``"cuda"``; otherwise on
        ``"cpu"``.  Even when the probe passes we still wrap the actual
        load in a try/except — some failure modes (e.g. running out of
        VRAM, driver hiccups, model-specific kernel gaps) only surface
        when whisper tries to materialise the full state-dict.  In that
        case we drop the half-loaded model and retry on CPU rather than
        propagating the error and breaking the UI.
        """
        import whisper  # type: ignore  # local import

        if self._model is not None and size == self._loaded_size:
            return self._model

        device = "cuda" if _probe_cuda_usable() else "cpu"
        if device == "cpu":
            log.info(
                "Loading whisper '%s' on CPU "
                "(CUDA unavailable or incompatible with this PyTorch build).",
                size,
            )
        else:
            log.info("Loading whisper '%s' on CUDA.", size)

        try:
            self._model = whisper.load_model(size, device=device)
        except Exception as exc:  # noqa: BLE001
            if device == "cuda":
                log.warning(
                    "CUDA load of whisper '%s' failed (%s); retrying on CPU.",
                    size, exc,
                )
                # Drop any half-built model reference before retrying.
                self._model = None
                self._model = whisper.load_model(size, device="cpu")
                device = "cpu"
            else:
                raise

        self._loaded_size = size
        self._device = device
        return self._model

    # ------------------------------------------------------------------
    # Transcription
    # ------------------------------------------------------------------

    def transcribe(
        self,
        path: Path,
        size: str = "base",
        language: Optional[str] = None,
        word_timestamps: bool = True,
    ) -> dict[str, Any]:
        """Run a full blocking transcription. Returns the raw Whisper result dict.

        The result always contains at minimum ``text`` (str) and
        ``segments`` (list[dict]) keys.

        When *word_timestamps* is ``True`` (the default), Whisper also
        populates a ``"words"`` key inside each segment containing a list of
        per-word timing dicts::

            [{"start": float, "end": float, "text": str}, …]

        The default is ``True`` because the waveform-highlight widget (Wave 2-B)
        requires word-level timing for smooth scrubbing.  The small inference-
        time overhead is acceptable for the improved UX.

        This is blocking — callers on the UI thread should use
        ``TranscriptionWorker`` instead.
        """
        model = self.ensure_loaded(size)
        return model.transcribe(
            str(path),
            language=language or None,
            fp16=False,
            verbose=False,
            word_timestamps=word_timestamps,
        )


# ---------------------------------------------------------------------------
# Module-level singleton — import and wire workers / CLI to this instance.
# ---------------------------------------------------------------------------

whisper_service = WhisperService()

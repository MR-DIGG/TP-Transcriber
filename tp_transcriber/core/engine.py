"""The transcription queue shared by the window and Truly.

Recordings go in a queue and are transcribed one at a time.  Anyone can
listen for changes (the window redraws, Truly sends a notice).  Nothing here
knows about Qt, so it is easy to test.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from tp_transcriber.config import FORMATS, QUALITY_MODELS
from tp_transcriber.core import formats
from tp_transcriber.core.naming import transcript_path

log = logging.getLogger(__name__)

# Rough speed on a CPU, as a share of the recording's length, before the
# first words arrive and we can measure.
_SPEED_GUESS = {"tiny": 0.06, "base": 0.12, "small": 0.35, "medium": 0.9, "large": 1.8}

_ids = itertools.count(1)


def audio_length(path: Path) -> Optional[float]:
    """Length in seconds, read from the file's header (fast, no decoding)."""
    try:
        import mutagen  # type: ignore

        f = mutagen.File(str(path))
        if f is not None and f.info and f.info.length:
            return float(f.info.length)
    except Exception:  # noqa: BLE001
        pass
    if path.suffix.lower() == ".wav":
        try:
            import wave

            with wave.open(str(path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:  # noqa: BLE001
            pass
    return None


@dataclass
class Job:
    path: Path
    quality: str = "balanced"
    language: Optional[str] = None
    fmt: str = "txt"
    folder: Optional[Path] = None      # None = next to the recording
    origin: str = "window"             # "window" or "truly"
    model: str = ""
    id: int = field(default_factory=lambda: next(_ids))
    status: str = "waiting"            # waiting | working | done | failed | stopped
    stage: str = ""                    # loading | downloading | transcribing
    duration: Optional[float] = None
    done_sec: float = 0.0
    segments: list = field(default_factory=list)
    language_found: Optional[str] = None
    output: Optional[Path] = None
    error: str = ""
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    notify: bool = False               # tell Truly when it finishes

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if not self.model:
            self.model = QUALITY_MODELS.get(self.quality, "small")
        if self.duration is None:
            self.duration = audio_length(self.path)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def fraction(self) -> float:
        if self.status == "done":
            return 1.0
        if not self.duration:
            return 0.0
        return max(0.0, min(1.0, self.done_sec / self.duration))

    def seconds_left(self) -> Optional[float]:
        """Best guess at how long until this recording is done."""
        if self.status == "waiting":
            return self.estimate_total()
        if self.status != "working" or not self.duration:
            return None
        elapsed = time.monotonic() - (self.started_at or time.monotonic())
        if self.done_sec > 5 and elapsed > 3:
            rate = elapsed / self.done_sec
            return max(0.0, (self.duration - self.done_sec) * rate)
        return max(0.0, self.estimate_total() - elapsed)

    def estimate_total(self) -> float:
        return (self.duration or 60.0) * _SPEED_GUESS.get(self.model, 0.4) + 8

    @property
    def text(self) -> str:
        return formats.plain_text(self.segments) if self.segments else ""

    @property
    def word_count(self) -> int:
        return sum(len(t.split()) for _, _, t in self.segments)


Listener = Callable[[str, Job], None]


class Engine:
    """One-at-a-time transcription queue."""

    def __init__(self, runner) -> None:
        self._runner = runner
        self._lock = threading.RLock()
        self._jobs: list[Job] = []
        self._listeners: list[Listener] = []
        self._wake = threading.Event()
        self._closing = False
        self._thread = threading.Thread(target=self._loop, daemon=True, name="tp-engine")
        self._thread.start()

    # ── listening ──────────────────────────────────────────────────────
    def listen(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def _emit(self, event: str, job: Job) -> None:
        for fn in list(self._listeners):
            try:
                fn(event, job)
            except Exception:  # noqa: BLE001
                log.exception("listener failed on %s", event)

    # ── queue ──────────────────────────────────────────────────────────
    def add(self, job: Job) -> Job:
        if job.fmt not in FORMATS:
            job.fmt = "txt"
        with self._lock:
            self._jobs.append(job)
        self._emit("queued", job)
        self._wake.set()
        return job

    def jobs(self) -> list[Job]:
        with self._lock:
            return list(self._jobs)

    def get(self, job_id: int) -> Optional[Job]:
        with self._lock:
            return next((j for j in self._jobs if j.id == job_id), None)

    def current(self) -> Optional[Job]:
        with self._lock:
            return next((j for j in self._jobs if j.status == "working"), None)

    def waiting(self) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs if j.status == "waiting"]

    def busy(self) -> bool:
        with self._lock:
            return any(j.status in ("waiting", "working") for j in self._jobs)

    def forget_finished(self) -> None:
        """Clear finished recordings from the list (their files stay)."""
        with self._lock:
            self._jobs = [j for j in self._jobs if j.status in ("waiting", "working")]

    def stop_all(self) -> int:
        """Stop the running one and drop the waiting ones.  Returns how many."""
        with self._lock:
            hit = [j for j in self._jobs if j.status in ("waiting", "working")]
            for j in hit:
                if j.status == "waiting":
                    j.status = "stopped"
                    j.finished_at = time.monotonic()
            running = any(j.status == "working" for j in hit)
        if running:
            self._runner.cancel()
        for j in hit:
            if j.status == "stopped":
                self._emit("stopped", j)
        return len(hit)

    def wait_for(self, job: Job, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if job.status in ("done", "failed", "stopped"):
                return True
            time.sleep(0.1)
        return job.status in ("done", "failed", "stopped")

    def close(self) -> None:
        self._closing = True
        self._runner.cancel()
        self._wake.set()
        try:
            self._runner.shutdown()
        except Exception:  # noqa: BLE001
            pass

    # ── the worker loop ────────────────────────────────────────────────
    def _next(self) -> Optional[Job]:
        with self._lock:
            return next((j for j in self._jobs if j.status == "waiting"), None)

    def _loop(self) -> None:
        while not self._closing:
            job = self._next()
            if job is None:
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            self._run(job)

    def _run(self, job: Job) -> None:
        with self._lock:
            if job.status != "waiting":
                return
            job.status = "working"
            job.started_at = time.monotonic()
        self._emit("started", job)

        def on_event(kind: str, *args) -> None:
            if kind == "stage":
                job.stage = args[0]
                if args[0] == "transcribing":
                    job.started_at = time.monotonic()
            elif kind == "duration":
                job.duration = args[0] or job.duration
            elif kind == "segment":
                start, end, text = args
                job.segments.append((start, end, text))
                job.done_sec = end
            self._emit(kind, job)

        try:
            outcome = self._runner.run(
                {"job": job.id, "path": str(job.path), "model": job.model,
                 "language": job.language},
                on_event,
            )
        except Exception as exc:  # noqa: BLE001
            outcome = ("failed", str(exc))

        job.finished_at = time.monotonic()
        kind = outcome[0]
        if kind == "done":
            _, segs, lang = outcome
            job.segments = [tuple(s) for s in segs]
            job.language_found = lang
            job.done_sec = job.duration or (segs[-1][1] if segs else 0.0)
            try:
                job.output = self._save(job)
                job.status = "done"
            except OSError as exc:
                job.status = "failed"
                job.error = f"the transcript couldn't be saved ({exc.strerror or exc})"
        elif kind == "stopped":
            job.status = "stopped"
        else:
            job.status = "failed"
            job.error = outcome[1]
        self._emit(job.status, job)

    def _save(self, job: Job) -> Path:
        folder = job.folder
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
        out = transcript_path(job.path, FORMATS[job.fmt], folder)
        body = formats.render(
            job.fmt, job.segments, title=job.path.stem,
            duration=job.duration, language=job.language_found,
        )
        # "x" = create only: never overwrite, even in a race.
        with open(out, "x", encoding="utf-8") as fh:
            fh.write(body)
        return out


class ProcessRunner:
    """Runs Whisper in a separate process (see worker_process.py)."""

    def __init__(self) -> None:
        self._proc = None
        self._conn = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    def _ensure(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            return
        import multiprocessing as mp

        from tp_transcriber.core import worker_process

        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=worker_process.main, args=(child,), daemon=True,
                           name="tp-whisper")
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent

    def run(self, msg: dict, on_event) -> tuple:
        with self._lock:
            self._cancel.clear()
            self._ensure()
            self._conn.send(msg)
        job = msg["job"]
        while True:
            if self._cancel.is_set():
                self._kill()
                return ("stopped",)
            try:
                ready = self._conn.poll(0.2)
            except (EOFError, OSError):
                ready = False
            if not ready:
                if not self._proc.is_alive():
                    self._kill()
                    return ("failed", "the transcriber stopped unexpectedly")
                continue
            try:
                ev = self._conn.recv()
            except (EOFError, OSError):
                self._kill()
                return ("failed", "the transcriber stopped unexpectedly")
            if ev[1] != job:
                continue
            if ev[0] == "done":
                return ("done", ev[2], ev[3])
            if ev[0] == "failed":
                return ("failed", ev[2])
            on_event(ev[0], *ev[2:])

    def cancel(self) -> None:
        self._cancel.set()

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.is_alive():
            proc.terminate()
            proc.join(5)

    def shutdown(self) -> None:
        if self._conn is not None:
            try:
                self._conn.send(None)
            except Exception:  # noqa: BLE001
                pass
        if self._proc is not None:
            self._proc.join(2)
        self._kill()

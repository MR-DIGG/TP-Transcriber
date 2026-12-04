"""The separate process that runs Whisper.

Running Whisper in its own process means Stop really stops it (the process
is ended) and the window never freezes.  The process stays alive between
recordings so the speech model only loads once.

Messages from the app (one per recording)::

    {"job": id, "path": str, "model": "small", "language": "en" | None}

Messages back::

    ("stage", job, "loading" | "downloading" | "transcribing")
    ("duration", job, seconds)
    ("segment", job, start, end, text)
    ("done", job, [(start, end, text), ...], language)
    ("failed", job, "plain-words reason")
"""

from __future__ import annotations

import io
import re
import sys
from typing import Any

_LINE = re.compile(
    r"^\[(?:(\d+):)?(\d+):(\d+(?:\.\d+)?) --> (?:(\d+):)?(\d+):(\d+(?:\.\d+)?)\]\s?(.*)$"
)


def _secs(h: str | None, m: str, s: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + float(s)


def parse_verbose_line(line: str):
    """Parse one of Whisper's ``[00:01.000 --> 00:04.500] text`` lines."""
    m = _LINE.match(line.strip())
    if not m:
        return None
    start = _secs(m.group(1), m.group(2), m.group(3))
    end = _secs(m.group(4), m.group(5), m.group(6))
    return start, end, m.group(7).strip()


class _LineCatcher(io.TextIOBase):
    """Stands in for stdout so Whisper's printed lines become live segments."""

    def __init__(self, on_line) -> None:
        self._buf = ""
        self._on_line = on_line

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._on_line(line)
        return len(s)


def friendly_error(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    low = text.lower()
    if "ffmpeg" in low and ("not found" in low or "no such file" in low):
        return "TP couldn't find its audio decoder (ffmpeg)."
    if "failed to load audio" in low or "invalid data" in low:
        return "the file seems damaged, or it has no sound TP can read"
    if "urlopen" in low or "getaddrinfo" in low or "connection" in low:
        return "the speech model needs to be downloaded once, and there was no internet"
    return text.splitlines()[-1][:300]


def main(conn) -> None:  # runs in the child process
    sys.stderr = io.StringIO()  # Whisper/torch chatter goes nowhere
    models: dict[str, Any] = {}

    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        if msg is None:
            return
        job = msg["job"]
        try:
            import whisper  # heavy, so only imported here

            from tp_transcriber.services.whisper_service import (
                _probe_cuda_usable,
                whisper_service,
            )

            size = msg["model"]
            if size not in models:
                models.clear()
                if not whisper_service.model_is_downloaded(size):
                    conn.send(("stage", job, "downloading"))
                else:
                    conn.send(("stage", job, "loading"))
                device = "cuda" if _probe_cuda_usable() else "cpu"
                try:
                    models[size] = whisper.load_model(size, device=device)
                except Exception:  # noqa: BLE001
                    if device != "cuda":
                        raise
                    models[size] = whisper.load_model(size, device="cpu")
            model = models[size]

            audio = whisper.load_audio(msg["path"])
            conn.send(("duration", job, len(audio) / 16000.0))
            conn.send(("stage", job, "transcribing"))

            def _on_line(line: str) -> None:
                seg = parse_verbose_line(line)
                if seg:
                    conn.send(("segment", job, *seg))

            old_out = sys.stdout
            sys.stdout = _LineCatcher(_on_line)
            try:
                result = model.transcribe(
                    audio,
                    language=msg.get("language") or None,
                    fp16=False,
                    verbose=True,
                )
            finally:
                sys.stdout = old_out
            segs = [
                (float(s["start"]), float(s["end"]), str(s["text"]).strip())
                for s in result.get("segments", [])
            ]
            conn.send(("done", job, segs, result.get("language")))
        except Exception as exc:  # noqa: BLE001
            conn.send(("failed", job, friendly_error(exc)))

"""TP's side of the Truly connection: a tiny web server on 127.0.0.1.

Routes (every request must carry ``X-Truly-Secret``):

    GET  /truly/v1/health              → {"ok": true}
    POST /truly/v1/actions/<command>   → {"ok", "summary", "output"} or {"ok": false, "error"}
    POST /truly/v1/quit                → {"ok": true}, then TP closes

Replies are written in plain words: Truly reads them to Ian.
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional

from tp_transcriber.config import (
    AUDIO_EXTENSIONS,
    FORMATS,
    QUALITY_MODELS,
    TRULY_NOTICE_URL,
)
from tp_transcriber.core.engine import Engine, Job

log = logging.getLogger(__name__)

INSTANT_WAIT_S = 18          # Truly allows 25 s for transcribe_file
OUTPUT_LIMIT = 15_000        # characters of transcript per reply
PART_SIZE = 15_000
TRANSCRIPT_EXTS = (".txt", ".srt", ".vtt", ".md")


def _minutes(secs: Optional[float]) -> str:
    if secs is None:
        return "a few minutes"
    if secs < 60:
        return "under a minute"
    m = math.ceil(secs / 60)
    return "about 1 minute" if m == 1 else f"about {m} minutes"


def _length(secs: Optional[float]) -> str:
    if not secs:
        return "length unknown"
    if secs < 60:
        return f"{int(round(secs))} seconds"
    m = int(round(secs / 60))
    return "1 minute" if m == 1 else f"{m} minutes"


class ActionError(Exception):
    """A problem to tell Ian about, in plain words."""


class TrulyBridge:
    """The four commands, plus notices.  Separate from HTTP so it's testable."""

    def __init__(
        self,
        engine: Engine,
        get_settings: Callable,
        model_available: Callable[[str], bool],
        notice_sender: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.engine = engine
        self.get_settings = get_settings
        self.model_available = model_available
        self.send_notice = notice_sender or self._post_notice
        engine.listen(self._on_engine)

    # ── commands ───────────────────────────────────────────────────────
    def run(self, name: str, args: dict) -> dict:
        fn = {
            "transcribe_file": self.transcribe_file,
            "read_transcript": self.read_transcript,
            "transcribe_status": self.transcribe_status,
            "stop_transcribing": self.stop_transcribing,
        }.get(name)
        if fn is None:
            return {"ok": False, "error": f"TP doesn't have a command called {name!r}."}
        try:
            return fn(args or {})
        except ActionError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            log.exception("truly command %s failed", name)
            return {"ok": False, "error": f"Something went wrong in TP: {exc}"}

    def _pick_model(self, quality: str) -> str:
        wanted = QUALITY_MODELS[quality]
        if self.model_available(wanted):
            return wanted
        # Stay offline: use a speech model that is already on the PC.
        for size in ("small", "base", "medium", "tiny", "large"):
            if self.model_available(size):
                return size
        raise ActionError(
            "No speech model is on this PC yet, and TP stays offline for Truly. "
            "Open TP and transcribe one recording to download it, then try again."
        )

    def transcribe_file(self, args: dict) -> dict:
        raw = str(args.get("file") or "").strip().strip('"')
        if not raw:
            raise ActionError("Please give the recording's full path.")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            raise ActionError(f"I need the full path to the recording, not just {raw!r}.")
        if not path.is_file():
            raise ActionError(f"There's no file at {path}.")
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            raise ActionError(
                f"{path.name} isn't a recording TP can read. It takes "
                + ", ".join(e.lstrip(".") for e in AUDIO_EXTENSIONS) + "."
            )
        s = self.get_settings()
        fmt = str(args.get("format") or s.save_format).lower().lstrip(".")
        if fmt == "text":
            fmt = "txt"
        if fmt not in FORMATS:
            raise ActionError("The format must be txt, srt, vtt or md.")
        quality = str(args.get("quality") or s.truly_quality).lower()
        if quality not in QUALITY_MODELS:
            raise ActionError("The quality must be fast, balanced or accurate.")
        language = str(args.get("language") or "").strip().lower() or s.language

        job = Job(
            path=path, quality=quality, language=language, fmt=fmt,
            folder=Path(s.save_folder) if s.save_folder else None,
            origin="truly", model=self._pick_model(quality),
        )
        ahead = len(self.engine.waiting()) + (1 if self.engine.current() else 0)
        self.engine.add(job)

        est = job.estimate_total()
        if ahead == 0 and est <= INSTANT_WAIT_S + 4:
            self.engine.wait_for(job, INSTANT_WAIT_S)
        if job.status == "done":
            return self._done_reply(job)
        if job.status == "failed":
            raise ActionError(f"Couldn't transcribe {job.name}: {job.error}.")
        if job.status == "stopped":
            raise ActionError(f"The transcription of {job.name} was stopped.")

        job.notify = True
        if ahead:
            when = f"It's number {ahead + 1} in line"
        else:
            when = f"It should take {_minutes(job.seconds_left())}"
        return {
            "ok": True,
            "summary": f"Started transcribing {job.name}",
            "output": (
                f"Started on {job.name} ({_length(job.duration)}). {when}; "
                "TP will send a notice when it's done. The transcript will be saved "
                f"as {job.path.stem}{FORMATS[fmt]} "
                + ("next to the recording." if not job.folder else f"in {job.folder}.")
            ),
        }

    def _done_reply(self, job: Job) -> dict:
        text = job.text.strip()
        more = ""
        if len(text) > OUTPUT_LIMIT:
            text = text[:OUTPUT_LIMIT].rsplit(" ", 1)[0] + " …"
            more = (" The text is long, so this is only the start; use read_transcript "
                    f"with file {job.output} for the rest.")
        return {
            "ok": True,
            "summary": f"Transcribed {job.name}",
            "output": (
                f"Transcribed {job.name} ({_length(job.duration)}, {job.word_count} words). "
                f"Saved as {job.output}.{more}\nHere's the text:\n{text}"
            ),
        }

    def read_transcript(self, args: dict) -> dict:
        raw = str(args.get("file") or "").strip().strip('"')
        if not raw:
            raise ActionError("Please give the transcript's full path.")
        path = Path(raw).expanduser()
        if path.suffix.lower() in AUDIO_EXTENSIONS:
            for ext in TRANSCRIPT_EXTS:
                if path.with_suffix(ext).is_file():
                    path = path.with_suffix(ext)
                    break
        if path.suffix.lower() not in TRANSCRIPT_EXTS:
            raise ActionError("read_transcript only reads transcript files (.txt, .srt, .vtt or .md).")
        if not path.is_file():
            raise ActionError(f"There's no transcript at {path}.")
        text = path.read_text(encoding="utf-8", errors="replace")
        parts = max(1, math.ceil(len(text) / PART_SIZE))
        try:
            part = int(args.get("part") or 1)
        except (TypeError, ValueError):
            raise ActionError("The part must be a number, starting at 1.") from None
        if not 1 <= part <= parts:
            raise ActionError(f"That transcript has {parts} part{'s' if parts > 1 else ''}.")
        chunk = text[(part - 1) * PART_SIZE: part * PART_SIZE]
        head = f"{path.name}" + (f", part {part} of {parts}" if parts > 1 else "")
        return {"ok": True, "summary": f"Read {path.name}", "output": f"{head}:\n{chunk}"}

    def transcribe_status(self, args: dict) -> dict:
        cur = self.engine.current()
        waiting = self.engine.waiting()
        if not cur and not waiting:
            return {"ok": True, "summary": "Nothing running",
                    "output": "TP isn't transcribing anything right now."}
        lines = []
        if cur:
            if cur.stage in ("loading", "downloading"):
                what = "getting the speech model ready"
            else:
                what = f"{int(cur.fraction * 100)}% done"
            lines.append(
                f"Working on {cur.name} ({_length(cur.duration)}): {what}, "
                f"{_minutes(cur.seconds_left())} left."
            )
        if waiting:
            lines.append("Waiting: " + ", ".join(j.name for j in waiting) + ".")
        return {"ok": True, "summary": lines[0][:200], "output": " ".join(lines)}

    def stop_transcribing(self, args: dict) -> dict:
        cur = self.engine.current()
        n = self.engine.stop_all()
        if not n:
            return {"ok": True, "summary": "Nothing to stop",
                    "output": "TP wasn't transcribing anything, so there was nothing to stop."}
        out = f"Stopped {cur.name}" if cur else "Stopped"
        if n - (1 if cur else 0) > 0:
            out += f" and cleared {n - (1 if cur else 0)} waiting"
        out += ". Transcripts already saved were not touched."
        return {"ok": True, "summary": out[:200], "output": out}

    # ── notices ────────────────────────────────────────────────────────
    def _on_engine(self, event: str, job: Job) -> None:
        if not job.notify or job.origin != "truly":
            return
        if event == "done":
            msg = (f"{job.path.stem} is transcribed: {_length(job.duration)}, "
                   f"{job.word_count} words, saved as {job.output.name}.")
            self._notice_async("transcript_done", msg)
        elif event == "failed":
            self._notice_async("transcript_failed",
                               f"Couldn't transcribe {job.name}: {job.error}.")

    def _notice_async(self, name: str, message: str) -> None:
        threading.Thread(target=self.send_notice, args=(name, message[:500]),
                         daemon=True).start()

    def _post_notice(self, name: str, message: str) -> None:
        secret = self.get_settings().truly_secret
        req = urllib.request.Request(
            TRULY_NOTICE_URL,
            data=json.dumps({"name": name, "message": message}).encode(),
            headers={"Content-Type": "application/json", "X-Truly-Secret": secret},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                log.info("notice %s sent (%s)", name, resp.status)
        except Exception as exc:  # noqa: BLE001
            log.warning("notice %s not delivered: %s", name, exc)


class TrulyServer:
    """Runs the web server on a background thread."""

    def __init__(self, bridge: TrulyBridge, get_secret: Callable[[], str],
                 on_quit: Callable[[], None], port: int) -> None:
        self.bridge = bridge
        self.get_secret = get_secret
        self.on_quit = on_quit
        self.port = port
        self._httpd: Optional[ThreadingHTTPServer] = None

    def start(self) -> None:
        if self._httpd:
            return
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True,
                         name="tp-truly-server").start()
        log.info("Truly server listening on 127.0.0.1:%d", self.port)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @property
    def running(self) -> bool:
        return self._httpd is not None


def _make_handler(server: TrulyServer):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TPTranscriber"

        def log_message(self, fmt, *args):  # quiet; use our log
            log.debug("truly http: " + fmt, *args)

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            if self.headers.get("Origin"):
                return False  # never from a web page
            secret = server.get_secret()
            given = self.headers.get("X-Truly-Secret", "")
            return bool(secret) and hmac.compare_digest(given.encode(), secret.encode())

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            raw = self.rfile.read(min(n, 1_000_000))
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:  # noqa: BLE001
                return {}

        def do_GET(self):  # noqa: N802
            if not self._authorised():
                return self._send(403, {"ok": False, "error": "wrong secret"})
            if self.path.rstrip("/") == "/truly/v1/health":
                return self._send(200, {"ok": True})
            return self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._authorised():
                return self._send(403, {"ok": False, "error": "wrong secret"})
            path = self.path.rstrip("/")
            body = self._body()
            if path == "/truly/v1/quit":
                self._send(200, {"ok": True})
                server.on_quit()
                return None
            prefix = "/truly/v1/actions/"
            if path.startswith(prefix):
                name = path[len(prefix):]
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                return self._send(200, server.bridge.run(name, args))
            return self._send(404, {"ok": False, "error": "not found"})

    return Handler

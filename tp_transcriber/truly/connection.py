"""Writes TP's ``truly-connection.toml`` into Truly's connections folder."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from tp_transcriber import __version__
from tp_transcriber.config import TRULY_CONNECTION_ID, TRULY_DIR, TRULY_PORT

MARK = "# Written by TP Transcriber. Turning off \"Connect to Truly\" removes it."


def connection_path(truly_dir: Path = TRULY_DIR) -> Path:
    return truly_dir / "connections" / TRULY_CONNECTION_ID / "truly-connection.toml"


def start_command() -> tuple[str, list[str]]:
    """How Truly starts TP in the background."""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--truly-background"]
    main_py = Path(__file__).resolve().parents[2] / "main.py"
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return str(pyw if pyw.exists() else exe), [str(main_py), "--truly-background"]


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a valid TOML basic string


def build_toml(secret: str, start: Optional[str] = None,
               start_args: Optional[list[str]] = None, port: int = TRULY_PORT) -> str:
    if start is None:
        start, start_args = start_command()
    args = ", ".join(_q(a) for a in (start_args or ["--truly-background"]))
    start = start.replace("\\", "/")
    return f'''{MARK}
truly_connection = 1

id = "{TRULY_CONNECTION_ID}"
name = "TP Transcriber"
description = "Turns recordings (voice memos, calls, videos) into text, on this PC. Saves the transcript next to the recording."
maker = "TP Transcriber"
version = "{__version__}"
secret = {_q(secret)}
uses_internet = false

[reach]
kind = "http"
url = "http://127.0.0.1:{port}"
start = {_q(start)}
start_args = [{args}]
start_wait_s = 60
close_after_idle_s = 120

[[actions]]
name = "transcribe_file"
description = "Transcribes a recording and saves the transcript next to it. Short clips come back as text straight away; longer ones send a notice when done."
effect = "make"
timeout_s = 25
[actions.args.file]
type = "text"
required = true
help = "the recording's full path (wav, mp3, m4a, ogg, flac, mp4 or mov)"
[actions.args.format]
type = "text"
required = false
help = "txt, srt, vtt or md (default txt)"
[actions.args.quality]
type = "text"
required = false
help = "fast, balanced or accurate (default fast)"
[actions.args.language]
type = "text"
required = false
help = "a language code like en or es; leave out to detect it"

[[actions]]
name = "read_transcript"
description = "Reads out a transcript file TP saved, in parts if it is long."
effect = "look"
timeout_s = 5
[actions.args.file]
type = "text"
required = true
help = "the transcript's full path"
[actions.args.part]
type = "number"
required = false
help = "which part to read, starting at 1"

[[actions]]
name = "transcribe_status"
description = "Says what TP is transcribing now, how far along it is, and what is waiting."
effect = "look"
timeout_s = 5

[[actions]]
name = "stop_transcribing"
description = "Stops the transcription that is running and clears any waiting ones. Transcripts already saved are not touched."
effect = "change"
timeout_s = 10

[[notices]]
name = "transcript_done"
description = "A recording Truly asked for has been transcribed."

[[notices]]
name = "transcript_failed"
description = "A recording Truly asked for couldn't be transcribed."
'''


def write_connection(secret: str, truly_dir: Path = TRULY_DIR) -> Path:
    """Write (or refresh) the file.  Leaves it alone if nothing changed,
    because Truly turns a connection off whenever its file changes."""
    if not truly_dir.is_dir():
        raise FileNotFoundError(f"Truly's folder wasn't found at {truly_dir}")
    path = connection_path(truly_dir)
    body = build_toml(secret)
    if path.exists() and path.read_text(encoding="utf-8") == body:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)
    return path


def remove_connection(truly_dir: Path = TRULY_DIR) -> bool:
    """Remove the file, but only if TP wrote it."""
    path = connection_path(truly_dir)
    try:
        if path.read_text(encoding="utf-8").startswith(MARK):
            path.unlink()
            return True
    except OSError:
        pass
    return False

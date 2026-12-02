"""Command-line interface for TP Transcriber.

This module is a smoke-test harness for the whisper pipeline — it verifies
end-to-end transcription works without any GUI dependency.  It is intentionally
thin: it calls WhisperService directly, prints segments to stdout as they are
replayed, and exits cleanly.

Usage
-----
    python -m tp_transcriber.cli transcribe <wav_path> [--model base] [--language en]

Options
-------
    --model     tiny | base | small | medium | large  (default: base)
    --language  BCP-47 code, e.g. "en", "fr", "de".  Omit for auto-detect.

Exit codes
----------
    0  success
    1  bad arguments or file not found
    2  transcription error (whisper / torch failure)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tp_transcriber.config import AVAILABLE_MODELS, DEFAULT_MODEL_SIZE


# ---------------------------------------------------------------------------
# Sub-command implementations
# ---------------------------------------------------------------------------

def cmd_transcribe(args: argparse.Namespace) -> int:
    """Transcribe a WAV file and print segments to stdout."""
    wav_path = Path(args.wav_path).expanduser().resolve()

    if not wav_path.exists():
        print(f"ERROR: file not found: {wav_path}", file=sys.stderr)
        return 1

    if wav_path.suffix.lower() != ".wav":
        print(
            f"WARNING: {wav_path.name!r} does not end with .wav — "
            "continuing anyway, but whisper expects a supported audio format.",
            file=sys.stderr,
        )

    # Heavy imports deferred to keep startup fast in environments where
    # whisper / torch may not be installed.
    from tp_transcriber.services.whisper_service import whisper_service

    print(f"[tp-transcriber]  model   : {args.model}", flush=True)
    print(f"[tp-transcriber]  language: {args.language or 'auto'}", flush=True)
    print(f"[tp-transcriber]  file    : {wav_path}", flush=True)
    print(flush=True)

    # Load model (downloads if not cached; may take a while on first run).
    print(f"Loading model '{args.model}'…", flush=True)
    try:
        whisper_service.ensure_loaded(args.model)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: could not load model: {exc}", file=sys.stderr)
        return 2

    # Run transcription.
    print(f"Transcribing {wav_path.name}…", flush=True)
    print(flush=True)
    try:
        result = whisper_service.transcribe(
            wav_path,
            size=args.model,
            language=args.language,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: transcription failed: {exc}", file=sys.stderr)
        return 2

    # Print segments.
    segments: list[dict] = result.get("segments", [])
    if not segments:
        print("[no segments returned — audio may be silent or too short]")
    else:
        for seg in segments:
            start: float = seg.get("start", 0.0)
            end: float   = seg.get("end",   0.0)
            text: str    = seg.get("text",  "").strip()
            print(f"[{_fmt_time(start)} → {_fmt_time(end)}]  {text}")

    # Summary footer.
    detected_lang = result.get("language", "unknown")
    full_text: str = result.get("text", "")
    word_count = len(full_text.split()) if full_text.strip() else 0
    print()
    print(
        f"─── done │ language={detected_lang} │ "
        f"{word_count} words │ {len(segments)} segments ───"
    )
    return 0


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _fmt_time(seconds: float) -> str:
    """Format *seconds* as ``mm:ss.t`` for compact terminal display."""
    m = int(seconds) // 60
    s = seconds - m * 60
    return f"{m:02d}:{s:04.1f}"


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tp_transcriber.cli",
        description=(
            "TP Transcriber CLI — transcribe WAV files using OpenAI Whisper "
            "without launching the GUI.  Useful as a smoke-test harness."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    # ── transcribe sub-command ────────────────────────────────────────────
    tr = sub.add_parser(
        "transcribe",
        help="Transcribe a WAV file and print segments to stdout",
        description=__doc__,
    )
    tr.add_argument(
        "wav_path",
        metavar="WAV_PATH",
        help="Path to the .wav file to transcribe",
    )
    tr.add_argument(
        "--model",
        default=DEFAULT_MODEL_SIZE,
        choices=list(AVAILABLE_MODELS),
        help=f"Whisper model size (default: {DEFAULT_MODEL_SIZE})",
    )
    tr.add_argument(
        "--language",
        default=None,
        metavar="LANG",
        help="Language code, e.g. 'en', 'fr'. Omit for auto-detect.",
    )

    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    """Parse arguments and dispatch to the appropriate sub-command."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "transcribe":
        sys.exit(cmd_transcribe(args))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()

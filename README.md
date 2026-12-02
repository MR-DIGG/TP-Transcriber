# TP Transcriber

A local, sleek, futuristic transcription studio for `.wav` files, powered by OpenAI Whisper.

See [PLAN.md](./PLAN.md) for the full design and roadmap.

## Getting the app

**Easiest: use the ready-made `TP Transcriber.exe`.** GitHub builds it
automatically every time the code on `main` changes (see
`.github/workflows/build.yml`), checks that it starts, and publishes it as the
`latest` release. It is one self-contained file with Python, PyTorch (CPU
build), Whisper, ffmpeg, the theme and the icons inside, so there is nothing
to install. Settings, logs and transcripts stay in
`%LOCALAPPDATA%\TPTranscriber\TPTranscriber\`, so replacing the exe never touches them.

The first launch of a new exe takes a little longer while Windows unpacks it.

To build the exe yourself: `pip install . pyinstaller` then
`pyinstaller packaging/tp_transcriber.spec` (set `TP_FFMPEG_DIR` to a folder
holding `ffmpeg.exe` to bundle it).

## Running from source

**Windows — double-click `run.bat`.** That's it.

The first launch runs `setup.bat` for you: it finds Python (offering to
install it via winget if it's missing), creates a `.venv` next to the code,
installs PyTorch (the CUDA build if you have an NVIDIA GPU, CPU otherwise),
installs the app, fetches a private copy of ffmpeg if none is on PATH, and
offers to drop a **TP Transcriber** shortcut on your desktop. Expect the first
run to take a few minutes and a few GB of downloads; every launch after that
is instant and opens with no console window.

| Command | What it does |
|---|---|
| `run.bat` | Start the app (windowless) — runs setup first if needed |
| `run.bat --console` | Start with a visible console, for debugging |
| `run.bat --setup` or `setup.bat` | Re-run setup (after pulling updates or to repair a broken `.venv`) |

The Whisper model weights (`base` by default, ~140 MB) download on first
transcription and are cached in your user folder.

Logs live in your app-data folder (`%LOCALAPPDATA%\TPTranscriber\TPTranscriber\logs\` on
Windows). If the app fails to start, a dialog will point you there.

### Manual / other platforms

```bash
# Python 3.11+
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
python main.py
```

ffmpeg is picked up from PATH if present; otherwise `static-ffmpeg` fetches a
private copy on first run.

Optional speaker diarisation (heavy, needs a Hugging Face token):

```bash
pip install -e ".[diarisation]"
```

## Stack

- **GUI** — PySide6 (Qt 6) with a custom dark QSS theme
- **Transcription** — `openai-whisper`, runs fully local
- **Storage** — SQLite for metadata, sidecar `.txt` files for transcript text
- **App data** — stored under your OS's user data directory (via `platformdirs`)

## System requirements

- Python 3.11 or newer (setup can install it for you on Windows)
- ~4 GB RAM minimum for the `base` model; more for larger models
- ~6 GB free disk for the CUDA build of PyTorch (~1 GB for the CPU build)
- Optional: NVIDIA GPU with CUDA for faster transcription

## Aesthetic

Dark mode. Sharp 90° corners. 1px borders. Inter + JetBrains Mono. No gradients, no rounded buttons. See `tp_transcriber/ui/theme/style.qss`.

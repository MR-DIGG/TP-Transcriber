# TP Transcriber

Give it a recording, get a transcript back. Everything runs on this PC.

- **For a person:** drop one or more recordings on the window (WAV, MP3, M4A,
  OGG, FLAC, or the sound from MP4/MOV videos), press **Transcribe**, watch the
  words appear, then **Copy all**, **Open file** or **Show in folder**.
- **Where it saves:** next to the recording with the same name
  (`Roof call.m4a` → `Roof call.txt`), or in one folder you pick. It never
  overwrites a file: a second copy becomes `Roof call (2).txt`.
- **Settings** (gear button): Quality (Fast = `base`, Balanced = `small`,
  Accurate = `medium` Whisper model), Save as (TXT, SRT, VTT, Markdown),
  Language, Save to, and **Connect to Truly**.
- **For Truly** (Ian's offline assistant): every time TP opens it writes
  `Documents\Claude\Projects\Truly\connections\tp_transcriber\truly-connection.toml`
  (unless Ian has unticked "Connect to Truly"), and Ian approves it in Truly's dashboard.
  Truly then starts `TP Transcriber.exe --truly-background` (tray icon only, no
  window) and uses four commands on `http://127.0.0.1:7433`:
  `transcribe_file`, `read_transcript`, `transcribe_status` and
  `stop_transcribing`, plus the notices `transcript_done` and
  `transcript_failed`. Under Truly, TP only uses speech models already on the PC.
- **Old library:** version 1 kept a library of transcripts. The first time
  version 2 starts it copies them to `Documents\TP Transcripts` as text files.
  The old library files are left where they were.

Only one copy of TP runs at a time; opening it again brings the window forward.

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

## Code map

- `tp_transcriber/core/`: the transcription queue (`engine.py`), the separate
  Whisper process (`worker_process.py`), file naming, output formats,
  settings and the one-time copy of the old library. No window code.
- `tp_transcriber/truly/`: the Truly web server and the connection file.
- `tp_transcriber/ui/`: the window ("Pro Console" look), tray icon and
  one-copy-only handling.
- `tests/`: run with `python -m pytest`.

## System requirements

- Python 3.11 or newer (setup can install it for you on Windows)
- ~4 GB RAM minimum for the `base` model; more for larger models
- ~6 GB free disk for the CUDA build of PyTorch (~1 GB for the CPU build)
- Optional: NVIDIA GPU with CUDA for faster transcription

## Look

The "Pro Console" design: dark grey panels, one blue accent, file list on top,
transcript below, settings on the right. See `tp_transcriber/ui/theme/style.qss`.

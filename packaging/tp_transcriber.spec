# PyInstaller recipe for "TP Transcriber.exe" (one self-contained file).
# GitHub builds this automatically; see .github/workflows/build.yml.
# Local build:  pyinstaller packaging/tp_transcriber.spec
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
FFMPEG_DIR = os.environ.get("TP_FFMPEG_DIR")  # folder holding ffmpeg.exe/ffprobe.exe

datas = [
    (str(ROOT / "tp_transcriber" / "ui" / "theme" / "style.qss"), "tp_transcriber/ui/theme"),
    (str(ROOT / "assets"), "assets"),
]
datas += collect_data_files("whisper")  # mel filters + tokenizer files

binaries = []
if FFMPEG_DIR:
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        p = Path(FFMPEG_DIR) / name
        if p.exists():
            binaries.append((str(p), "ffmpeg"))

hiddenimports = collect_submodules("tp_transcriber") + [
    "tiktoken_ext",
    "tiktoken_ext.openai_public",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pyannote", "tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="TP Transcriber",
    icon=str(ROOT / "assets" / "icons" / "tp_transcriber.ico"),
    console=False,
    upx=False,
    runtime_tmpdir=None,
)

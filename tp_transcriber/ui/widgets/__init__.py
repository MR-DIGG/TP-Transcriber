"""TP Transcriber — UI widgets package."""

# Sidebar panel (agent C)
from .section_header import SectionHeader
from .file_card import FileCard
from .entry_card import EntryCard
from .sidebar import Sidebar

# Main pane (agent D)
from .waveform_widget import WaveformWidget
from .header_bar import HeaderBar
from .action_bar import ActionBar
from .transcript_view import TranscriptView
from .main_pane import MainPane

# Window chrome (agent E)
from .titlebar import TitleBar
from .window_chrome import apply_frameless, ChromeController

__all__ = [
    # Sidebar
    "SectionHeader",
    "FileCard",
    "EntryCard",
    "Sidebar",
    # Main pane
    "WaveformWidget",
    "HeaderBar",
    "ActionBar",
    "TranscriptView",
    "MainPane",
    # Chrome
    "TitleBar",
    "apply_frameless",
    "ChromeController",
]

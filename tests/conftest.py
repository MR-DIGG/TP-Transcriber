import threading

import pytest


class FakeRunner:
    """Stands in for Whisper: returns canned lines, can be told to hang."""

    def __init__(self, segments=None, delay=0.0, fail=None):
        self.segments = segments or [(0.0, 2.0, "Hello there."), (2.0, 4.0, "Second line.")]
        self.delay = delay
        self.fail = fail
        self._cancel = threading.Event()
        self.calls = []

    def run(self, msg, on_event):
        self.calls.append(msg)
        self._cancel.clear()
        on_event("stage", "transcribing")
        on_event("duration", 4.0)
        for seg in self.segments:
            on_event("segment", *seg)
        if self._cancel.wait(self.delay):
            return ("stopped",)
        if self.fail:
            return ("failed", self.fail)
        return ("done", self.segments, "en")

    def cancel(self):
        self._cancel.set()

    def shutdown(self):
        pass


@pytest.fixture
def audio(tmp_path):
    import wave

    p = tmp_path / "Roof call.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * 4)
    return p

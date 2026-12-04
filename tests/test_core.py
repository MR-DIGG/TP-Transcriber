from pathlib import Path

from tp_transcriber.core import formats, settings
from tp_transcriber.core.engine import Engine, Job, audio_length
from tp_transcriber.core.naming import safe_stem, transcript_path
from tp_transcriber.core.worker_process import parse_verbose_line

from .conftest import FakeRunner

SEGS = [(0.0, 1.5, " Hello there."), (61.25, 63.0, "Second line.")]


def test_names_never_overwrite(tmp_path):
    audio = tmp_path / "Roof call.m4a"
    assert transcript_path(audio, ".txt") == tmp_path / "Roof call.txt"
    (tmp_path / "Roof call.txt").write_text("x")
    (tmp_path / "Roof call (2).txt").write_text("x")
    assert transcript_path(audio, ".txt") == tmp_path / "Roof call (3).txt"
    other = tmp_path / "out"
    assert transcript_path(audio, ".srt", other) == other / "Roof call.srt"


def test_safe_stem():
    assert safe_stem('Q4: plan/notes?') == "Q4- plan-notes-"
    assert safe_stem("  ") == "Transcript"


def test_formats():
    assert formats.plain_text(SEGS) == "Hello there.\nSecond line.\n"
    srt = formats.to_srt(SEGS)
    assert "1\n00:00:00,000 --> 00:00:01,500\nHello there." in srt
    assert "00:01:01,250 --> 00:01:03,000" in srt
    vtt = formats.to_vtt(SEGS)
    assert vtt.startswith("WEBVTT") and "00:01:01.250 --> 00:01:03.000" in vtt
    md = formats.render("md", SEGS, title="Roof call", duration=63, language="en")
    assert md.startswith("# Roof call") and "**[1:01]** Second line." in md
    assert formats.short_clock(3725) == "1:02:05"


def test_parse_whisper_lines():
    assert parse_verbose_line("[00:01.000 --> 00:04.500]  Hi there") == (1.0, 4.5, "Hi there")
    assert parse_verbose_line("[01:00:01.000 --> 01:00:02.000] x") == (3601.0, 3602.0, "x")
    assert parse_verbose_line("Detecting language using up to the first 30 seconds") is None


def test_settings_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    s = settings.load(p)
    assert s.quality == "balanced" and s.truly_quality == "fast"
    s.quality = "nonsense"
    s.ensure_secret()
    settings.save(s, p)
    again = settings.load(p)
    assert again.quality == "balanced"  # bad values fall back
    assert len(again.truly_secret) >= 24


def test_audio_length(audio):
    assert abs(audio_length(audio) - 4.0) < 0.01


def test_engine_saves_next_to_recording(audio):
    engine = Engine(FakeRunner())
    events = []
    engine.listen(lambda kind, job: events.append(kind))
    job = engine.add(Job(path=audio, fmt="srt"))
    assert engine.wait_for(job, 5)
    assert job.status == "done"
    assert job.output == audio.with_suffix(".srt")
    assert "Hello there." in job.output.read_text()
    assert job.word_count == 4
    assert events[0] == "queued" and "segment" in events and events[-1] == "done"
    # a second run never overwrites the first
    job2 = engine.add(Job(path=audio, fmt="srt"))
    assert engine.wait_for(job2, 5)
    assert job2.output.name == "Roof call (2).srt"
    engine.close()


def test_engine_stop(audio):
    runner = FakeRunner(delay=30)
    engine = Engine(runner)
    a = engine.add(Job(path=audio))
    b = engine.add(Job(path=audio))
    for _ in range(50):
        if a.status == "working":
            break
        import time; time.sleep(0.05)
    assert engine.stop_all() == 2
    assert engine.wait_for(a, 5)
    assert a.status == "stopped" and b.status == "stopped"
    assert not list(Path(audio.parent).glob("*.txt"))
    engine.close()


def test_engine_failure(audio):
    engine = Engine(FakeRunner(fail="the file seems damaged"))
    job = engine.add(Job(path=audio))
    assert engine.wait_for(job, 5)
    assert job.status == "failed" and "damaged" in job.error
    engine.close()

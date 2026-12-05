import json
import time
import tomllib
import urllib.error
import urllib.request

import pytest

from tp_transcriber.core.engine import Engine
from tp_transcriber.core.settings import Settings
from tp_transcriber.truly import connection
from tp_transcriber.truly.server import TrulyBridge, TrulyServer

from .conftest import FakeRunner

SECRET = "a" * 32


@pytest.fixture
def setup(tmp_path):
    s = Settings(truly_secret=SECRET)
    notices = []
    engine = Engine(FakeRunner())
    bridge = TrulyBridge(engine, lambda: s, lambda size: size == "base",
                         notice_sender=lambda n, m: notices.append((n, m)))
    quits = []
    server = TrulyServer(bridge, lambda: s.truly_secret, lambda: quits.append(1), port=0)
    server.start()
    yield s, engine, bridge, server, notices, quits
    server.stop()
    engine.close()


def call(server, path, body=None, secret=SECRET, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{server.port}{path}", data=data,
                                 headers={"X-Truly-Secret": secret,
                                          "Content-Type": "application/json"},
                                 method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def act(server, name, args):
    return call(server, f"/truly/v1/actions/{name}",
                {"truly_connection": 1, "request_id": "x", "action": name, "args": args})


def test_health_and_secret(setup):
    *_, server, _n, _q = setup
    assert call(server, "/truly/v1/health") == (200, {"ok": True})
    assert call(server, "/truly/v1/health", secret="wrong")[0] == 403


def test_transcribe_short_clip(setup, audio):
    s, engine, bridge, server, notices, _ = setup
    code, body = act(server, "transcribe_file", {"file": str(audio)})
    assert code == 200 and body["ok"], body
    assert "Hello there." in body["output"]
    assert "Roof call.txt" in body["output"]
    assert audio.with_suffix(".txt").exists()
    # offline: asked for "fast" (base) which is on the PC
    assert engine.jobs()[0].model == "base"
    assert notices == []  # answered straight away, so no notice


def test_falls_back_to_model_on_pc(setup, audio):
    *_, server, _n, _q = setup
    code, body = act(server, "transcribe_file", {"file": str(audio), "quality": "accurate",
                                                 "format": "md"})
    assert body["ok"]
    assert audio.with_suffix(".md").exists()


def test_long_job_sends_notice(setup, audio, monkeypatch):
    s, engine, bridge, server, notices, _ = setup
    from tp_transcriber.core import engine as eng
    monkeypatch.setattr(eng.Job, "estimate_total", lambda self: 600.0)
    code, body = act(server, "transcribe_file", {"file": str(audio)})
    assert body["ok"] and body["output"].startswith("Started on Roof call.wav")
    for _ in range(50):
        if notices:
            break
        time.sleep(0.1)
    assert notices and notices[0][0] == "transcript_done"
    assert "Roof call.txt" in notices[0][1]


def test_bad_requests(setup, tmp_path):
    *_, server, _n, _q = setup
    assert act(server, "transcribe_file", {"file": str(tmp_path / "nope.wav")})[1]["ok"] is False
    (tmp_path / "notes.pdf").write_text("x")
    body = act(server, "transcribe_file", {"file": str(tmp_path / "notes.pdf")})[1]
    assert body["ok"] is False and "isn't a recording" in body["error"]
    assert act(server, "make_coffee", {})[1]["ok"] is False


def test_read_transcript_in_parts(setup, tmp_path):
    *_, server, _n, _q = setup
    t = tmp_path / "Long.txt"
    t.write_text("word " * 7000)  # 35,000 characters → 3 parts
    body = act(server, "read_transcript", {"file": str(t)})[1]
    assert body["ok"] and "part 1 of 3" in body["output"]
    body = act(server, "read_transcript", {"file": str(t), "part": 3})[1]
    assert body["ok"] and "part 3 of 3" in body["output"]
    assert act(server, "read_transcript", {"file": str(t), "part": 4})[1]["ok"] is False
    secret = tmp_path / "secret.key"
    secret.write_text("x")
    assert act(server, "read_transcript", {"file": str(secret)})[1]["ok"] is False


def test_status_and_stop(setup, audio):
    s, engine, bridge, server, notices, _ = setup
    assert "isn't transcribing" in act(server, "transcribe_status", {})[1]["output"]
    engine._runner.delay = 30
    from tp_transcriber.core.engine import Job
    job = engine.add(Job(path=audio, quality="fast"))
    for _ in range(50):
        if job.status == "working":
            break
        time.sleep(0.05)
    body = act(server, "transcribe_status", {})[1]
    assert "Working on Roof call.wav" in body["output"]
    body = act(server, "stop_transcribing", {})[1]
    assert body["ok"] and "Stopped Roof call.wav" in body["output"]
    assert engine.wait_for(job, 5) and job.status == "stopped"


def test_quit(setup):
    *_, server, _n, quits = setup
    assert call(server, "/truly/v1/quit", {"truly_connection": 1, "reason": "idle"}) == (200, {"ok": True})
    assert quits == [1]


def test_connection_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        connection.write_connection(SECRET, tmp_path / "missing")
    truly = tmp_path / "Truly"
    truly.mkdir()
    path = connection.write_connection(SECRET, truly)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["truly_connection"] == 1 and data["id"] == "tp_transcriber"
    assert data["secret"] == SECRET and data["uses_internet"] is False
    assert data["reach"]["url"] == "http://127.0.0.1:7433"
    assert data["reach"]["start_wait_s"] == 60 and data["reach"]["close_after_idle_s"] == 120
    names = [a["name"] for a in data["actions"]]
    assert names == ["transcribe_file", "read_transcript", "transcribe_status", "stop_transcribing"]
    effects = [a["effect"] for a in data["actions"]]
    assert effects == ["make", "look", "look", "change"]
    assert all(a.get("timeout_s", 30) <= 30 for a in data["actions"])
    assert [n["name"] for n in data["notices"]] == ["transcript_done", "transcript_failed"]
    # unchanged content → file untouched (Truly would switch the connection off)
    mtime = path.stat().st_mtime_ns
    time.sleep(0.01)
    connection.write_connection(SECRET, truly)
    assert path.stat().st_mtime_ns == mtime
    assert connection.remove_connection(truly) and not path.exists()


def test_connection_file_windows_path():
    body = connection.build_toml(SECRET, start="C:\\Users\\ian\\TP Transcriber\\TP Transcriber.exe",
                                 start_args=["--truly-background"])
    data = tomllib.loads(body)
    assert data["reach"]["start"] == "C:/Users/ian/TP Transcriber/TP Transcriber.exe"
    assert data["reach"]["start_args"] == ["--truly-background"]


def test_connect_is_on_until_ian_turns_it_off(tmp_path):
    from tp_transcriber.core import settings as st
    p = tmp_path / "s.json"
    # An older version saved "off" without Ian ever choosing it.
    p.write_text(json.dumps({"truly_enabled": False}), encoding="utf-8")
    assert st.load(p).truly_enabled is True
    # Once Ian turns it off himself, it stays off.
    p.write_text(json.dumps({"truly_enabled": False, "truly_choice_made": True}),
                 encoding="utf-8")
    assert st.load(p).truly_enabled is False
    assert st.Settings().truly_enabled is True


def test_connection_file_follows_truly_guide(tmp_path):
    import re
    (tmp_path / "connections").mkdir()
    path = connection.write_connection(SECRET, truly_dir=tmp_path)
    assert path == tmp_path / "connections" / "tp_transcriber" / "truly-connection.toml"
    d = tomllib.loads(path.read_text(encoding="utf-8"))
    assert d["truly_connection"] == 1
    assert re.fullmatch(r"[a-z][a-z0-9_]{1,30}", d["id"])
    assert len(d["name"]) <= 60 and len(d["secret"]) >= 24
    assert d["uses_internet"] is False
    r = d["reach"]
    assert r["kind"] == "http" and re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d+", r["url"])
    assert r["start"] and r["start_args"] == [*r["start_args"][:-1], "--truly-background"]
    assert r["start_wait_s"] <= 60
    assert 1 <= len(d["actions"]) <= 30
    for a in d["actions"]:
        assert re.fullmatch(r"[a-z0-9_]+", a["name"]) and a["description"]
        assert a["effect"] in ("look", "make", "change", "remove")
        assert a.get("timeout_s", 30) <= 30
        for arg in a.get("args", {}).values():
            assert arg["type"] in ("text", "number", "yes_no")
    assert {n["name"] for n in d["notices"]} == {"transcript_done", "transcript_failed"}

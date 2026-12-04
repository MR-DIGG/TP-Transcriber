import sqlite3

from tp_transcriber.core.old_library import copy_old_transcripts


def _make_library(root):
    db = root / "db" / "entries.sqlite"
    db.parent.mkdir()
    tdir = root / "transcripts"
    tdir.mkdir()
    with sqlite3.connect(db) as c:
        c.execute("""CREATE TABLE entries (id INTEGER PRIMARY KEY, name TEXT, source_filename TEXT,
                     source_dir TEXT, transcript_path TEXT)""")
        c.execute("INSERT INTO entries VALUES (1, 'Q4: Strategy', 'q4.wav', '/x', ?)",
                  (str(tdir / "1.txt"),))
        c.execute("INSERT INTO entries VALUES (2, 'Q4: Strategy', 'q4b.wav', '/x', '')")
        c.execute("INSERT INTO entries VALUES (3, 'Gone', 'g.wav', '/x', '/nowhere/3.txt')")
    (tdir / "1.txt").write_text("first")
    (tdir / "2.txt").write_text("second")
    (tdir / "9.txt").write_text("orphan")
    return db, tdir


def test_copies_once_and_leaves_library(tmp_path):
    db, tdir = _make_library(tmp_path)
    dest = tmp_path / "TP Transcripts"
    marker = tmp_path / "marker.txt"
    n = copy_old_transcripts(db, tdir, dest, marker)
    assert n == 3
    names = sorted(p.name for p in dest.iterdir())
    assert names == ["Old transcript 9.txt", "Q4- Strategy (2).txt", "Q4- Strategy.txt"]
    assert (dest / "Q4- Strategy.txt").read_text() == "first"
    # the old library is untouched
    assert (tdir / "1.txt").read_text() == "first" and db.exists()
    # second start: nothing more
    assert copy_old_transcripts(db, tdir, dest, marker) == 0
    assert len(list(dest.iterdir())) == 3


def test_no_library(tmp_path):
    marker = tmp_path / "m.txt"
    assert copy_old_transcripts(tmp_path / "no.sqlite", tmp_path / "none",
                                tmp_path / "dest", marker) == 0
    assert marker.exists() and not (tmp_path / "dest").exists()

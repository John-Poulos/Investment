"""Daily backup of engine.db and its restore (AUD-3, D-STO-41)."""

from __future__ import annotations

import shutil
import sqlite3
from collections import namedtuple
from datetime import date, timedelta

from engine.store import backup
from engine.store.db import open_db

DAY = date(2026, 12, 31)


def decide(engine, reason: str) -> None:
    engine.execute("INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES "
                   "('owner_note', 'owner', 'x', ?) ON CONFLICT (name) DO UPDATE SET "
                   "detail = excluded.detail", (reason,))  # fmt: skip


def note(conn) -> str:
    return conn.execute("SELECT detail FROM refresh_state WHERE name = 'owner_note'").fetchone()[0]


def test_backup_restores_to_a_working_database(dbs, tmp_path):
    engine, _ = dbs
    decide(engine, "wide moat")  # still in the WAL: a plain file copy would miss it
    folder = tmp_path / "backups"
    res = backup.backup_engine(engine, folder, DAY)
    assert res.ok, res.detail
    assert [p.name for p in folder.iterdir()] == ["engine-20261231.db"]  # one plain file
    decide(engine, "overwritten by mistake")
    # restore steps of docs/M00_STORAGE.md: copy the file back under the name engine.db
    restored = tmp_path / "restored"
    restored.mkdir()
    shutil.copyfile(res.path, restored / "engine.db")
    conn = open_db("engine", restored)
    assert note(conn) == "wide moat"
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    decide(conn, "writable again")
    conn.close()
    assert "engine-20261231.db" in res.lines()[0] and "checked" in res.lines()[0]


def test_one_copy_a_day_and_rotation_touches_only_its_own_files(dbs, tmp_path):
    engine, _ = dbs
    folder = tmp_path / "backups"
    folder.mkdir()
    others = ["engine.db", "engine-2026.db", "my-engine-20200101.db", "engine-20200101.db.bak",
              "engine-20200101.db-wal", "notes.txt"]  # fmt: skip
    for name in others:
        (folder / name).write_text("mine", encoding="utf-8")
    (folder / "engine-20190101.db").mkdir()  # a folder is never touched
    (folder / "engine-20261220.db.partial").write_text("cut off", encoding="utf-8")
    for i in range(9):
        decide(engine, f"day {i}")
        assert backup.backup_engine(engine, folder, DAY + timedelta(days=i)).ok
    decide(engine, "second run")
    res = backup.backup_engine(engine, folder, DAY + timedelta(days=8))
    copies = sorted(p.name for p in folder.glob("engine-202[67]*.db") if p.name not in others)
    assert copies == [f"engine-{DAY + timedelta(days=i):%Y%m%d}.db" for i in range(2, 9)]
    assert res.kept == 7 and all((folder / n).exists() for n in [*others, "engine-20190101.db"])
    assert not (folder / "engine-20261220.db.partial").exists()
    conn = sqlite3.connect(folder / copies[-1])
    assert note(conn) == "second run"
    conn.close()


def test_failures_are_reported_and_keep_the_last_good_copy(dbs, tmp_path, monkeypatch):
    engine, _ = dbs
    decide(engine, "good")
    folder = tmp_path / "backups"
    assert backup.backup_engine(engine, folder, DAY, keep=1).ok
    usage = namedtuple("usage", "total used free")
    with monkeypatch.context() as m:
        m.setattr(backup.shutil, "disk_usage", lambda p: usage(1, 1, 1000))
        res = backup.backup_engine(engine, folder, DAY + timedelta(days=1), keep=1)
    assert not res.ok and "free space" in res.lines()[0] and ": error — " in res.lines()[0]

    def bad(path, version):
        raise RuntimeError("the copy failed quick_check: page 3")

    with monkeypatch.context() as m:
        m.setattr(backup, "_check", bad)
        res = backup.backup_engine(engine, folder, DAY, keep=1)
    assert not res.ok and "quick_check" in res.detail
    assert [p.name for p in folder.iterdir()] == ["engine-20261231.db"]  # untouched
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    assert not backup.backup_engine(engine, blocked, DAY).ok  # a file, not a folder


def test_quick_check_finds_a_damaged_copy(dbs, tmp_path):
    engine, _ = dbs
    folder = tmp_path / "backups"
    path = backup.backup_engine(engine, folder, DAY).path
    raw = bytearray(path.read_bytes())
    raw[4096 * 3 : 4096 * 6] = b"\xff" * 4096 * 3
    path.write_bytes(raw)
    try:
        backup._check(path, 1)
    except RuntimeError, sqlite3.DatabaseError:
        return
    raise AssertionError("a damaged copy passed the check")


def test_settings_from_the_watchlist_file(tmp_path):
    default = tmp_path / "data" / "backups"
    cfg = tmp_path / "w.toml"
    assert backup.settings(cfg, default)[:2] == (default, 7)  # no file: default, with a note
    cfg.write_text("[watchlist]\ntickers = []\n", encoding="utf-8")
    assert backup.settings(cfg, default) == (default, 7, "")
    cfg.write_text('[backup]\nfolder = "E:/safe"\nkeep_days = 14\n', encoding="utf-8")
    folder, keep, _ = backup.settings(cfg, default)
    assert (folder.as_posix(), keep) == ("E:/safe", 14)
    cfg.write_text("[backup]\nkeep_days = 0\n", encoding="utf-8")
    folder, keep, why = backup.settings(cfg, default)
    assert (folder, keep) == (default, 7) and "at least 1" in why

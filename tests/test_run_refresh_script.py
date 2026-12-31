from __future__ import annotations

import importlib
import importlib.util
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("run_refresh", ROOT / "scripts" / "run_refresh.py")
assert spec and spec.loader
run_refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_refresh)


def test_last_scheduled_slot():
    assert run_refresh.last_scheduled_slot(datetime(2026, 10, 7, 8, 30)) == datetime(
        2026, 10, 7, 2, 0
    )  # morning logon: today's 02:00 slot
    assert run_refresh.last_scheduled_slot(datetime(2026, 10, 7, 1, 15)) == datetime(
        2026, 10, 6, 2, 0
    )  # before 02:00: yesterday's slot


# lock behaviour: tests/test_lock.py (D-M02-51)


# --- AUD-9 / AUD-3: outcome per step, final status after the last pass, backup last ---------------

STEPS = [n for n in vars(run_refresh) if n.endswith("_step") and n != "backup_step"]


def _args(tmp_path):
    cfg = tmp_path / "watchlist.toml"
    cfg.write_text(
        f"[watchlist]\ntickers = []\n[backup]\nfolder = '{(tmp_path / 'bk').as_posix()}'\n",
        encoding="utf-8",
    )
    return SimpleNamespace(if_missed=False, scheduled=False, skip_prices=False, config=str(cfg))


@pytest.fixture
def script(monkeypatch, tmp_path, dbs):
    """`_run` on scratch databases with every later step replaced by a stub."""
    engine, _ = dbs
    sec = importlib.import_module("engine.refresh")
    monkeypatch.setattr(run_refresh, "ROOT", tmp_path)
    monkeypatch.setattr("engine.sec.client.user_agent_from_env", lambda: "A Tester a@mailbox.org")
    monkeypatch.setattr(sec, "days_to_read", lambda *a: [])
    for name in STEPS:
        monkeypatch.setattr(run_refresh, name, lambda *a, n=name, **k: f"\n{n}: fine\n")
    monkeypatch.setattr(run_refresh, "seasonal_step", lambda *a: ("", None))
    return SimpleNamespace(engine=engine, run=lambda: run_refresh._run(_args(tmp_path), engine,
                                                                       tmp_path))  # fmt: skip


def _row(engine):
    r = engine.execute("SELECT * FROM refresh_run ORDER BY run_id DESC LIMIT 1").fetchone()
    return r, json.loads(r["report"]) if r["report"] else {}


def _log(tmp_path):
    [p] = (tmp_path / "logs").glob("refresh_*.txt")
    return p.read_text(encoding="utf-8")


def test_a_failed_later_step_makes_the_run_partial(script, tmp_path, monkeypatch):
    monkeypatch.setattr(
        run_refresh,
        "future_spend_local_step",
        lambda *a: (
            "\nM05 future spend — local pass (Part 1):\n  NVDA: error — IntegrityError: UNIQUE\n"
        ),
    )
    monkeypatch.setattr(run_refresh, "prices_step", lambda *a: (
        "\nPrices (Tiingo)\n  NVDA: failed 0 bars HTTP 500\n"))  # fmt: skip
    code, _, _ = script.run()
    row, rep = _row(script.engine)
    assert (code, row["status"], row["error"]) == (1, "partial", None)
    got = {s["step"]: s["outcome"] for s in rep["steps"]}
    assert got["M05 future spend — local pass"] == "error" and got["Prices"] == "incomplete"
    assert got["money_step"] == "ok" and got["Backup of engine.db"] == "ok"
    text = _log(tmp_path)
    assert (
        "status partial" in text and "IntegrityError" in text.split("Steps after the SEC part")[1]
    )


def test_an_ok_run_is_ok_only_after_the_last_step_and_is_backed_up(script, tmp_path, monkeypatch):
    seen = []

    def peek(*a):
        seen.append((_row(script.engine)[0]["status"], _log(tmp_path)))
        return "\nM09 technicals — local pass: fine\n"

    monkeypatch.setattr(run_refresh, "technicals_local_step", peek)
    code, _, _ = script.run()
    status, text = seen[0]
    assert status == "running" and "status running" in text and "money_step" in text
    row, _ = _row(script.engine)
    assert (code, row["status"]) == (0, "ok") and row["finished_at"]
    [copy] = (tmp_path / "bk").iterdir()
    conn = sqlite3.connect(copy)
    assert conn.execute("SELECT status FROM refresh_run").fetchall() == [("ok",)]
    conn.close()


def test_a_crash_leaves_a_report_a_status_and_a_backup(script, tmp_path, monkeypatch):
    def boom(*a):
        raise RuntimeError("disk full")

    monkeypatch.setattr(run_refresh, "news_step", boom)
    assert script.run()[0] == 1
    row, _ = _row(script.engine)
    assert row["status"] == "failed" and "after financing_step: RuntimeError" in row["error"]
    assert "disk full" in _log(tmp_path) and len(list((tmp_path / "bk").iterdir())) == 1


def test_a_crash_in_the_sec_part_leaves_a_report(script, tmp_path, monkeypatch):
    def boom(*a):
        raise RuntimeError("bad index")

    monkeypatch.setattr("engine.refresh.days_to_read", boom)
    assert script.run() == (1, None, None)
    assert _row(script.engine)[0]["status"] == "failed"
    assert "RuntimeError: bad index" in _log(tmp_path) and (tmp_path / "bk").exists()


def test_a_failed_backup_is_reported_and_does_not_stop_the_run(script, tmp_path, monkeypatch):
    (tmp_path / "bk").write_text("a file where the folder should be", encoding="utf-8")
    assert script.run()[0] == 1
    row, rep = _row(script.engine)
    assert row["status"] == "partial" and rep["steps"][-1]["outcome"] == "error"


def test_a_killed_run_is_named_by_the_next_one(script, tmp_path):
    script.engine.execute(
        "INSERT INTO refresh_run (trigger, started_at, status, report) VALUES "
        "('scheduled', 'x', 'running', '{\"steps\": [{\"step\": \"Prices\"}]}'), "
        "('scheduled', 'y', 'running', NULL)"
    )
    script.run()
    got = [tuple(r) for r in script.engine.execute("SELECT status, error FROM refresh_run")]
    assert got[0] == ("failed", "interrupted: the process ended after Prices")
    assert got[1] == ("failed", "interrupted: the process ended in the SEC part")


def test_runs_page_names_the_steps_with_errors(script, monkeypatch):
    from engine.ui.services import runs_and_costs

    monkeypatch.setattr(run_refresh, "money_step", lambda *a: "\nMoney flow: error — X: y\n")
    script.run()
    script.run()
    script.engine.execute(
        "INSERT INTO refresh_day (day, status, processed_at) VALUES "
        "('2026-12-29', 'processed', 'x'), ('2026-12-30', 'pending', 'x')"
    )
    rc = runs_and_costs(script.engine, "2026-12-31T15:00:00+00:00")
    assert [r["steps_note"] for r in rc["runs"]] == ["errors in: Money flow"] * 2
    assert str(rc["read_through"]) == "2026-12-29"


def test_a_locked_log_file_stops_neither_the_steps_nor_the_backup(
    script, tmp_path, monkeypatch, capsys
):
    real = Path.write_text

    def locked(self, *a, **k):
        if self.name.startswith("refresh_"):
            raise PermissionError("the file is open in another program")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", locked)
    code, _, _ = script.run()
    row, rep = _row(script.engine)
    assert (code, row["status"]) == (0, "ok") and rep["steps"][-1]["step"] == "Backup of engine.db"
    assert len(list((tmp_path / "bk").iterdir())) == 1
    assert "Report NOT written" in capsys.readouterr().out


def test_a_run_on_scratch_data_does_not_touch_the_real_backups(tmp_path):
    from engine.store.backup import settings

    default = tmp_path / "scratch" / "backups"
    assert settings(ROOT / "config" / "watchlist.toml", default) == (default, 7, "")

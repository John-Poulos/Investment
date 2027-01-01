"""scripts/probe_debt_tags.py on a small scratch database."""

import importlib.util
from pathlib import Path

from engine.store.db import open_db

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe_debt_tags.py"
CIK = "0001318605"


def _fact(engine, tag, end, value, filed, start=None, acc="a"):
    engine.execute(
        "INSERT INTO fact (cik, taxonomy, tag, unit, period_start, period_end, value, accession, "
        "form, filed) VALUES (?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, '10-K', ?)",
        (CIK, tag, start, end, value, acc, filed),
    )


def test_lists_balance_sheet_debt_tags_read_only(tmp_path, capsys, monkeypatch):
    spec = importlib.util.spec_from_file_location("probe_debt_tags", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    folder = tmp_path / "data"
    folder.mkdir()
    engine = open_db("engine", folder)
    for y in (2023, 2024):
        _fact(engine, "NetIncomeLoss", f"{y}-12-31", 1e9, f"{y + 1}-01-30", f"{y}-01-01", f"k{y}")
    _fact(engine, "LongTermDebtCurrent", "2023-12-31", 2e9, "2024-01-30", acc="k2023")
    _fact(engine, "LongTermDebtCurrent", "2024-12-31", 3e9, "2026-01-30", acc="k2025")
    _fact(engine, "DebtInstrumentFaceAmount", "2024-12-31", 9e9, "2025-01-30", acc="k2024")
    engine.commit()
    before = engine.execute("SELECT count(*) FROM fact").fetchone()[0]
    engine.close()
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import run_financials

    monkeypatch.setattr(run_financials, "companies", lambda conn: {"TSLA": CIK})
    assert mod.main(["--db", str(folder / "engine.db")]) == 0
    out = capsys.readouterr().out
    assert "TSLA: 2023-12-31 | 2024-12-31" in out
    assert "LongTermDebtCurrent: 2,000 own | 3,000 cmp" in out
    assert "FaceAmount" not in out
    assert list((tmp_path / "logs").glob("debt_tags_*.txt"))
    engine = open_db("engine", folder)
    assert engine.execute("SELECT count(*) FROM fact").fetchone()[0] == before
    engine.close()
    assert mod.main(["--db", str(tmp_path / "none.db")]) == 1

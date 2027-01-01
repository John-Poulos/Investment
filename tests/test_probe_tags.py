"""scripts/probe_tags.py on a small scratch database."""

import importlib.util
from pathlib import Path

from engine.store.db import open_db

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe_tags.py"
CIK = "0001730168"


def test_lists_matching_tags_by_kind_of_period(tmp_path, capsys, monkeypatch):
    spec = importlib.util.spec_from_file_location("probe_tags", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    folder = tmp_path / "data"
    folder.mkdir()
    engine = open_db("engine", folder)
    for tag, start, end, value, filed in (
        ("ProfitLoss", "2025-11-03", "2026-11-01", 5e9, "2026-12-18"),
        ("ProfitLoss", "2026-08-03", "2026-11-01", 2e9, "2026-12-18"),
        ("NetIncomeLoss", "2023-10-30", "2024-11-03", 1e9, "2024-12-20"),
        ("LongTermNotesPayable", None, "2026-11-01", 7e9, "2026-12-18"),
        ("Revenues", "2025-11-03", "2026-11-01", 9e9, "2026-12-18"),
    ):
        engine.execute(
            "INSERT INTO fact (cik, taxonomy, tag, unit, period_start, period_end, value, "
            "accession, form, filed) VALUES (?, 'us-gaap', ?, 'USD', ?, ?, ?, 'a', '10-K', ?)",
            (CIK, tag, start, end, value, filed),
        )
    engine.commit()
    engine.close()
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import run_financials

    monkeypatch.setattr(run_financials, "companies", lambda conn: {"AVGO": CIK})
    args = ["--db", str(folder / "engine.db"), "--tickers", "avgo,XXX"]
    assert mod.main([*args, "--match", "netincome|ProfitLoss|NotesPayable"]) == 0
    out = capsys.readouterr().out
    assert "year: 2026-11-01 5,000 (filed 2026-12-18)" in out
    assert "quarter: 2026-11-01 2,000" in out and "at: 2026-11-01 7,000" in out
    assert out.index("ProfitLoss\n") < out.index("NetIncomeLoss\n")  # newest first
    assert "Revenues" not in out and "XXX: not on the watchlist" in out
    assert list((tmp_path / "logs").glob("tags_*.txt"))

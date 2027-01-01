"""scripts/print_form4.py on scratch databases."""

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.store.db import open_db

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "print_form4.py"
CIK = "0000723125"
FORM = """<?xml version="1.0"?><ownershipDocument><documentType>{kind}</documentType>
<issuer><issuerTradingSymbol>MU</issuerTradingSymbol></issuer>{body}</ownershipDocument>"""
TRADE = ('<nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>{day}</value>'
         '<footnoteId id="F1"/></transactionDate></nonDerivativeTransaction></nonDerivativeTable>'
         '<footnotes><footnote id="F1">{note}</footnote></footnotes>')  # fmt: skip


def test_prints_every_field_of_each_stored_form(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("print_form4", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = tmp_path / "data"
    data.mkdir()
    engine, corpus = open_db("engine", data), open_db("corpus", data)
    now = datetime.now(UTC)
    a, b = "0001354116-26-000004", "0001354116-26-000006"
    for acc, kind, body, n in (
        (a, "4", TRADE.format(day="2026-12-21", note="Sold in the open market."), 1),
        (b, "4/A", "<remarks>Filed in error.</remarks>", 0),
    ):
        engine.execute(
            "INSERT INTO form4_doc (accession, issuer_cik, doc_type, filed, filename, owners, "
            "transactions, parser_version, parsed_at) VALUES (?, ?, ?, '2026-12-31', 'f.xml', "
            "'[]', ?, 'v', 'n')",
            (acc, CIK, kind, n),
        )
        url = mod_url(acc)
        corpus.execute(
            "INSERT INTO http_cache (cache_key, url, status, content_type, body, outcome, "
            "fetched_at, expires_at) VALUES (?, ?, 200, 'text/xml', ?, 'ok', ?, ?)",
            (url, url, FORM.format(kind=kind, body=body).encode(), now.isoformat(),
             (now + timedelta(days=9)).isoformat()),
        )  # fmt: skip
    for conn in (engine, corpus):
        conn.commit()
        conn.close()
    assert mod.main([a, b, "0000000000-26-000001", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert f"{b}: form 4/A, filed 2026-12-31, 0 trade row(s) parsed" in out
    assert "0000000000-26-000001: not stored" in out
    assert "= ownershipDocument/issuer/issuerTradingSymbol: MU" in out or (
        "= issuer/issuerTradingSymbol: MU" in out
    )
    assert "Sold in the open market." in out and "Filed in error." in out and "2026-12-21" in out
    assert list((tmp_path / "logs").glob("form4_*.txt"))


def mod_url(acc: str) -> str:
    from engine.sec.documents import filing_folder

    return f"{filing_folder(CIK, acc)}/f.xml"

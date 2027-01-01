"""Which tags a company files for a line the engine does not find. Owner runs it; 0 requests, the
database is opened read-only.

    uv run python scripts/probe_tags.py --tickers AVGO --match "NetIncome|ProfitLoss" [--db ...]

`--match` is a case-insensitive pattern on the tag name. Per tag: the newest fiscal years, quarters
(or year-to-date spans) and balance-sheet dates with the value in millions and the first filing day.
Writes logs/tags_<time>.txt beside the database's data folder.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP = 4  # newest periods shown per kind


def kind_of(start: str | None, end: str) -> str:
    if start is None:
        return "at"
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    return "year" if days >= 350 else "quarter" if days <= 100 else "ytd"


def company_lines(conn: sqlite3.Connection, ticker: str, cik: str, rx: re.Pattern) -> list[str]:
    found: dict[str, dict[str, dict[str, str]]] = {}
    last: dict[str, str] = {}
    for tax, tag, start, end, value, filed in conn.execute(
        "SELECT taxonomy, tag, period_start, period_end, value, min(filed) FROM fact "
        "WHERE cik = ? AND unit = 'USD' GROUP BY taxonomy, tag, period_start, period_end "
        "ORDER BY period_end DESC, period_start DESC",
        (cik,),
    ):
        if not rx.search(tag):
            continue
        name = tag if tax == "us-gaap" else f"{tax}:{tag}"
        last[name] = max(last.get(name, ""), end)
        rows = found.setdefault(name, {}).setdefault(kind_of(start, end), {})
        if len(rows) < KEEP:
            rows.setdefault(f"{end}", f"{float(value) / 1e6:,.0f} (filed {filed[:10]})")
    if not found:
        return [f"{ticker}: no stored tag matches"]
    out = [f"{ticker}: {len(found)} matching tag(s), newest first"]
    for name in sorted(found, key=lambda n: (last[n], n), reverse=True):
        out.append(f"  {name}")
        for kind in ("year", "quarter", "ytd", "at"):
            if rows := found[name].get(kind):
                out.append(f"    {kind}: " + "; ".join(f"{e} {v}" for e, v in rows.items()))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "engine.db")
    ap.add_argument("--tickers", required=True, help="comma-separated")
    ap.add_argument("--match", required=True, help="pattern on the tag name")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not args.db.exists():
        print(f"FAILED: no database at {args.db}")
        return 1
    sys.path.insert(0, str(ROOT / "scripts"))
    from run_financials import companies

    rx = re.compile(args.match, re.IGNORECASE)
    conn = sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        comps = companies(conn)
        lines = [f"stored tags matching {args.match} · $M · 0 requests"]
        for t in (x.strip().upper() for x in args.tickers.split(",") if x.strip()):
            lines += (
                company_lines(conn, t, comps[t], rx)
                if t in comps
                else [f"{t}: not on the watchlist or tracked"]
            )
    finally:
        conn.close()
    logs = args.db.resolve().parent.parent / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / f"tags_{datetime.now():%Y%m%d-%H%M%S}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    print(f"Log written to: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

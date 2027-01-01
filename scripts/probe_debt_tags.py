"""Which debt, short-term-investment and finance-lease tags each company files at its fiscal year
ends (live check of ROIC, D-M04-111). Owner runs it; 0 requests, the database is opened read-only.

    uv run python scripts/probe_debt_tags.py [--tickers META,TSLA] [--db path/to/engine.db]

Per tag and year end: the value first stated, in millions, and where it was first stated: `own` =
within 200 days of the date, `cmp` = only later, as a comparative. Writes logs/debt_tags_<time>.txt
beside the database's data folder.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YEARS = 5
TAGS = re.compile(
    r"Debt|Borrowings|CommercialPaper|NotesPayable|ConvertibleNotes|SeniorNotes|LoansPayable"
    r"|ShortTermInvestments|MarketableSecurities.*Current|AvailableForSale.*Current"
    r"|FinanceLeaseLiability(Current|Noncurrent)?$"
)
# flows, fair values, schedules and per-note details are not balance-sheet lines
NOT = re.compile(
    r"Proceeds|Repay|Payment|Issuance|FairValue|Unamortized|InterestRate|Conversion|Gain|Loss"
    r"|Maturit(?!ies$)|Securities.*(Cost|Gross|Basis)|Increase|Expense|Discount|Premium|FaceAmount"
    r"|CarryingAmount|Extinguish|Weighted|Capacity|Covenant|Remaining|Redemption|Deferred"
)
MATURITY = "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"
ROU = "RightOfUseAssetObtainedInExchangeForFinanceLeaseLiability"


def year_ends(conn: sqlite3.Connection, cik: str) -> list[str]:
    """Period ends of the net income, profit or revenue facts that span a year."""
    rows = conn.execute(
        "SELECT DISTINCT period_end FROM fact WHERE cik = ? AND form IN ('10-K', '10-K/A', '20-F', "
        "'20-F/A', '10-KT', 'S-1', 'S-1/A', '424B4') AND tag IN ('NetIncomeLoss', 'ProfitLoss', "
        "'Revenues') AND julianday(period_end) - julianday(period_start) BETWEEN 350 AND 380 "
        "ORDER BY 1 DESC",
        (cik,),
    ).fetchall()
    return [r[0] for r in rows[:YEARS]][::-1]


def cell(value: float, end: str, filed: str) -> str:
    own = (date.fromisoformat(filed[:10]) - date.fromisoformat(end)).days <= 200
    return f"{value / 1e6:,.0f} {'own' if own else 'cmp'}"


def company_lines(conn: sqlite3.Connection, ticker: str, cik: str) -> list[str]:
    ends = year_ends(conn, cik)
    if not ends:
        return [f"{ticker}: no fiscal-year facts stored"]
    out = [f"{ticker}: {' | '.join(ends)}"]
    found: dict[str, dict[str, str]] = {}
    for tax, tag, end, value, filed in conn.execute(
        "SELECT taxonomy, tag, period_end, value, filed FROM fact WHERE cik = ? AND unit = 'USD' "
        f"AND period_start IS NULL AND period_end IN ({','.join('?' * len(ends))}) "
        "ORDER BY filed, accession",
        (cik, *ends),
    ):
        if tag == MATURITY or (TAGS.search(tag) and not NOT.search(tag)):
            name = tag if tax == "us-gaap" else f"{tax}:{tag}"
            found.setdefault(name, {}).setdefault(end, cell(float(value), end, filed))
    for name in sorted(found):
        out.append(f"  {name}: " + " | ".join(found[name].get(e, "-") for e in ends))
    rou = conn.execute(
        "SELECT period_start, period_end, value, min(filed) FROM fact WHERE cik = ? AND tag = ? "
        "AND period_end >= ? GROUP BY period_start, period_end ORDER BY 2, 1",
        (cik, ROU, ends[-2] if len(ends) > 1 else ends[-1]),
    ).fetchall()
    if rou:
        out.append(
            "  new finance-lease assets: "
            + "; ".join(f"{s}..{e} {float(v) / 1e6:,.0f}" for s, e, v, _ in rou)
        )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "engine.db")
    ap.add_argument("--tickers", help="comma-separated subset (default: watchlist + tracked)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not args.db.exists():
        print(f"FAILED: no database at {args.db}")
        return 1
    sys.path.insert(0, str(ROOT / "scripts"))
    from run_financials import companies

    conn = sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        comps = companies(conn)
        if args.tickers:
            want = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
            if unknown := [t for t in want if t not in comps]:
                print(f"not on the watchlist or tracked: {', '.join(unknown)}")
            comps = {t: comps[t] for t in want if t in comps}
        lines = [f"debt and short-term-investment tags · {len(comps)} companies · $M · 0 requests"]
        for t in sorted(comps):
            lines += company_lines(conn, t, comps[t])
    finally:
        conn.close()
    logs = args.db.resolve().parent.parent / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / f"debt_tags_{datetime.now(UTC):%Y%m%d-%H%M%S}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    print(f"Log written to: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

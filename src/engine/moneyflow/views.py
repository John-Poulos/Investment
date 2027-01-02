"""View models for money flow: the company "Money flow" tab and the theme's spender list.

Labelled "hypothesis, not backtested"; guidance is a forecast, not a commitment. No
cross-company totals (D-M02-5): every spender keeps its own period label, and the theme
list shows each spender's own guided increase (its contribution), never a sum.
"""

from __future__ import annotations

import sqlite3
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from engine.moneyflow import links
from engine.moneyflow.actuals import (
    Actual,
    Book,
    actual_for,
    latest_clause,
    overrides_by_cik,
    recipe_for,
)
from engine.moneyflow.allocation import Window, allocation
from engine.moneyflow.guided import GuidedLine, guided_lines, guided_vs_actual, no_guidance
from engine.moneyflow.stated import stated_for
from engine.sec.xbrl_facts import get_series

QUARTERS_SHOWN = 6


COVER_STEP = 0.10  # ±10%† year-over-year change in the cover sets RISING / FALLING (D-M05-2…6)


@dataclass(frozen=True)
class RpoRow:
    end: str
    value: float
    yoy: float | None
    # M05 Part 1 (`bookings_cover`): RPO ÷ TTM revenue at the same end, in years; None when
    # no TTM revenue ends within ten days of the RPO date (never 0).
    cover: float | None = None
    revenue_ttm: float | None = None
    accession: str = ""
    filed: str = ""
    revenue_ref: tuple[str, str] = ("", "")  # (accession, filed) of the TTM revenue


@dataclass(frozen=True)
class Rpo:
    rows: tuple[RpoRow, ...]
    own_median_yoy: float | None  # the company's own history (never across companies, S79)
    # The latest cover vs the cover a year earlier (350–380 days): None when there is no
    # point a year earlier (`short_history`).
    cover_prior: RpoRow | None = None
    # The tag stopped: the newest RPO ends > 100 days† before the newest stored period
    # (D-M05-29, audit fix AUD-25). The rows stay as history; no current reading is given.
    stale: str | None = None
    # Reported once a year and older than a quarter: still current, labelled (D-M05-33)
    annual: str | None = None

    @property
    def reported(self) -> bool:
        return bool(self.rows)

    @property
    def latest_vs_own(self) -> float | None:
        if self.stale or not self.rows or self.rows[-1].yoy is None or self.own_median_yoy is None:
            return None
        return self.rows[-1].yoy - self.own_median_yoy

    @property
    def cover_change(self) -> float | None:
        last = self.rows[-1] if self.rows else None
        if last is None or last.cover is None or self.cover_prior is None:
            return None
        if not self.cover_prior.cover:
            return None
        return last.cover / self.cover_prior.cover - 1

    @property
    def cover_state(self) -> str | None:
        """RISING / FLAT / FALLING (±10%†), `short_history` with no cover a year earlier,
        None when the latest cover itself is missing or the tag stopped."""
        last = self.rows[-1] if self.rows else None
        if self.stale or last is None or last.cover is None:
            return None
        ch = self.cover_change
        if ch is None:
            return "short_history"
        return "RISING" if ch >= COVER_STEP else "FALLING" if ch <= -COVER_STEP else "FLAT"


RPO_STALE_DAYS = 100  # † as M05's deposits and commitments: about a quarter, plus filing slack
ANNUAL_KEEP_DAYS = 350  # a once-a-year figure lasts until the next annual period (D-M05-33)


def reported_yearly(ends: Iterable[str], fy_ends: Iterable[str]) -> bool:
    """The newest of `ends` falls on a fiscal year end and no other one lies within the year
    before it: the company states the figure in its annual report only."""
    days = sorted(date.fromisoformat(e) for e in set(ends))
    if not days:
        return False
    last = days[-1]
    if not any(abs((last - date.fromisoformat(e)).days) <= 10 for e in fy_ends):
        return False
    return not any(10 < (last - d).days < ANNUAL_KEEP_DAYS for d in days[:-1])


def _newest_period(engine: sqlite3.Connection, cik: str) -> str | None:
    """The newest balance-sheet or revenue period stored for the company."""
    ends = [p.end for p in get_series(engine, cik, "total_assets", "I")]
    for ptype in ("Q", "TTM", "FY"):
        ends += [p.end for p in get_series(engine, cik, "revenue", ptype)]
    return max(ends, default=None)


def _year_before(pts: list, end: str):
    e = date.fromisoformat(end)
    return next((q for q in pts if 350 <= (e - date.fromisoformat(q.end)).days <= 380), None)


def rpo(engine: sqlite3.Connection, cik: str) -> Rpo:
    pts = [p for p in get_series(engine, cik, "rpo", "I") if p.latest.value is not None]
    # TTM revenue at the RPO date; at a fiscal year end the fiscal year is the TTM (annual
    # filers have no quarters to sum).
    ttm = [p for p in get_series(engine, cik, "revenue", "TTM") if p.latest.value]
    ttm += [p for p in get_series(engine, cik, "revenue", "FY") if p.latest.value]
    rows = []
    for i, p in enumerate(pts):
        prior = _year_before(pts[:i], p.end)
        yoy = (p.latest.value / prior.latest.value - 1) if prior and prior.latest.value else None
        e = date.fromisoformat(p.end)
        rev = next((r for r in ttm if abs((date.fromisoformat(r.end) - e).days) <= 10), None)
        rv = float(rev.latest.value) if rev is not None and rev.latest.value > 0 else None
        rows.append(RpoRow(p.end, float(p.latest.value), yoy,
                           float(p.latest.value) / rv if rv else None, rv,
                           p.latest.accession or "", p.latest.filed or "",
                           (rev.latest.accession or "", rev.latest.filed or "") if rv else
                           ("", "")))  # fmt: skip
    history = [r.yoy for r in rows[-9:-1] if r.yoy is not None]
    prior_cover = None
    if rows and rows[-1].cover is not None:
        prior_cover = _year_before([r for r in rows[:-1] if r.cover is not None], rows[-1].end)
    stale = annual = None
    newest = _newest_period(engine, cik)
    if rows and newest:
        gap = (date.fromisoformat(newest) - date.fromisoformat(rows[-1].end)).days
        fy = [p.end for p in get_series(engine, cik, "revenue", "FY")]
        yearly = reported_yearly([r.end for r in rows], fy)
        if yearly and RPO_STALE_DAYS < gap < ANNUAL_KEEP_DAYS:
            annual = f"reported once a year, last at {rows[-1].end}"
        elif gap > RPO_STALE_DAYS:
            stale = f"RPO last tagged {rows[-1].end}, before the newest period ({newest})"
    return Rpo(tuple(rows[-8:]), statistics.median(history) if len(history) >= 3 else None,
               prior_cover, stale, annual)  # fmt: skip


@dataclass(frozen=True)
class ActualRow:
    period: str
    actual: Actual


@dataclass
class CompanyMoneyFlow:
    cik: str
    recipe_label: str
    recipe_source: str
    guided: list[GuidedLine]
    no_guidance: bool
    actuals: list[ActualRow]
    windows: list[Window]
    links: list[sqlite3.Row]
    rpo: Rpo
    supply: list = field(default_factory=list)  # M02 part 5 link passages
    verdicts: dict[str, str] = field(default_factory=dict)


def _quarter_labels(book: Book) -> list[str]:
    """Fiscal labels of the company's latest reported quarters and years, newest first."""
    from engine.calls.transcripts import fiscal_quarter

    pts = [
        p
        for p in book.points("us-gaap:PaymentsToAcquirePropertyPlantAndEquipment")
        + book.points("us-gaap:PaymentsToAcquireProductiveAssets")
        if p.ptype == "Q"
    ]
    labels = []
    for p in sorted(pts, key=lambda p: p.end, reverse=True):
        # the quarter that ended on p.end = the last quarter before the day after it
        fq = fiscal_quarter(date.fromordinal(date.fromisoformat(p.end).toordinal() + 10), book.fye)
        if fq:
            label = f"FY{fq[0]} Q{fq[1]}"
            if label not in labels:
                labels.append(label)
    return labels[:QUARTERS_SHOWN]


def company_view(
    engine: sqlite3.Connection, cik: str, today: date, corpus: sqlite3.Connection | None = None
) -> CompanyMoneyFlow:
    override = overrides_by_cik(engine).get(cik)
    clause = latest_clause(engine, cik)
    recipe = recipe_for(clause, override)
    book = Book(engine, cik)
    stated = stated_for(engine, cik)
    labels = _quarter_labels(book)
    for lbl in list(labels):  # the fiscal years those quarters belong to
        fy = lbl.split()[0]
        if fy not in labels:
            labels.append(fy)
    rows = [ActualRow(lbl, actual_for(book, lbl, clause, override, stated)) for lbl in labels]
    lines = guided_lines(engine, cik, today, corpus, override)
    return CompanyMoneyFlow(
        cik=cik,
        recipe_label=recipe.label,
        recipe_source=recipe.source,
        guided=lines,
        no_guidance=no_guidance(engine, cik),
        actuals=[r for r in rows if r.actual.status != "missing"],
        windows=allocation(engine, cik, clause, override),
        links=links.company_links(engine, cik),
        rpo=rpo(engine, cik),
        supply=supply_rows(engine, cik),
        verdicts={g.period: v for g in lines if (v := guided_vs_actual(g))},
    )


@dataclass(frozen=True)
class SupplyRow:
    other: str
    other_cik: str | None
    role: str  # "supplier to this company" | "customer of this company" | "direction not stated"
    rung: str
    share_pct: float | None
    status: str
    quote: str
    accession: str
    filename: str
    quote_start: int
    filed: str | None
    llm: str | None


def supply_rows(engine: sqlite3.Connection, cik: str) -> list[SupplyRow]:
    """One row per company pair (strongest passage), confirmed first (D-M02-7)."""
    from engine.supply.links import RUNG_ORDER, company_links

    best: dict[str, sqlite3.Row] = {}
    for r in sorted(company_links(engine, cik), key=lambda r: RUNG_ORDER[r["rung"]]):
        best.setdefault(r["pair_key"], r)
    out = []
    for r in best.values():
        me_a = r["a_cik"] == cik
        other, other_cik = (r["b_name"], r["b_cik"]) if me_a else (r["a_name"], r["a_cik"])
        d = r["direction"]
        if d is None:
            role = "direction not stated"
        elif (d == "a_to_b") == me_a:
            role = "customer of this company"  # this company supplies the other
        else:
            role = "supplier to this company"
        llm = (
            f"Gemini: {r['llm_type']} {r['llm_direction'] or ''}".strip() if r["llm_type"] else None
        )
        out.append(SupplyRow(other, other_cik, role, r["rung"],
                             float(r["share_pct"]) if r["share_pct"] is not None else None,
                             r["status"], r["quote"], r["accession"], r["filename"],
                             r["quote_start"], r["filed"], llm))  # fmt: skip
    order = {"confirmed": 0, "candidate": 1, "rejected": 2}
    return sorted(out, key=lambda s: (order[s.status], s.role, s.other))


@dataclass(frozen=True)
class SpenderRow:
    cik: str
    ticker: str
    line: GuidedLine
    contribution: float | None  # guided increase vs last year, own definition (mid / floor)
    quote: str


@dataclass
class ThemeMoneyFlow:
    ranked: list[SpenderRow]
    unranked: list[SpenderRow]
    suppliers: list[tuple[str, str, Rpo]]  # ticker, cik, RPO
    open_links: int


def _ticker(engine: sqlite3.Connection, cik: str) -> str:
    row = engine.execute(
        "SELECT ticker FROM ticker WHERE cik = ? AND valid_to IS NULL "
        "ORDER BY length(ticker), ticker LIMIT 1",
        (cik,),
    ).fetchone()
    return row[0] if row else cik


def theme_view(
    engine: sqlite3.Connection,
    theme_id: int,
    theme_key: str,
    today: date,
    corpus: sqlite3.Connection | None = None,
) -> ThemeMoneyFlow:
    overrides = overrides_by_cik(engine)
    ranked, unranked = [], []
    for cik, link in links.confirmed(engine, theme_id).items():
        ticker = _ticker(engine, cik)
        for g in guided_lines(engine, cik, today, corpus, overrides.get(cik)):
            if g.ended or " Q" in g.period:
                continue  # annual, not yet ended: the money-flow horizon
            base = g.base.shown if g.base else None
            contrib = None
            if base is not None and g.low is not None:
                level = g.low if g.bound == "floor" else (g.low + g.high) / 2
                contrib = level - base
            row = SpenderRow(cik, ticker, g, contrib, link["quote"])
            (ranked if g.ranked else unranked).append(row)
    ranked.sort(key=lambda r: -r.line.rank_value)
    suppliers = []
    tickers = {
        r[0]
        for r in engine.execute(
            "SELECT ticker FROM theme_company WHERE theme_id = ? AND status = 'active'", (theme_id,)
        )
    }
    tickers |= {
        r[0]
        for r in engine.execute(
            "SELECT ticker FROM tier_member WHERE theme_key = ? AND status = 'active'", (theme_key,)
        )
    }
    spender_ciks = {r.cik for r in ranked + unranked}
    for t in sorted(tickers):
        row = engine.execute(
            "SELECT cik FROM ticker WHERE ticker = ? AND valid_to IS NULL", (t,)
        ).fetchone()
        if row and row[0] not in spender_ciks:
            suppliers.append((t, row[0], rpo(engine, row[0])))
    open_links = engine.execute(
        "SELECT count(DISTINCT cik) FROM spender_link WHERE theme_id = ? AND status = 'open'",
        (theme_id,),
    ).fetchone()[0]
    return ThemeMoneyFlow(ranked, unranked, suppliers, open_links)


def money(x: float | None) -> str:
    if x is None:
        return "—"
    sign = "−" if x < 0 else ""
    x = abs(x)
    if x >= 1e9:
        return f"{sign}${x / 1e9:,.2f}B"
    return f"{sign}${x / 1e6:,.0f}M"


def dollars(x: float | int) -> str:
    """Full dollars with commas: 13000000000.0 → $13,000,000,000 (review payloads)."""
    sign = "−" if x < 0 else ""
    return f"{sign}${abs(x):,.0f}"


# Payload keys shown as dollars or as percentages on review items (M02 proposals).
DOLLAR_KEYS = frozenset(
    {"value", "capex", "recipe", "stated", "prior", "base", "contribution", "amount"}
)
RATIO_KEYS = frozenset({"coverage", "share"})
SIGNED_RATIO_KEYS = frozenset({"growth", "gap"})


def payload_value(key: str, v: object) -> object:
    """Display form of one review-payload value; anything else is returned unchanged."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return v
    if key in DOLLAR_KEYS:
        return dollars(v)
    if key in RATIO_KEYS:
        return f"{v:.1%}"
    if key in SIGNED_RATIO_KEYS:
        return f"{v:+.1%}"
    return f"{v:,}" if isinstance(v, int) and abs(v) >= 10_000 else v

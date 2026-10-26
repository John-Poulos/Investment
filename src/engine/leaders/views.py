"""The "Leaders & curve" tab (D-UI-41; M03 Part 1).

Computed on page load with the refresh's own functions (`step.curve_result`), so the tab and
the stored D13 rows read the same; nothing here writes and nothing is fetched. Shown: the
company's mapped curves (type, stage with its year-by-year readings, basis, captive flag,
the stored row), **every disclosed segment and product line** with revenue, growth, dollar
increment and share of company revenue, mapped or not (D32, D-M03-2), the unmapped
candidates with a line to copy into the curve file, the "Open for the owner" list and the
R14 base-rate card (D-M03-7).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from engine.financials import models as models_mod
from engine.leaders import curves as curves_mod
from engine.leaders import stage as st
from engine.leaders import step

YEARS_SHOWN = 5
# Paraphrase of S01 (Bessembinder 2018), not a verbatim quote (D-M03-7, R14).
R14_CARD = (
    "About 4% of US-listed companies created all the net dollar wealth above Treasury bills in "
    "1926–2016; 86 companies created about half of it; most stocks (about 57–58%) trailed "
    "T-bills over their lives (Bessembinder 2018, S01). This is dollar wealth creation, not a "
    "return forecast: a watchlist of today's winners is survivorship, and a curve's stage says "
    "nothing about the odds of being one of the few."
)
LEGEND = (
    "Stages (rule 4, precedence declining > past_inflection > emerging > accelerating > steep): "
    "emerging = small (< 10%† of revenue) or launched < 3 years ago, growing > 40%†; "
    "accelerating = increment and growth rising; steep = increment rising, growth falling; "
    "past_inflection = increment below its peak ≥ 2 years and not rising; declining = revenue "
    "below its peak ≥ 2 years; not_identified = < 3 fiscal years, a new segment, flat (±3%†) "
    "or no stage yet. A changed stage is a first reading until the next year agrees."
)


@dataclass(frozen=True)
class Cell:
    text: str
    title: str = ""


@dataclass(frozen=True)
class YearCell:
    label: str
    revenue: Cell
    growth: str
    increment: str
    stage: str
    held: bool
    why: str


@dataclass
class CurveView:
    label: str
    category: str
    theme: str
    source: str
    type_text: str
    type_why: str
    share: str
    stage: str
    growth: str
    why: str
    first_reading: bool
    basis: str
    captive: str
    notes: list[str]
    years: list[YearCell]  # staged series with each year's reading, oldest first
    stored: str  # newest stored MY curve_stage row
    missing: str = ""
    error: str = ""


@dataclass
class SegRow:
    name: str
    mapped: str  # labels, or ""
    cells: list[Cell]  # revenue per shown year
    growth: str
    increment: str
    share: str
    note: str = ""


@dataclass
class SegTable:
    title: str
    latest: str
    labels: list[str]
    rows: list[SegRow]
    notes: list[str]


@dataclass
class Candidate:
    axis: str
    name: str
    year: str
    revenue: str
    share: str
    growth: str
    snippet: str


@dataclass
class LeadersView:
    ticker: str
    cik: str
    file_path: str
    file_error: str
    curves: list[CurveView]
    tables: list[SegTable]
    company: SegRow | None
    candidates: list[Candidate]
    open: list[str]
    hints: list[str] = field(default_factory=list)
    company_labels: list[str] = field(default_factory=list)
    r14: str = R14_CARD
    legend: str = LEGEND
    no_dims: str = ""


def _cell(p: curves_mod.Point | None, name: str) -> Cell:
    if p is None:
        return Cell("—", "not reported")
    text = f"{p.value / 1e6:,.0f}".replace("-", "−")
    tip = f"{name} {p.label} · {p.concept} · {p.accession} (filed {p.filed})"
    if p.recast:
        text += " recast"
        tip += (f" · first filed {p.first_value / 1e6:,.0f} ({p.first_accession}, "
                f"{p.first_filed})")  # fmt: skip
    return Cell(text, tip)


def _seg_row(s: curves_mod.Series, labels: list[str], company: dict[str, float], mapped: str
             ) -> SegRow:  # fmt: skip
    by = {p.label: p for p in s.points}
    last = s.latest
    g = inc = share = "—"
    if last is not None and len(s.points) >= 2:
        prior = s.points[-2]
        g = st.pct(st.growth(prior.value, last.value))
        inc = st.money(last.value - prior.value)
    if last is not None and company.get(last.label):
        share = f"{last.value / company[last.label]:.1%}"
    note = []
    if s.renamed_from:
        note.append("renamed from " + ", ".join(s.renamed_from))
    if s.new_segment:
        note.append("new segment (first filing after a break)")
    if s.intersegment:
        ext = s.external()
        if ext and last is not None and last.value > 0:
            note.append(f"external {ext[-1].value / last.value:.0%} (intersegment disclosed)")
    return SegRow(s.name, mapped, [_cell(by.get(lab), s.name) for lab in labels], g, inc, share,
                  "; ".join(note))  # fmt: skip


def snippet(ticker: str, member: str, role: str) -> str:
    """A curve-file entry to copy (the owner names the category; D-M03-3)."""
    label = re.sub(r"[^a-z0-9]+", "_", f"{ticker}_{member}".lower()).strip("_")[:40]
    if not label[:1].isalpha():
        label = "c_" + label[:38]
    axis = f'\naxis = "{role}"' if role != "segment" else ""
    return (f'[[curve]]\nticker = "{ticker}"\nmember = "{member}"\nlabel = "{label}"\n'
            f'category = ""  # the owner names it (default: the theme){axis}')  # fmt: skip


def _stored(engine: sqlite3.Connection, cik: str, label: str) -> str:
    row = engine.execute(
        "SELECT as_of, value_text, method FROM signal WHERE cik = ? AND module_id = 'M03' AND "
        "signal = ? AND timeframe = 'MY' ORDER BY as_of DESC LIMIT 1",
        (cik, f"curve_stage.{label}"),
    ).fetchone()
    if row is None:
        return "no stored row yet (the refresh's M03 pass has not run for this curve)"
    text = row["value_text"] or ("missing" if (row["method"] or "").startswith("missing") else "?")
    return f"{text} ({row['as_of']})"


def company_view(
    engine: sqlite3.Connection,
    cik: str,
    ticker: str,
    today: date,
    *,
    cf: curves_mod.CurveFile | None = None,
    mf: models_mod.ModelFile | None = None,
) -> LeadersView:
    cf = cf if cf is not None else curves_mod.load_safe()
    mf = mf if mf is not None else models_mod.load_safe()
    now = datetime.combine(today, datetime.min.time(), UTC)
    day = today.isoformat()
    tables = curves_mod.axis_tables(engine, cik)
    company = curves_mod.company_series(engine, cik, day)
    cache = {cik: (tables, company)}
    entries = cf.for_company(cik, ticker)
    results = [step.curve_result(engine, e, {ticker: cik}, now, mf=mf, cache=cache)
               for e in entries]  # fmt: skip
    crev = {p.label: p.value for p in company.points}
    mapped: dict[tuple[str, str], list[str]] = {}
    for r in results:
        if r.series is not None and r.found is not None:
            mapped.setdefault((r.found.role, r.series.member), []).append(r.entry.label)
    view = LeadersView(ticker, cik, cf.path, cf.error, [], [], None, [],
                       step.open_items(results, cf.error))  # fmt: skip
    view.hints = step.acquisition_hints(engine, cik, company)
    if not step.has_dims(engine, cik):
        view.no_dims = ("No dimensional facts are stored for this company (instance reads "
                        "cover core and promoted names, D-M04-80): only whole-company "
                        "curves.")  # fmt: skip
    for r in results:
        view.curves.append(_curve_view(engine, r))
    labels_all = sorted({p.label for t in tables for s in t.series for p in s.points})
    labels = labels_all[-YEARS_SHOWN:]
    for t in tables:
        rows = [_seg_row(s, labels, crev, ", ".join(mapped.get((t.role, s.member), [])))
                for s in t.series]  # fmt: skip
        view.tables.append(SegTable(t.title, t.latest, labels, rows, t.notes))
        for s, row in zip(t.series, rows, strict=True):
            if row.mapped or s.latest is None:
                continue
            view.candidates.append(Candidate(
                t.title, s.name, s.latest.label, st.money(s.latest.value), row.share, row.growth,
                snippet(ticker, s.name, t.role)))  # fmt: skip
    view.candidates.sort(key=lambda c: -float(c.share.rstrip("%")) if c.share != "—" else 1.0)
    if company.points:
        clabels = labels or [p.label for p in company.points[-YEARS_SHOWN:]]
        view.company_labels = clabels
        own = mapped.get((curves_mod.COMPANY, curves_mod.COMPANY), [])
        view.company = _seg_row(company, clabels, crev, ", ".join(own))
    return view


def _curve_view(engine: sqlite3.Connection, r: step.CurveResult) -> CurveView:
    e = r.entry
    o = r.row("curve_stage")
    stage = o.text if o is not None and o.text else "missing"
    missing = o.missing if o is not None and o.missing else ""
    src = "—"
    if r.found is not None and r.found.series is not None:
        s = r.found.series
        src = ("company revenue" if s.source == curves_mod.COMPANY else
               f"{curves_mod.AXIS_TITLE[s.source].lower()}: {s.name}")  # fmt: skip
    notes = list(r.notes)
    if r.stage is not None:
        notes += r.stage.notes
    if r.series is not None:
        notes += r.series.notes + ([r.series.restart] if r.series.restart else [])
    years = []
    history = r.stage.history if r.stage else []
    for i, (p, h) in enumerate(zip(r.staged, history, strict=False)):
        years.append(YearCell(p.label, _cell(p, e.label), st.pct(h.growth),
                              st.money(h.increment) if h.increment is not None else "—",
                              h.stage, h.raw is None and i >= 2, h.why))  # fmt: skip
    return CurveView(
        label=e.label, category=e.category, theme=e.theme or "—", source=src,
        type_text=r.type_text or "missing", type_why=r.type_why,
        share=f"{r.share:.1%}" if r.share is not None else "—",
        stage=stage, growth=st.pct(r.stage.growth) if r.stage else "—",
        why=r.stage.why if r.stage else (missing or r.error),
        first_reading=bool(r.stage and r.stage.first_reading and not missing),
        basis=r.basis or "—", captive=r.captive, notes=notes,
        years=years[-YEARS_SHOWN:],
        stored=_stored(engine, r.cik, e.label) if r.cik else "—",
        missing=missing, error=r.error,
    )  # fmt: skip

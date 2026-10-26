"""M03 Part 1 inside the refresh and the `curves` script (D-M03-1…12).

`leaders_pass` (local, 0 requests): the refresh hooks it after the M05 and M06 local passes
and before M07 (MVP_PLAN local-step order). Per mapped curve (`config/m03_curves.toml`): the
series (`curves.py`), its stage and type (`stage.py`), and two D13 rows written in one short
transaction per curve (LESSONS: the app writes too):

- `curve_type.<label>`: value = the curve's share of company revenue (fraction, total
  basis), text A / B / n_a / unassigned; info in every timeframe.
- `curve_stage.<label>`: value = latest fiscal-year growth (fraction, on the staged basis:
  external revenue when intersegment revenue is disclosed), text = the stage; MY ✓ at
  "medium until calibrated" (D-M01-8), PT and ST info.

`as_of` = the filing date of the newest deciding annual report, so a rerun on unchanged
facts updates the same rows; `source_ref` = the newest accession "+N"; grade A (filings),
B for an owner type with no filing input (D14). Missing stays missing ("missing: <reason>"),
never zero. Unmapped companies get no rows: the tab shows their segments (D32).
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from engine import m01_rules
from engine.financials import models as models_mod
from engine.financials import stage as m04_stage
from engine.leaders import curves as curves_mod
from engine.leaders import stage as st
from engine.sec.identity import normalize_cik
from engine.signals import Source, write_signal

MODULE = "M03"
ALL = ("MY", "PT", "ST")
INFO = {"curve_type": ALL, "curve_stage": ("PT", "ST")}
MY_ROLE = "MY: medium until calibrated (D-M01-8)"
ACQ_SHARE = 0.10  # † hint only: business-acquisition payments ≥ 10% of company revenue
ACQ_TAGS = ("PaymentsToAcquireBusinessesNetOfCashAcquired", "PaymentsToAcquireBusinessesGross")


@dataclass
class Out:
    signal: str  # curve_type.<label>
    as_of: str
    method: str
    value: float | None = None
    text: str | None = None
    missing: str | None = None
    sources: list[Source] = field(default_factory=list)
    info: tuple[str, ...] = ()
    grade_b: bool = False


@dataclass
class CurveResult:
    entry: curves_mod.CurveEntry
    ticker: str
    cik: str | None
    rows: list[Out] = field(default_factory=list)
    found: curves_mod.Found | None = None
    series: curves_mod.Series | None = None
    basis: str = ""  # external revenue | total revenue | company revenue
    staged: list[curves_mod.Point] = field(default_factory=list)
    stage: st.StageResult | None = None
    type_text: str = ""
    type_why: str = ""
    share: float | None = None  # total basis, latest fiscal year
    company_rev: curves_mod.Point | None = None
    external_share: float | None = None
    captive: str = ""
    cvd: str | None = None
    confirmed: str | None = None
    tag: str | None = None
    notes: list[str] = field(default_factory=list)
    error: str = ""

    def row(self, prefix: str) -> Out | None:
        return next((o for o in self.rows if o.signal.startswith(prefix + ".")), None)


def _tier(engine: sqlite3.Connection, cik: str) -> str:
    r = engine.execute(
        "SELECT tier FROM tier_member WHERE cik = ? AND status = 'active'", (cik,)
    ).fetchone()
    return r[0] if r else ""


def has_dims(engine: sqlite3.Connection, cik: str) -> bool:
    return (
        engine.execute("SELECT 1 FROM fact_dim WHERE cik = ? LIMIT 1", (cik,)).fetchone()
        is not None
    )


def resolve(engine: sqlite3.Connection, entry: curves_mod.CurveEntry, companies: dict[str, str]
            ) -> tuple[str, str | None]:  # fmt: skip
    """(ticker for display, cik or None)."""
    if entry.cik:
        t = entry.ticker or next((k for k, v in companies.items() if v == entry.cik), entry.cik)
        return t, entry.cik
    t = entry.ticker or ""
    if t in companies:
        return t, companies[t]
    from engine.calls.transcripts import symbol_cik

    return t, symbol_cik(engine, t)


def acquisition_hints(engine: sqlite3.Connection, cik: str, company: curves_mod.Series
                      ) -> list[str]:  # fmt: skip
    """Fiscal years whose business-acquisition payments are ≥ 10%† of company revenue: a
    question for the owner (mark the year in the curve file), never applied."""
    out = []
    marks = ",".join("?" * len(ACQ_TAGS))
    for p in company.points[-5:]:
        r = engine.execute(
            f"SELECT max(value) FROM fact WHERE cik = ? AND tag IN ({marks}) "
            "AND period_end = ? AND period_start IS NOT NULL AND julianday(period_end) - "
            "julianday(period_start) BETWEEN 300 AND 380",
            (cik, *ACQ_TAGS, p.end),
        ).fetchone()
        if r and r[0] and p.value > 0 and float(r[0]) >= ACQ_SHARE * p.value:
            out.append(f"{p.label}: business-acquisition payments {st.money(float(r[0]))} = "
                       f"{float(r[0]) / p.value:.0%} of revenue — an acquisition year? "
                       "(mark it in acquisition_years)")  # fmt: skip
    return out


def curve_result(
    engine: sqlite3.Connection,
    entry: curves_mod.CurveEntry,
    companies: dict[str, str],
    now: datetime,
    *,
    mf: models_mod.ModelFile,
    cache: dict | None = None,
) -> CurveResult:
    """One mapped curve: series, stage, type and its two rows (nothing written)."""
    day = now.date().isoformat()
    ticker, cik = resolve(engine, entry, companies)
    r = CurveResult(entry, ticker or entry.who, normalize_cik(cik) if cik else None)
    tsig, ssig = f"curve_type.{entry.label}", f"curve_stage.{entry.label}"
    if r.cik is None:
        r.error = f"{entry.who}: no CIK resolved (not covered; add cik to the curve file)"
        return r
    cache = cache if cache is not None else {}
    if r.cik not in cache:
        cache[r.cik] = (curves_mod.axis_tables(engine, r.cik),
                        curves_mod.company_series(engine, r.cik, day))  # fmt: skip
    tables, company = cache[r.cik]
    found = curves_mod.find(tables, entry, company, has_dims=has_dims(engine, r.cik),
                            tier=_tier(engine, r.cik))  # fmt: skip
    r.found = found
    src_axis = (f"source {found.role or 'unknown'}" + ("" if entry.is_company else
                f" member {found.series.member if found.series else entry.member}"))  # fmt: skip
    head = f"{entry.label}: {src_axis}; category {entry.category}" + (
        f" (theme {entry.theme})" if entry.theme else "")  # fmt: skip
    latest_end = found.series.latest.end if found.series and found.series.latest else None
    r.tag, how = models_mod.route(engine, mf, r.cik, r.ticker, latest_end)
    conf = m04_stage.confirmed(engine, r.cik)
    r.confirmed = conf["confirmed"] if conf else None
    m04 = m01_rules.read_m04(engine, r.cik)
    r.cvd = m04.cvd_state
    cvd_txt = (f"cvd_state {m04.cvd_state} ({m04.cvd.as_of})" if m04.cvd_state else
               f"cvd_state missing: {m04.cvd_missing}")  # fmt: skip
    r.company_rev = company.latest
    if found.series is None:
        why = found.missing
        if entry.type:  # an owner type with no filing input: grade B (D14)
            src = [Source(curves_mod.CURVES_FILE.as_posix(), day, "B", "owner type")]
            r.type_text, r.type_why = entry.type, f"owner type {entry.type} (curve file)"
            r.rows.append(Out(tsig, day, f"{head}; {r.type_why}; no filing input: {why}",
                              text=entry.type, sources=src, info=INFO["curve_type"],
                              grade_b=True))  # fmt: skip
        else:
            r.type_text, r.type_why = "missing", why
            r.rows.append(Out(tsig, day, head, missing=why, info=INFO["curve_type"]))
        r.rows.append(Out(ssig, day, f"{head}; {MY_ROLE}", missing=why, info=INFO["curve_stage"]))
        return r
    s = r.series = found.series
    last = s.latest
    assert last is not None
    by_label = {p.label: p for p in company.points}
    crev = by_label.get(last.label)
    r.company_rev = crev
    if crev is not None and crev.value > 0:
        r.share = last.value / crev.value
    # rule 3: stage on external revenue where intersegment revenue is disclosed
    ext = s.external() if s.source != curves_mod.COMPANY else []
    if ext and ext[-1].label == last.label:
        r.staged, r.basis = ext, "external revenue"
        if last.value > 0:
            r.external_share = ext[-1].value / last.value
            if r.external_share < st.CAPTIVE_EXTERNAL:
                r.captive = (f"captive {1 - r.external_share:.0%} (external "
                             f"{r.external_share:.0%} < {st.CAPTIVE_EXTERNAL:.0%}†)")  # fmt: skip
    else:
        r.staged = s.points
        r.basis = "company revenue" if s.source == curves_mod.COMPANY else "total revenue"
        if s.source != curves_mod.COMPANY:
            r.notes.append("external unknown (no intersegment revenue tagged)")
    shares = {p.label: p.value / by_label[p.label].value for p in r.staged
              if p.label in by_label and by_label[p.label].value > 0}  # fmt: skip
    na = r.tag in ("fund", "asset_treasury")
    res = st.stage_series([(p.label, p.value) for p in r.staged], shares=shares, cvd_state=r.cvd,
                          new_segment=s.new_segment,
                          acquisition=frozenset(entry.acquisition_years))  # fmt: skip
    r.stage = res
    r.type_text, r.type_why = st.curve_type(r.share, r.confirmed, r.tag, entry.type)
    # sources: the latest three staged years (the deciding comparisons) and company revenue
    used = {p.accession: p for p in r.staged[-3:]}
    srcs = [Source(p.accession, p.filed, "A", f"{p.label} {s.name}") for p in used.values()]
    if crev is not None and crev.accession not in used:
        srcs.append(Source(crev.accession, crev.filed, "A", f"{crev.label} company revenue"))
    as_of = r.staged[-1].filed if r.staged else last.filed
    strip = ", ".join(f"{p.label} {st.money(p.value)}" + (" recast" if p.recast else "")
                      for p in r.staged[-5:])  # fmt: skip
    notes = [*s.notes, *r.notes]
    if s.restart:
        notes.append(s.restart)
    if s.renamed_from:
        notes.append("renamed from " + ", ".join(s.renamed_from) + " (series continued)")
    if r.captive:
        notes.append(r.captive)
    # curve_type
    share_txt = (f"share {r.share:.1%} of company revenue {last.label} (total basis)"
                 if r.share is not None else
                 f"share missing: no company revenue for {last.label}")  # fmt: skip
    tmethod = "; ".join((head, r.type_why, share_txt, how,
                         "never typed by listing age (D-M03-5)"))  # fmt: skip
    r.rows.append(Out(tsig, as_of, tmethod, value=round(r.share, 6) if r.share is not None
                      else None, text=r.type_text, sources=srcs,
                      info=INFO["curve_type"]))  # fmt: skip
    # curve_stage
    smethod_parts = [
        head, f"{res.why}", f"basis {r.basis}", f"years {strip}",
        "first reading (until the next year agrees)" if res.first_reading else "",
        *res.notes, cvd_txt, *notes,
        f"† starting values: emerging < {st.EMERGING_SHARE:.0%} of revenue and > "
        f"{st.EMERGING_GROWTH:.0%} growth, flat ±{st.FLAT_BAND:.0%}, captive < "
        f"{st.CAPTIVE_EXTERNAL:.0%} external (D32: tech-derived)", MY_ROLE,
    ]  # fmt: skip
    smethod = "; ".join(x for x in smethod_parts if x)
    if na:
        r.rows.append(Out(ssig, as_of, smethod, missing=f"not applicable ({r.tag})",
                          sources=srcs, info=ALL))  # fmt: skip
    elif res.missing:
        r.rows.append(Out(ssig, as_of, smethod, missing=res.missing, sources=srcs,
                          info=INFO["curve_stage"]))  # fmt: skip
    else:
        g = res.growth
        val = None if g is None or math.isinf(g) else round(g, 6)
        r.rows.append(Out(ssig, as_of, smethod, value=val, text=res.stage, sources=srcs,
                          info=INFO["curve_stage"]))  # fmt: skip
    return r


def write_rows(engine: sqlite3.Connection, r: CurveResult) -> int:
    """Rows written. Caller owns the transaction."""
    if r.cik is None:
        return 0
    n = 0
    for o in r.rows:
        common = dict(engine=engine, cik=r.cik, ticker=r.ticker, module_id=MODULE,
                      signal=o.signal, as_of=o.as_of, info=o.info)  # fmt: skip
        if o.missing is not None:
            n += write_signal(**common, method=o.method, missing=o.missing, sources=o.sources)
        else:
            n += write_signal(**common, method=o.method, value=o.value, value_text=o.text,
                              sources=o.sources)  # fmt: skip
    return n


@dataclass
class LeadersPass:
    results: list[CurveResult]
    written: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    file_error: str = ""
    n_entries: int = 0


def leaders_pass(
    engine: sqlite3.Connection,
    companies: dict[str, str],
    now: datetime,
    *,
    cf: curves_mod.CurveFile | None = None,
    mf: models_mod.ModelFile | None = None,
) -> LeadersPass:
    """M03 Part 1 for every mapped curve (0 requests); one curve's error does not stop the
    others."""
    cf = cf if cf is not None else curves_mod.load_safe()
    mf = mf if mf is not None else models_mod.load_safe()
    lp = LeadersPass([], file_error=cf.error, n_entries=len(cf.entries))
    cache: dict = {}
    for e in cf.entries:
        try:
            r = curve_result(engine, e, companies, now, mf=mf, cache=cache)
            engine.execute("BEGIN")
            try:
                n = write_rows(engine, r)
                engine.execute("COMMIT")
            except Exception:
                engine.execute("ROLLBACK")
                raise
            lp.results.append(r)
            lp.written += n
        except Exception as ex:
            if engine.in_transaction:
                engine.execute("ROLLBACK")
            lp.errors[e.label] = f"{type(ex).__name__}: {ex}"
    return lp


def open_items(results: list[CurveResult], file_error: str = "") -> list[str]:
    """The "Open for the owner" list (D-M03-2: D8's queue in MVP form), answered in the file."""
    out = []
    if file_error:
        out.append(f"curve file rejected, no curve mapped: {file_error}")
    for r in results:
        who = f"{r.ticker} {r.entry.label}"
        if r.error:
            out.append(f"{who}: {r.error}")
            continue
        if r.type_text == "unassigned":
            out.append(f"{who}: type unassigned — {r.type_why} (set type = \"A\" or \"B\" in the "
                       "curve file, or confirm the M04 stage)")  # fmt: skip
        o = r.row("curve_stage")
        if o is not None and o.missing and r.found is not None and r.found.series is None:
            out.append(f"{who}: {o.missing}")
        if r.stage is not None and r.stage.stage == "accelerating":
            out.append(f"{who}: accelerating — new curve or cycle? (cvd_state "
                       f"{r.cvd or 'missing'})")  # fmt: skip
        if r.stage is not None and r.stage.why.startswith("held: cycle"):
            out.append(f"{who}: {r.stage.why}")
        if r.stage is not None and r.stage.missing:
            out.append(f"{who}: {r.stage.missing}")
    return out


def line(r: CurveResult) -> str:
    """One line per curve for the log."""
    if r.error:
        return f"{r.entry.label} ({r.entry.who}): error — {r.error}"
    bits = []
    for o in r.rows:
        name = o.signal.split(".")[0]
        if o.missing is not None:
            bits.append(f"{name} missing: {o.missing}")
            continue
        v = ""
        if o.value is not None:
            v = f" {o.value:.1%}" if name == "curve_type" else f" growth {st.pct(o.value)}"
        bits.append(f"{name} {o.text}{v}")
    extra = []
    if r.stage is not None and r.stage.first_reading:
        extra.append("first reading")
    if r.captive:
        extra.append(r.captive)
    if r.basis:
        extra.append(f"basis {r.basis}")
    return (f"{r.ticker} {r.entry.label} [{r.entry.category}]: " + " · ".join(bits)
            + (f" ({'; '.join(extra)})" if extra else ""))  # fmt: skip


def summary_lines(lp: LeadersPass) -> list[str]:
    states: dict[str, int] = {}
    types: dict[str, int] = {}
    missing = 0
    for r in lp.results:
        for o in r.rows:
            if o.missing is not None:
                missing += 1
            elif o.signal.startswith("curve_stage."):
                states[o.text or "?"] = states.get(o.text or "?", 0) + 1
            else:
                types[o.text or "?"] = types.get(o.text or "?", 0) + 1
    out = [
        f"M03 curves: {lp.n_entries} mapped curve(s); {lp.written} rows written, {missing} "
        "missing rows",
        "  stages: "
        + (", ".join(f"{k} {v}" for k, v in sorted(states.items())) or "none")
        + " · types: "
        + (", ".join(f"{k} {v}" for k, v in sorted(types.items())) or "none"),
        f"  open for the owner: {len(open_items(lp.results, lp.file_error))}",
    ]
    if lp.file_error:
        out.append(f"  curve file rejected, no curve mapped: {lp.file_error}")
    out += [f"  {k}: error — {e}" for k, e in sorted(lp.errors.items())]
    return out


def run_local_part(
    engine: sqlite3.Connection,
    companies: dict[str, str],
    now: datetime,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """The refresh hook (after M05 and M06, before M07). Never fails."""
    t0 = clock()
    try:
        lines = summary_lines(leaders_pass(engine, companies, now))
    except Exception as e:
        if engine.in_transaction:
            engine.execute("ROLLBACK")
        lines = [f"  M03: error — {type(e).__name__}: {e}"]
    return [f"M03 curves — local pass (Part 1, 0 requests) ({clock() - t0:.1f} s):", *lines]

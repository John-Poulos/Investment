"""M03 Leaders & S-curve: one owner script, one subcommand per build part (M03 Parts 1–2).

    uv run python scripts/run_leaders.py curves --no-sec   # Part 1 live check (0 requests)
    uv run python scripts/run_leaders.py --list            # the subcommand table

`curves` (Part 1): reads `config/m03_curves.toml`, computes from stored facts (0 requests;
`--no-sec` is accepted for the D-M04-69 pattern and changes nothing, since the subcommand
never calls SEC) the curve series, `curve_type.<label>` and `curve_stage.<label>` for every
mapped curve, writes them, and logs one line per curve with its year-by-year readings, the
"Open for the owner" list, and for every covered company (watchlist, promoted, tracked) its
stored segment and product members with the latest revenue, growth and share — the names
to use in the curve file (D32: every disclosed segment, mapped or not) — then the brief's
worked-example figures to compare.

`leaders` (Part 2, not built): `leader_rank` and `growth_runs` (CY frames 2019–23,
D-SEC-32).

Takes data/refresh.lock (one data-writing run at a time). Writes
logs/m03_<subcommand>_<YYYYMMDD-HHMMSS>.txt as it goes; the console shows the summary only.
Its own tracebacks go to the log too, so the log is all the owner sends back.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

SUBCOMMANDS = (
    ("curves", "1", "curve_type, curve_stage per mapped curve; every stored segment listed"),
    ("leaders", "2", "leader_rank, growth_runs (CY frames 2019–23)"),
)
BUILT = {"curves"}
SUMMARY_MARK = "=== Summary"
CONSOLE_ALWAYS = ("Log written to:", "FAILED")
# The brief's worked example (docs/mvp/M03_MVP_BRIEF.md; docs/M03_LEADERS.md), to compare.
CHECKPOINTS = (
    ("AMZN aws", "2021–25 $M 62,202 · 80,096 · 90,757 · 107,556 · 128,725; increments 17,894 "
     "(peak) · 10,661 · 16,799 · 21,169 → FY2023 not_identified (one year below the peak), "
     "FY2024 and FY2025 accelerating (not past_inflection: the latest increment rises); share "
     "18.0% of $716,924M → type B (AMZN confirmed mature)"),
    ("NVDA nvda_data_center", "FY2024–26 $B 47.5 · 115.2 · 193.7; increments 32.5 → 67.7 → 78.5, "
     "growth +217% → +142% → +68% → steep; 89.7% of $215.9B, stage open → unassigned; if Data "
     "Center is not a stored member the log says so (map ComputeAndNetworking, labelled)"),
    ("INTC intel_foundry", "2022 → 2023 total 27,491 → 18,910 (−31%), external 474 → 953 "
     "(+101%): staged on external, captive 95%, if the intersegment split is stored, else "
     "\"external unknown\"; series restarts at the FY2024 10-K (segment-set break)"),
    ("INFQ infq", "periods before 2026-02-13 are the spac_shell's: not_identified, unassigned"),
)  # fmt: skip


class Log:
    """Every line goes to the log file; the console shows the "=== Summary" block onward,
    failures and the log path."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(exist_ok=True)
        self._fh = path.open("w", encoding="utf-8")
        self._echo = False

    def __call__(self, *lines: str) -> None:
        for line in lines:
            if line.startswith((SUMMARY_MARK, "FAILED")):
                self._echo = True
            if self._echo or line.startswith(CONSOLE_ALWAYS):
                print(line)
            self._fh.write(line + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


def counts(engine) -> int:
    return engine.execute("SELECT count(*) FROM signal WHERE module_id = 'M03'").fetchone()[0]


def companies(engine) -> dict[str, str]:
    """Covered names: watchlist (core) + active tier members (promoted, tracked)."""
    from engine.calls.transcripts import symbol_cik
    from engine.refresh import load_config
    from engine.themes import tiers

    out: dict[str, str] = {}
    for t in load_config(ROOT / "config" / "watchlist.toml").tickers:
        if cik := symbol_cik(engine, t):
            out[t] = cik
    for m in tiers.members(engine):
        out.setdefault(m.ticker, m.cik)
    return out


def history_lines(r) -> list[str]:
    from engine.leaders import stage as st

    if r.stage is None:
        return []
    out = []
    for p, h in zip(r.staged, r.stage.history, strict=False):
        rec = f" (recast; first filed {st.money(p.first_value)})" if p.recast else ""
        out.append(f"    {h.label}: {st.money(h.value)}{rec}, growth {st.pct(h.growth)}, increment "
                   f"{st.money(h.increment)} → {h.stage}{' (held)' if h.raw is None else ''} — "
                   f"{h.why}")  # fmt: skip
    return out


def segment_lines(engine, ticker: str, cik: str, today: str) -> list[str]:
    """Every stored segment / product member of one company (D32), latest year."""
    from engine.leaders import curves
    from engine.leaders import stage as st

    out = []
    company = curves.company_series(engine, cik, today)
    crev = {p.label: p.value for p in company.points}
    tables = curves.axis_tables(engine, cik)
    if not tables:
        return [f"  {ticker}: no segment or product revenue stored"
                + ("" if company.points else "; no company revenue either")]  # fmt: skip
    for t in tables:
        parts = []
        for s in t.series:
            last = s.latest
            if last is None:
                continue
            share = f" {last.value / crev[last.label]:.0%}" if crev.get(last.label) else ""
            g = (st.pct(st.growth(s.points[-2].value, last.value))
                 if len(s.points) >= 2 else "—")  # fmt: skip
            parts.append(f"{s.name} {last.label} {st.money(last.value)}{share} {g} "
                         f"({len(s.points)} FY)")  # fmt: skip
        out.append(f"  {ticker} {t.role}s ({t.latest}): " + "; ".join(parts))
        out += [f"    {n}" for n in t.notes]
    return out


def run_curves(args, log: Log, folder: Path, engine=None, now: datetime | None = None) -> int:
    """The Part 1 check. `engine` and `now` are injected by tests (never the real DB)."""
    from engine.leaders import curves, step
    from engine.store.db import open_db

    own = engine is None
    engine = engine if engine is not None else open_db("engine", folder)
    now = now or datetime.now(UTC)
    t0 = time.monotonic()
    before = counts(engine)
    comps = companies(engine) if args.companies is None else args.companies
    cf = args.curve_file if getattr(args, "curve_file", None) is not None else curves.load_safe(
        ROOT / "config" / "m03_curves.toml")  # fmt: skip
    if args.tickers:
        wanted = {t.strip().upper() for t in args.tickers.split(",")}
        comps = {t: c for t, c in comps.items() if t in wanted}
        cf = curves.CurveFile(cf.path, tuple(e for e in cf.entries if e.ticker in wanted), cf.error)
    log(f"run_leaders curves · {now:%Y-%m-%d %H:%M} UTC · {len(cf.entries)} mapped curve(s), "
        f"{len(comps)} covered names · 0 requests" + (" · --no-sec" if args.no_sec else ""),
        f"curve file: {cf.path}", "")  # fmt: skip
    if cf.error:
        log(f"curve file rejected, no curve mapped: {cf.error}")
    lp = step.leaders_pass(engine, comps, now, cf=cf)
    log("Per curve (rows, then the year-by-year readings on the staged basis):")
    for r in lp.results:
        log("  " + step.line(r), *history_lines(r))
    for k, e in sorted(lp.errors.items()):
        log(f"  {k}: error — {e}")
    log("", "Open for the owner:")
    log(*([f"  {o}" for o in step.open_items(lp.results, lp.file_error)] or ["  none"]))
    log("", "Stored segment and product members per covered company (latest FY, share of "
        "company revenue, growth; D32 — names for the curve file):")  # fmt: skip
    for t in sorted(comps):
        log(*segment_lines(engine, t, comps[t], now.date().isoformat()))
    log("", "Brief's worked example (compare with the lines above):")
    for who, what in CHECKPOINTS:
        log(f"  {who}: {what}")
    after = counts(engine)
    log("", SUMMARY_MARK)
    log(*step.summary_lines(lp))
    log(f"SEC requests: 0 · other requests: 0 · {time.monotonic() - t0:.1f} s")
    log(f"M03 signal rows added: {after - before:+,} (reruns on unchanged facts update rows)")
    if own:
        engine.close()
    return 0


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("subcommand", nargs="?", choices=[s for s, _, _ in SUBCOMMANDS])
    ap.add_argument(
        "--no-sec",
        action="store_true",
        help="accepted for the D-M04-69 pattern; the curves subcommand never calls SEC",
    )
    ap.add_argument("--tickers", help="comma-separated subset")
    ap.add_argument("--list", action="store_true", help="print the subcommand table")
    args = ap.parse_args(argv)
    args.companies = None
    args.curve_file = None
    if args.list or not args.subcommand:
        for name, part, what in SUBCOMMANDS:
            print(f"{name:8} Part {part:2} {what}" + ("" if name in BUILT else "  (not built)"))
        return 0 if args.list else 2
    if args.subcommand not in BUILT:
        print(f"{args.subcommand}: not built")
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.chdir(ROOT)  # data/, config/ and logs/ are relative to the repo
    from engine.store.db import data_dir

    log = Log(ROOT / "logs" / f"m03_{args.subcommand}_{datetime.now():%Y%m%d-%H%M%S}.txt")
    print(f"run_leaders {args.subcommand}: working; full detail goes to {log.path}")
    try:
        return run_curves(args, log, data_dir())
    except Exception:
        log("FAILED with a traceback:", traceback.format_exc())
        return 1
    finally:
        log(f"Log written to: {log.path}")
        log.close()


def main() -> int:
    if any(a in sys.argv[1:] for a in ("--list", "-h", "--help")) or len(sys.argv) < 2:
        return _main()  # no data touched: no lock needed
    if sys.argv[1] not in BUILT:
        return _main()
    from engine.store.lock import run_script

    return run_script(ROOT, "run_leaders", _main)


if __name__ == "__main__":
    sys.exit(main())

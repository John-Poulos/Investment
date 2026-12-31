"""Nightly SEC refresh entry point (D-SEC-15).

    uv run python scripts/run_refresh.py                 # run now (manual)
    uv run python scripts/run_refresh.py --scheduled     # the 02:00 task
    uv run python scripts/run_refresh.py --if-missed --ask
        # at logon: if the last 02:00 run was missed, ask before catching up (owner choice)

Writes logs/refresh_<YYYYMMDD-HHMMSS>.txt step by step, stores the run in data/engine.db, and
last copies engine.db to the backup folder (config/watchlist.toml `[backup]`, D-STO-41).
Only one SEC-calling process at a time (data/refresh.lock with a heartbeat; a lock whose
process is gone or whose heartbeat stopped is cleared, D-M02-51). The end-of-run box is
shown after the lock is released.
Exit code: 0 ok, 1 partial or failed, 2 another run is in progress, 3 declined/not missed.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEDULED_AT = time(2, 0)  # local time of the nightly task


def price_symbols(engine, report) -> tuple[dict[str, str | None], dict[str, str], list[str]]:
    """(symbols to fetch today, tracked names, tracked over the soft cap): core + promoted,
    then the benchmark SPY with no CIK (D-UI-33), then today's share of the tracked tier."""
    from engine.prices.store import tracked_rotation, with_benchmark

    symbols: dict[str, str | None] = {}
    for ticker, label in report.watchlist.items():
        cik = label.rsplit("(", 1)[-1].rstrip(")") if label.endswith(")") else None
        symbols[ticker] = cik if cik and len(cik) == 10 else None
    symbols = with_benchmark(symbols)
    tracked = {t: c for t, c in report.tracked.items() if t not in symbols}
    today, over = tracked_rotation(engine, tracked)
    return symbols | today, tracked, over


def prices_step(engine, report) -> str:
    """Daily prices after the SEC step (D-UI-2): core + promoted and the benchmark SPY every
    run (D-UI-33), tracked names in a 3-day rotation; at most 40 requests/hour so the app
    keeps 8 (D-M02-12). Never fails the run."""
    from engine.prices.store import refresh_prices
    from engine.prices.tiingo import (
        BATCH_HOURLY_BUDGET,
        BATCH_MIN_INTERVAL_S,
        MissingKey,
        TiingoClient,
        token_from_env,
    )

    try:
        client = TiingoClient(token_from_env(), engine, hourly_budget=BATCH_HOURLY_BUDGET,
                              min_interval_s=BATCH_MIN_INTERVAL_S)  # fmt: skip
    except MissingKey as e:
        return f"\nPrices (Tiingo): skipped — {e}\n"
    symbols, tracked, over = price_symbols(engine, report)
    today = {s: c for s, c in symbols.items() if s in tracked}
    try:
        res = refresh_prices(engine, client, symbols, datetime.now(UTC))
    except Exception as e:  # prices must not break the SEC run report
        return f"\nPrices (Tiingo): error — {type(e).__name__}: {e}\n"
    lines = res.lines()
    if tracked:
        lines.append(
            f"tracked rotation: {len(today)} of {len(tracked)} tracked names today"
            + (f"; over the soft cap (not priced): {', '.join(over)}" if over else "")
        )
    return "\n".join(lines) + "\n"


def companies_of(report) -> dict[str, str]:
    """symbol → cik for core, promoted and tracked names in this run."""
    out: dict[str, str] = {}
    for ticker, label in report.watchlist.items():
        cik = label.rsplit("(", 1)[-1].rstrip(")") if label.endswith(")") else None
        if cik and len(cik) == 10:
            out[ticker] = cik
    return out | {t: c for t, c in report.tracked.items() if t not in out}


def calls_step(engine, corpus, report) -> str:
    """Releases and calls into the guidance ledger; transcripts within 20 Alpha Vantage
    requests a day (D-M02-20). Never fails the run."""
    from engine.calls.alpha_vantage import AlphaVantageClient, MissingKey, key_from_env
    from engine.calls.step import run_calls_step

    client, reason = None, ""
    try:
        client = AlphaVantageClient(key_from_env(), engine)
    except MissingKey as e:
        reason = str(e)
    lines = run_calls_step(engine, corpus, client, companies_of(report), datetime.now(UTC),
                           no_client_reason=reason)  # fmt: skip
    return "\n" + "\n".join(lines) + "\n"


def estimates_step(engine, report) -> str:
    """M08 Part 2: the weekly EARNINGS_ESTIMATES rotation right after the transcripts, ≤ 3
    Alpha Vantage requests a day for the core and promoted names (D-M08-6); a budget stop is
    reported with the names left. Never fails the run."""
    from engine.calls.alpha_vantage import AlphaVantageClient, MissingKey, key_from_env
    from engine.valuation.estimates import run_fetch_part
    from engine.valuation.params import load_safe

    try:
        client, reason = None, ""
        try:
            client = AlphaVantageClient(key_from_env(), engine)
        except MissingKey as e:
            reason = str(e)
        params, _ = load_safe(ROOT / "config" / "valuation.toml")
        comps = {t: c for c, t in core_promoted(report).items()}
        lines = run_fetch_part(engine, client, comps, datetime.now(UTC), params=params,
                               no_client_reason=reason)  # fmt: skip
    except Exception as e:  # must not break the run report
        lines = [f"M08 estimates: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def money_step(client, engine, corpus, report) -> str:
    """Money flow after the calls step (M02 part 3): stated actuals, extension facts,
    allocation coverage, spender links and candidates. Never fails the run."""
    from engine.moneyflow.step import run_money_step

    lines = run_money_step(client, engine, corpus, companies_of(report), datetime.now(UTC))
    return "\n".join(lines) + "\n"


def supply_step(client, engine, corpus, report) -> str:
    """Supplier passages after money flow (M02 part 5): L1 local, L3 and L2 within per-run
    caps; Gemini never runs here. Never fails the run."""
    from engine.supply.step import run_supply_step

    lines = run_supply_step(client, engine, corpus, companies_of(report), datetime.now(UTC))
    return "\n".join(lines) + "\n"


def financing_step(client, engine, corpus, report) -> str:
    """Financing links after suppliers (M02 part 5b): 13F, 13D/13G, text passages within
    per-run caps, credit series alerts. Never fails the run."""
    from engine.financing.step import run_financing_step

    lines = run_financing_step(client, engine, corpus, companies_of(report), datetime.now(UTC))
    return "\n".join(lines) + "\n"


def news_step(engine, corpus, report) -> str:
    """News after financing (M02 part 7a): IR RSS, trade press, 8-K releases, Finnhub
    (Massive backup), first mentions, last week's news item. Never fails the run."""
    from engine.news.step import run_news_step
    from engine.news.vendors import key_from_env

    rep = run_news_step(engine, corpus, companies_of(report), datetime.now(UTC),
                        finnhub_key=key_from_env("FINNHUB_API_KEY"),
                        massive_key=key_from_env("MASSIVE_API_KEY"))  # fmt: skip
    return "\n" + "\n".join(rep.lines) + "\n"


def official_step(engine, report) -> str:
    """Official feeds after news (M02 part 7b): Federal Register, Congress.gov, USAspending,
    arXiv, each within its own slice of a ~3-minute budget. Never fails the run."""
    from engine.news.vendors import key_from_env
    from engine.official.step import run_official_step

    rep = run_official_step(engine, companies_of(report), datetime.now(UTC),
                            congress_key=key_from_env("CONGRESS_API_KEY"))  # fmt: skip
    return "\n" + "\n".join(rep.lines) + "\n"


def financials_sec_step(client, engine, report, corpus=None) -> str:
    """M04 SEC part after the official feeds (M04_BUILD_LOG logon constraints, D-M04-70):
    per-new-filing work only (Part 1a: R1 cover pages of new annual reports and of a
    multi-class filer's 10-Qs; Part 2: a confirmed peer's companyfacts when the daily index
    showed its new periodic filing; Part 3: a new 8-K's text when its item class needs it).
    Never fails the run."""
    from engine.financials.step import run_sec_part

    try:
        lines = run_sec_part(client, engine, companies_of(report), datetime.now(UTC),
                             corpus=corpus)  # fmt: skip
    except Exception as e:  # must not break the run report
        lines = [f"M04 financials — SEC part: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_local_step(engine, corpus, report) -> str:
    """M04 local pass after prices, also when prices are skipped (0 SEC requests):
    filing status from the calendar for every covered company (D-M04-61). Never fails."""
    from engine.financials.step import run_local_part

    try:
        lines = run_local_part(engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 financials — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_units_sec_step(client, engine, corpus, report) -> str:
    """M04 Part 7a SEC part, right after the other M04 SEC work (D-M04-42, -70): the
    instance of each new 10-K/10-Q (extension and dimensional facts, one read) and the
    EX-99.2 of each new earnings 8-K, core and promoted names only. Never fails the run."""
    from engine.financials.units_step import run_sec_part

    try:
        lines = run_sec_part(client, engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 units — SEC part: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_units_local_step(engine, corpus, report) -> str:
    """M04 Part 7a local pass (0 SEC requests): unit KPIs from newly stored documents and
    `m04_unit_kpi` items for category breaks. Never fails the run."""
    from engine.financials.units_step import run_local_part

    try:
        lines = run_local_part(engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 units — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_gate_text_local_step(engine, corpus, report) -> str:
    """M04 Part 4b-lite local pass (0 SEC requests), right before the Part 4a gate pass so
    the gate reads fresh text classes: going-concern and covenant sentences of newly stored
    periodic text, `gc_language` / `covenant_status`, text alerts and reviews (D-M04-34,
    -71). Never fails the run."""
    from engine.financials.gate_text_step import run_local_part

    try:
        lines = run_local_part(engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 gate text — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_gate_local_step(engine, report) -> str:
    """M04 Part 4a local pass (0 SEC requests), after the other M04 local work so filing
    status, filing events and the latest closes are current: the survival gate, distress
    score and debt rows for every covered company; `m04_gate_fail` alerts (D-M04-61, -71).
    Never fails the run."""
    from engine.financials.gate_step import run_local_part

    try:
        lines = run_local_part(engine, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 survival gate — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_quality_local_step(engine, corpus, report) -> str:
    """M04 Part 6 local pass (0 SEC requests): earnings-quality scores, estimate changes and
    recurring charges from stored facts and text; `m04_mscore` / `m04_estimate` items (group
    7, capped). Never fails the run."""
    from engine.financials.quality_step import run_local_part

    try:
        lines = run_local_part(engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 earnings quality — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def financials_cvd_local_step(engine, report) -> str:
    """M04 Part 8a local pass (0 SEC requests), after the gate and quality local passes so
    filing status, the gate and the latest facts are current: the CvD grid, its state and
    the M01 reading for every covered company; `m04_cvd` items (group 2, capped; D-M04-56,
    -58, -61). Never fails the run."""
    from engine.financials.cvd_step import run_local_part

    try:
        companies = companies_of(report) if report is not None else {}
        lines = run_local_part(engine, companies, datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M04 CvD — local pass (Part 8a): error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def future_spend_local_step(engine, report) -> str:
    """M05 Part 1 local pass after the M04 local steps (0 requests; MVP_PLAN local-step
    order: capex_split and cvd_state are current): capex_demand, growth_capex_roic and
    bookings_cover for every covered name (D-M05-1…13). Never fails the run."""
    from engine.future_spend.step import run_local_part

    try:
        lines = run_local_part(engine, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M05 future spend — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def future_spend_commitments_local_step(engine, corpus, report) -> str:
    """M05 Part 2 local pass right after Part 1's (0 requests): the commitment text finder
    over stored 10-K / 10-Q text, the purchase-obligation tags and commitment_cover for every
    covered name (D-M05-18…). Never fails the run."""
    from engine.future_spend.commit_step import run_local_part

    try:
        lines = run_local_part(engine, corpus, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M05 commitments — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def moat_local_step(engine, report) -> str:
    """M06 Part 1 local pass after M05 and before M03 (0 requests; MVP_PLAN local-step
    order): moat_quant, moat_verdict and moat_gate for every covered name, and the
    m06_verdict setup / re-open items outside M04's cap (D-M06-1…8). Never fails the run."""
    from engine.moat.step import run_local_part

    try:
        lines = run_local_part(engine, companies_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M06 moat — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def ownership_local_step(engine, report) -> str:
    """M07 Part 1 local pass after the M04 local steps (0 SEC requests; MVP_PLAN refresh
    order): 4/A links, CMP classes and the per-day buy / sale rows for companies with newly
    stored Form 4s (or on 1 January), net flow for every core and promoted company, insider-buy
    alerts (D-M07-2). The Form 4s themselves arrive in the SEC step. Never fails the run."""
    from engine.ownership.step import run_local_part

    try:
        comps = {t: c for c, t in core_promoted(report).items()}
        lines = run_local_part(engine, comps, datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M07 insiders — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def managers_sec_step(client, engine, report) -> str:
    """M07 Part 2 SEC part after the M04 SEC parts (D-SEC-28): followed managers whose new
    13F-HR the daily index listed — 1 submissions request + 3 per filing, 0 when none.
    Never fails the run."""
    from engine.ownership.managers import run_sec_part

    try:
        lines = run_sec_part(client, engine, ours_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M07 followed managers — SEC part: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def managers_local_step(engine, report) -> str:
    """M07 Part 2 local pass after the insiders pass (0 SEC requests): `followed_manager_13f`
    for every covered company when a followed manager's stored 13F rows changed. Never fails."""
    from engine.ownership.managers import run_local_part

    try:
        lines = run_local_part(engine, ours_of(report), datetime.now(UTC))
    except Exception as e:  # must not break the run report
        lines = [f"M07 followed managers — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def ours_of(report) -> dict[str, str]:
    """cik → ticker of the core, promoted and tracked names (the 13F keep-filter's companies)."""
    out: dict[str, str] = {}
    for ticker, cik in companies_of(report).items():
        out.setdefault(cik, ticker)
    return out


def valuation_local_step(engine, report) -> str:
    """M08 Part 1 local pass after the M07 steps and before M09 (0 requests; MVP_PLAN refresh
    order): every standard valuation row, the cyclical flag, the headline and its own-history
    percentile for every covered name, one row set per completed week (D-M08-8). Never fails."""
    from engine.valuation.params import load_safe
    from engine.valuation.step import run_local_part

    try:
        params, note = load_safe(ROOT / "config" / "valuation.toml")
        lines = run_local_part(engine, companies_of(report), datetime.now(UTC), params=params,
                               params_note=note)  # fmt: skip
    except Exception as e:  # must not break the run report
        lines = [f"M08 valuation — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def technicals_local_step(engine, report, corpus=None) -> str:
    """M09 Part 1 local pass (0 requests beyond SPY's daily price in `prices_step`), after
    the M04 local passes so the gate, filing status and CvD are current: band_z, price_band,
    trend_state, mom_12_1 and rev_1m for every covered name (D-M09-1…9). Never fails."""
    from engine.technicals.params import load_safe
    from engine.technicals.step import run_local_part

    try:
        params, note = load_safe(ROOT / "config" / "technicals.toml")
        lines = run_local_part(engine, companies_of(report), datetime.now(UTC), params=params,
                               params_note=note, corpus=corpus)  # fmt: skip
    except Exception as e:  # must not break the run report
        lines = [f"M09 technicals — local pass: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def backup_step(engine, folder, config: Path) -> str:
    """The day's checked copy of engine.db, last and under the refresh lock (D-STO-41).
    Never fails the run."""
    from engine.store.backup import backup_engine, settings

    try:
        dest, keep, note = settings(config, folder / "backups")
        res = backup_engine(engine, dest, datetime.now().date(), keep)
        lines = res.lines() + ([f"  {note}"] if note else [])
    except Exception as e:  # must not break the run report
        lines = [f"Backup of engine.db: error — {type(e).__name__}: {e}"]
    return "\n" + "\n".join(lines) + "\n"


def seasonal_step(engine, corpus, report, background: bool):
    """D-M02-51: a due seasonal pass is mined here, locally (no SEC), and a background run
    then asks Yes/No after releasing the lock. Manual runs and a pass declined today get
    the reminder line only. Returns (report text, Prepared or None). Never fails the run."""
    from engine.themes import season_pass, seasonal

    today = datetime.now(UTC).date()
    line = seasonal.reminder(engine, today)
    if not line:
        return "", None
    s = seasonal.due(engine, today)
    declined = engine.execute("SELECT detail FROM refresh_state WHERE name = 'seasonal_declined'"
                              ).fetchone()  # fmt: skip
    if not background or s is None or (declined and declined[0] == f"{s.key}:{today}"):
        return f"\n{line}\n", None
    try:
        prep = season_pass.prepare(engine, corpus, s, core_promoted(report), datetime.now(UTC))
    except Exception as e:  # mining must not break the refresh report
        return f"\n{line}\nseasonal mining failed: {type(e).__name__}: {e}\n", None
    return (
        f"\n{line}\nSeasonal pass {s.key}: {prep.candidates} candidate phrases mined; "
        f"testing needs about {prep.requests:,} SEC requests (~{prep.minutes} min)\n"
    ), prep


def core_promoted(report) -> dict[str, str]:
    """cik → ticker of the core and promoted names (the companies mined, D-M02-52 (1))."""
    out: dict[str, str] = {}
    for ticker, label in report.watchlist.items():
        cik = label.rsplit("(", 1)[-1].rstrip(")") if label.endswith(")") else None
        if cik and len(cik) == 10:
            out.setdefault(cik, ticker)
    return out


def ask_and_run_season(engine, folder, prep, summary: str | None) -> None:
    """After the lock is released: one Yes/No box (the waiting summary inside it). Yes runs
    the pass now under the lock; No is remembered for today and the reminder stays."""
    from engine.store.lock import LockBusy, run_lock

    text = prep.question() + (f"\n\n{summary}" if summary else "")
    if not ask_yes_no("Investment engine — seasonal pass", text):
        engine.execute(
            "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES "
            "('seasonal_declined', 'owner', ?, ?) ON CONFLICT (name) DO UPDATE SET "
            "fetched_at = excluded.fetched_at, detail = excluded.detail",
            (datetime.now(UTC).isoformat(timespec="seconds"),
             f"{prep.season.key}:{datetime.now(UTC).date()}"),
        )  # fmt: skip
        return
    try:
        with run_lock(folder / "refresh.lock", "run_refresh (seasonal pass)"):
            last = run_season(engine, folder, prep)
    except LockBusy as e:
        last = f"The seasonal pass did not start: {e}."
    show_info("Investment engine — seasonal pass", last)


def run_season(engine, folder, prep) -> str:
    from engine.sec.client import SecClient, user_agent_from_env
    from engine.store.db import open_db
    from engine.store.http import SqliteCache, SqliteFetchLog
    from engine.themes import season_pass, seasonal

    corpus = open_db("corpus", folder, check_same_thread=False)
    try:
        client = SecClient(user_agent_from_env(), cache=SqliteCache(corpus),
                           log=SqliteFetchLog(engine))  # fmt: skip
        comps = season_pass.core_and_promoted(engine, ROOT / "config" / "watchlist.toml")
        lines = season_pass.run_pass(client, engine, corpus, prep.season, comps,
                                     datetime.now(UTC), seasonal.Budget())  # fmt: skip
    finally:
        corpus.close()
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    out = logs / f"seasonal_{datetime.now():%Y%m%d-%H%M%S}.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    done = next((x.strip() for x in lines if x.strip().startswith(("season ", "STOPPED", "Not "))),
                "finished")  # fmt: skip
    return (
        f"Seasonal pass {prep.season.key}: {done}\n\nNew proposals wait on the Themes page "
        f"and in the review queue.\nLog: {out}"
    )


def last_scheduled_slot(now_local: datetime) -> datetime:
    slot = now_local.replace(hour=SCHEDULED_AT.hour, minute=SCHEDULED_AT.minute, second=0,
                             microsecond=0)  # fmt: skip
    return slot if now_local >= slot else slot - timedelta(days=1)


def ask_yes_no(title: str, text: str) -> bool:
    """Windows Yes/No box (stdlib ctypes). Elsewhere, or if it cannot be shown: no."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        mb_yesno, mb_icon_question, mb_topmost, idyes = 0x04, 0x20, 0x40000, 6
        flags = mb_yesno | mb_icon_question | mb_topmost
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags) == idyes
    except Exception:
        return False


def show_info(title: str, text: str) -> None:
    """Windows OK box (stdlib ctypes); silently skipped elsewhere or on failure."""
    if os.name != "nt":
        return
    try:
        import ctypes

        flags = 0x0 | 0x40 | 0x40000  # MB_OK | MB_ICONINFORMATION | MB_TOPMOST
        ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:
        return


def m04_event_alerts(engine) -> list[str]:
    """M04 filing events first seen in the last 24 hours (D-M04-77). Never fails."""
    try:
        from engine.financials.events import alert_lines

        since = (datetime.now(UTC) - timedelta(hours=24)).isoformat(timespec="seconds")
        return alert_lines(engine, since)
    except Exception:
        return []


def m04_gate_alerts(engine) -> list[str]:
    """`m04_gate_fail` items opened in the last 24 hours (D-M04-71 alerts). Never fails."""
    try:
        from engine.financials.gate_step import recent_alerts

        return recent_alerts(engine, datetime.now(UTC))
    except Exception:
        return []


def m07_buy_alerts(engine) -> list[str]:
    """Opportunistic and unclassified insider buys first seen in the last 24 hours (M01 rule
    6, D-M07-2). Never fails."""
    try:
        from engine.ownership.step import recent_alerts

        return recent_alerts(engine, datetime.now(UTC))
    except Exception:
        return []


def waiting_summary(engine, report=None) -> str | None:
    """What waits for the owner after a run (D-M02-12): review items, downloads, overflow."""
    from engine.themes.proposals import overflow

    rows = dict(engine.execute(
        "SELECT kind = 'm02_ir_download', count(*) FROM review_queue WHERE resolved_at IS NULL "
        "GROUP BY kind = 'm02_ir_download'").fetchall())  # fmt: skip
    downloads, reviews, waiting = rows.get(1, 0), rows.get(0, 0), len(overflow(engine))
    alerts = m04_event_alerts(engine)
    gate_alerts = m04_gate_alerts(engine)
    buys = m07_buy_alerts(engine)
    from engine.refresh import behind

    unread = behind(report) if report is not None else ""
    if not (downloads or reviews or waiting or alerts or gate_alerts or buys or unread):
        return None
    parts = []
    if unread:  # D-SEC-36: what follows may miss filings
        parts.append(f"{unread}. Filings after that day are not in yet; the next run asks again.")
    if buys:  # M07 (M01 rule 6): every opportunistic / unclassified buy, uncapped
        parts.append("M07 insider buys (alerts):\n" + "\n".join(f"  {a}" for a in buys[:8])
                     + (f"\n  … {len(buys) - 8} more on the Insiders tab"
                        if len(buys) > 8 else ""))  # fmt: skip
    if gate_alerts:  # D-M04-71: survival-gate fails and incompletes, uncapped
        parts.append("M04 survival gate (alerts):\n" + "\n".join(f"  {a}" for a in gate_alerts[:8])
                     + (f"\n  … {len(gate_alerts) - 8} more on the Financials tab"
                        if len(gate_alerts) > 8 else ""))  # fmt: skip
    if alerts:  # D-M04-77: every new 8-K event, uncapped
        parts.append("M04 filing events (new):\n" + "\n".join(f"  {a}" for a in alerts[:12])
                     + (f"\n  … {len(alerts) - 12} more on the Financials tab"
                        if len(alerts) > 12 else ""))  # fmt: skip
    if downloads:
        parts.append(f"{downloads} call document(s) to download")
    if reviews:
        parts.append(f"{reviews} review item(s) open")
    if waiting:
        parts.append(f"{waiting} M02 proposal(s) waiting for next week's queue")
    lines = "\n".join(parts)
    return f"The refresh finished.\n\n{lines}\n\nOpen the app: Review queue."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scheduled", action="store_true", help="run as the nightly task")
    parser.add_argument("--if-missed", action="store_true",
                        help="only run if the last scheduled run was missed")  # fmt: skip
    parser.add_argument("--ask", action="store_true", help="ask before running (with --if-missed)")
    parser.add_argument("--config", default=str(ROOT / "config" / "watchlist.toml"))
    parser.add_argument("--skip-prices", action="store_true",
                        help="SEC step only (quick checks during development)")  # fmt: skip
    args = parser.parse_args()

    os.chdir(ROOT)  # data/ and logs/ are relative to the repo
    sys.path.insert(0, str(ROOT / "src"))
    from engine.refresh import last_success
    from engine.store.db import data_dir, open_db

    folder = data_dir()
    engine = open_db("engine", folder)
    if args.if_missed:
        slot = last_scheduled_slot(datetime.now())
        last = last_success(engine)
        last_local = (
            datetime.fromisoformat(last).astimezone().replace(tzinfo=None) if last else None
        )
        if last_local is not None and last_local >= slot - timedelta(minutes=5):
            return 3  # not missed: the scheduled run happened
        when = last_local.strftime("%Y-%m-%d %H:%M") if last_local else "never"
        slot_key = slot.isoformat(timespec="minutes")
        declined = engine.execute(
            "SELECT detail FROM refresh_state WHERE name = 'missed_declined'"
        ).fetchone()
        if args.ask and declined and declined[0] == slot_key:
            return 3  # owner said no for this slot; ask again after the next scheduled night
        if args.ask and not ask_yes_no(
            "Investment engine",
            f"The nightly SEC refresh scheduled for {slot:%Y-%m-%d %H:%M} did not run "
            f"(last successful run: {when}).\n\nRun the catch-up now? It reads SEC's daily "
            "index for the missed days and updates the watchlist companies.",
        ):
            engine.execute(
                "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) "
                "VALUES ('missed_declined', 'owner', ?, ?) ON CONFLICT (name) DO UPDATE SET "
                "fetched_at = excluded.fetched_at, detail = excluded.detail",
                (datetime.now(UTC).isoformat(timespec="seconds"), slot_key),
            )
            return 3

    from engine.store.lock import LockBusy, run_lock

    try:
        with run_lock(folder / "refresh.lock", "run_refresh"):
            code, summary, prep = _run(args, engine, folder)
    except LockBusy as e:
        print(f"Not starting a second run: {e}.")
        return 2
    # after the lock is released: a waiting box must not hold it (D-M02-51)
    if prep is not None and prep.candidates:
        ask_and_run_season(engine, folder, prep, summary)
    elif summary:
        show_info("Investment engine", summary)
    return code


def _run(args, engine, folder):
    from engine.refresh import load_config, run_refresh
    from engine.run_log import RunLog
    from engine.sec.client import SecClient, user_agent_from_env
    from engine.store.db import open_db
    from engine.store.http import SqliteCache, SqliteFetchLog

    corpus = open_db("corpus", folder, check_same_thread=False)
    client = SecClient(user_agent_from_env(), cache=SqliteCache(corpus),
                       log=SqliteFetchLog(engine))  # fmt: skip
    trigger = "missed-run prompt" if args.if_missed else (
        "scheduled" if args.scheduled else "manual")  # fmt: skip
    out = ROOT / "logs" / f"refresh_{datetime.now():%Y%m%d-%H%M%S}.txt"
    background = args.scheduled or args.if_missed
    prep = None
    try:
        report = run_refresh(client, engine, corpus, load_config(Path(args.config)),
                             datetime.now(UTC), trigger=trigger, steps_follow=True)  # fmt: skip
    except Exception:  # the row is stored as failed; leave a report and a backup too
        text = f"Nightly SEC refresh ({trigger}) — status failed\n\n{traceback.format_exc()}"
        text += backup_step(engine, folder, Path(args.config))
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(text)
        corpus.close()
        return 1, None, None
    log = RunLog(engine, report, out)
    try:
        prep = _steps(args, client, engine, corpus, report, log, background)
    except Exception as exc:  # each step guards itself; this is the last resort
        log.crashed(exc)
    log.finish(datetime.now(UTC))  # before the backup, so the copy holds the finished run
    log += backup_step(engine, folder, Path(args.config))
    log.finish(datetime.now(UTC))
    print(log.text())
    print(f"Report NOT written to {out}: {log.unwritten}" if log.unwritten
          else f"Report written to: {out}")  # fmt: skip
    corpus.close()
    # background runs tell the owner what waits — shown by main() after the lock is released
    summary = waiting_summary(engine, report) if background else None
    return (0 if report.status == "ok" else 1), summary, prep


def _steps(args, client, engine, corpus, report, log, background):
    """The passes after the SEC part, in order (MVP_PLAN local-step order). Returns the
    prepared seasonal pass, if one is due."""
    calls = calls_step(engine, corpus, report)
    log += calls
    calls = log  # from here every `+=` stores the step and rewrites the report file
    calls += estimates_step(engine, report)  # M08 Part 2: Alpha Vantage after transcripts
    calls += money_step(client, engine, corpus, report)
    calls += supply_step(client, engine, corpus, report)
    calls += financing_step(client, engine, corpus, report)
    calls += news_step(engine, corpus, report)
    calls += official_step(engine, report)
    calls += financials_sec_step(client, engine, report, corpus)
    calls += financials_units_sec_step(client, engine, corpus, report)
    calls += managers_sec_step(client, engine, report)  # M07 Part 2: new 13F-HRs only
    season_text, prep = seasonal_step(engine, corpus, report, background)
    calls += season_text
    skipped = "\nPrices (Tiingo): skipped (--skip-prices)\n"
    calls += skipped if args.skip_prices else prices_step(engine, report)
    prices = calls
    prices += financials_local_step(engine, corpus, report)
    prices += financials_units_local_step(engine, corpus, report)
    prices += financials_gate_text_local_step(engine, corpus, report)
    prices += financials_gate_local_step(engine, report)
    prices += financials_quality_local_step(engine, corpus, report)
    prices += financials_cvd_local_step(engine, report)
    prices += future_spend_local_step(engine, report)  # M05 after M04, before M07
    prices += future_spend_commitments_local_step(engine, corpus, report)  # M05 Part 2
    prices += moat_local_step(engine, report)  # M06 Part 1 after M05, before M03
    prices += ownership_local_step(engine, report)  # M07 after the M04 local steps
    prices += managers_local_step(engine, report)  # M07 Part 2 (followed managers)
    prices += valuation_local_step(engine, report)  # M08 Part 1 after M07, before M09
    prices += technicals_local_step(engine, report, corpus)  # 6-K releases read from corpus
    return prep


if __name__ == "__main__":
    sys.exit(main())

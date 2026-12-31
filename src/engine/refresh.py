"""Nightly refresh (M00_STORAGE refresh jobs; D-SEC-15).

One run:
1. Resolve the watchlist tickers (config/watchlist.toml). Unresolved tickers are
   reported every run and kept.
2. Read SEC's daily index (master.YYYYMMDD.idx) for every business day since the
   last day fully processed, plus the previous day again (late Form 4s). Running
   late or missing nights loses nothing: the next run catches up.
3. For each watchlist company that filed (and each company seen for the first
   time, which is backfilled): filing index, events, Form 4s, XBRL facts and the
   documents of new 10-K / 10-Q / 8-K filings.
4. Write a run report (also stored in refresh_run) listing new filings, notable
   events, insider transactions, failures and unresolved tickers.

A daily index that is not found is written off (`no_index`) at once on a US federal
holiday; any other missing day stays pending and is asked again on every run for 30
calendar days, then written off with a line in the report (D-SEC-33). Each day's status
is stored as it is decided, together with the filings it matched: those wait in
`refresh_state` (`refresh_todo:<cik>`) until their company was processed without a
failure, so a run that stops loses nothing and a failed step is retried (D-SEC-34).
A throttle from SEC stops the run; every step is safe to repeat.
"""

from __future__ import annotations

import json
import sqlite3
import tomllib
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from engine.calendars import federal_holiday, market_date
from engine.index_days import (
    LIST_STATE,
    TODO_STATE,
    known_through,
    read_through,
    up_to_date,
)
from engine.sec.client import SecClient, iso
from engine.sec.documents import ingest_filing
from engine.sec.events import build_events, events
from engine.sec.identity import load_entity, normalize_cik, resolve
from engine.sec.insiders import record_coverage, sync_insiders
from engine.sec.results import Failed, NotFound, Ok, Result
from engine.sec.submissions import (
    earnings_releases,
    filing_by_accession,
    stored_filings,
    sync_filings,
)
from engine.sec.xbrl_facts import REFRESH_FORMS, XBRL_6K_FORMS, forces_facts, sync_facts
from engine.themes import proposals, tiers

DAILY_INDEX_URL = "https://www.sec.gov/Archives/edgar/daily-index/{year}/QTR{q}/master.{ymd}.idx"
INDEX_COLUMNS = "CIK|Company Name|Form Type|Date Filed|"
RETRY_DAYS = 30  # a filing whose step keeps failing is given up after this many days
# Forms that force a facts sync (SB.11): periodic forms incl. transition reports; a 6-K
# forces one only when its filing row says it carries XBRL (`facts_due`).
FACT_FORMS = set(REFRESH_FORMS)


def facts_due(engine: sqlite3.Connection, entries: list[IndexEntry]) -> bool:
    """A new filing in today's index that forces a companyfacts sync. Read after the
    filing index sync, so a 6-K's `is_xbrl` flag is known (GFS: a 6-K without XBRL
    waits for the 7-day backstop)."""
    for e in entries:
        if e.form in FACT_FORMS:
            return True
        if e.form in XBRL_6K_FORMS:
            row = engine.execute(
                "SELECT is_xbrl FROM filing WHERE accession = ?", (e.accession,)
            ).fetchone()
            if row is not None and forces_facts(e.form, row["is_xbrl"]):
                return True
    return False


# --- Config --------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    tickers: tuple[str, ...]
    form4_years: int = 4  # D-M07-1, D-SEC-27: CMP needs 3 prior calendar years
    earnings_8k: int = 4
    latest_annual: bool = True
    latest_quarterly: bool = True
    document_forms: tuple[str, ...] = ("10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A")
    recheck_days: int = 1
    missing_days: int = 30  # a missing index is asked again this many calendar days


def load_config(path: Path) -> Config:
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    tickers = tuple(dict.fromkeys(t.strip().upper() for t in raw["watchlist"]["tickers"]))
    backfill, nightly = raw.get("backfill", {}), raw.get("nightly", {})
    return Config(
        tickers=tickers,
        form4_years=int(backfill.get("form4_years", Config.form4_years)),
        earnings_8k=int(backfill.get("earnings_8k", 4)),
        latest_annual=bool(backfill.get("latest_annual", True)),
        latest_quarterly=bool(backfill.get("latest_quarterly", True)),
        document_forms=tuple(nightly.get("document_forms", Config.document_forms)),
        recheck_days=int(nightly.get("recheck_days", 1)),
        missing_days=int(nightly.get("missing_days", Config.missing_days)),
    )


# --- Daily index ---------------------------------------------------------------


@dataclass(frozen=True)
class IndexEntry:
    cik: str
    company: str
    form: str
    filed: str
    accession: str


def index_url(day: date) -> str:
    q = (day.month - 1) // 3 + 1
    return DAILY_INDEX_URL.format(year=day.year, q=q, ymd=day.strftime("%Y%m%d"))


def parse_master_index(text: str) -> list[IndexEntry]:
    """Rows of a master.idx file: CIK|Company Name|Form Type|Date Filed|Filename."""
    lines = text.splitlines()
    head = next((i for i, x in enumerate(lines) if x.startswith(INDEX_COLUMNS)), None)
    if head is None or not "".join(lines[head + 1 : head + 2]).startswith("-----"):
        raise ValueError("not a daily index (no column header and separator)")
    start = head + 2
    out = []
    for line in lines[start:]:
        parts = line.split("|")
        if len(parts) != 5:
            continue
        cik = normalize_cik(parts[0])
        filename = parts[4].strip()
        if cik is None or not filename.endswith(".txt"):
            continue
        filed = parts[3].strip()
        filed = f"{filed[:4]}-{filed[4:6]}-{filed[6:8]}" if len(filed) == 8 else filed
        accession = filename.rsplit("/", 1)[-1].removesuffix(".txt")
        out.append(IndexEntry(cik, parts[1].strip(), parts[2].strip(), filed, accession))
    return out


def business_days(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def days_to_read(
    engine: sqlite3.Connection, today: date, recheck_days: int, missing_days: int = 30
) -> list[date]:
    """Pending days, every business day after the last finished one up to yesterday,
    the last `recheck_days` finished business days again, and within the last
    `missing_days`: days written off without a federal holiday (the rule before D-SEC-33
    did so after 3 days) and business days that have no row at all."""
    yesterday = today - timedelta(days=1)
    done = engine.execute(
        "SELECT max(day) FROM refresh_day WHERE status IN ('processed', 'no_index')"
    ).fetchone()[0]
    pending = [
        date.fromisoformat(r[0])
        for r in engine.execute("SELECT day FROM refresh_day WHERE status = 'pending'")
    ]
    stored = dict(engine.execute("SELECT day, status FROM refresh_day").fetchall())
    if stored:
        first = max(date.fromisoformat(min(stored)), today - timedelta(days=missing_days))
        pending += [
            d
            for d in business_days(first, yesterday)
            if stored.get(d.isoformat(), "no_index") == "no_index" and not federal_holiday(d)
        ]
    if done is None:
        recent = business_days(yesterday - timedelta(days=6), yesterday)[-1:]
        return sorted(set(recent) | set(pending))
    last = date.fromisoformat(done)
    new = business_days(last + timedelta(days=1), yesterday)
    # holidays have no index: re-reading one would skip the real day before it
    finished = [d for d in business_days(last - timedelta(days=10), last) if not federal_holiday(d)]
    recheck = finished[-recheck_days:] if recheck_days else []
    return sorted(set(new) | set(pending) | set(recheck))


# --- Run -----------------------------------------------------------------------


class Throttled(Exception):
    """SEC throttled us; stop the run (the client's breaker is open)."""


def _check(res: Result[Any], step: str, failures: list[str]) -> Any | None:
    if isinstance(res, Ok):
        return res.data
    if isinstance(res, Failed) and res.throttled:
        raise Throttled(f"{step}: {res.reason}")
    reason = res.reason if isinstance(res, Failed) else str(res)
    failures.append(f"{step}: {reason}")
    return None


@dataclass
class CompanyReport:
    ticker: str
    cik: str
    name: str | None = None
    backfilled: bool = False
    new_filings: list[str] = field(default_factory=list)  # "form accession"
    notable_events: list[str] = field(default_factory=list)  # medium and above, new filings
    insider_rows: int = 0
    insider_trades: list[str] = field(default_factory=list)  # open-market P/S in new Form 4s
    facts: str = "not refreshed"
    documents: int = 0
    failures: list[str] = field(default_factory=list)
    tier: str = "core"  # core | promoted | tracked (M02 D-M02-11)


@dataclass
class RunReport:
    run_id: int
    trigger: str
    started_at: str
    finished_at: str | None = None
    status: str = "running"
    days: dict[str, str] = field(default_factory=dict)  # day → processed/no_index/pending
    unresolved: dict[str, str] = field(default_factory=dict)  # ticker → what was checked
    watchlist: dict[str, str] = field(default_factory=dict)  # ticker → "name (CIK)"
    companies: list[CompanyReport] = field(default_factory=list)
    error: str | None = None
    tracked: dict[str, str] = field(default_factory=dict)  # ticker → cik (tracked tier)
    m02: dict[str, int] = field(default_factory=dict)  # still_track queued, overflow moved
    day_notes: dict[str, str] = field(default_factory=dict)  # day → why it could not be read
    still_missing: list[str] = field(default_factory=list)  # a later day is read; re-asked
    written_off: list[str] = field(default_factory=list)  # no index after 30 days
    retrying: list[str] = field(default_factory=list)  # filings whose step failed, kept
    given_up: list[str] = field(default_factory=list)  # filings that failed for 30 days
    read_through: str | None = None  # last index day read without a gap (D-SEC-36)
    rechecked: list[str] = field(default_factory=list)  # past due: filing list asked directly
    steps: list[dict[str, str]] = field(default_factory=list)  # the passes after the SEC part

    def to_json(self) -> str:
        return json.dumps(
            {**self.__dict__, "companies": [c.__dict__ for c in self.companies]}, default=str
        )


def _start(engine: sqlite3.Connection, trigger: str, now: datetime) -> int:
    """New `refresh_run` row. The caller holds the refresh lock, so a row still marked
    running belongs to a process that ended without finishing: say so."""
    for r in engine.execute("SELECT run_id, report FROM refresh_run WHERE status = 'running'"
                            ).fetchall():  # fmt: skip
        steps = json.loads(r["report"]).get("steps") if r["report"] else None
        where = f"after {steps[-1]['step']}" if steps else (
            "after the SEC part" if r["report"] else "in the SEC part")  # fmt: skip
        engine.execute(
            "UPDATE refresh_run SET status = 'failed', error = ? WHERE run_id = ?",
            (f"interrupted: the process ended {where}", r["run_id"]),
        )
    run_id = engine.execute(
        "INSERT INTO refresh_run (trigger, started_at, status) VALUES (?, ?, 'running')",
        (trigger, iso(now)),
    ).lastrowid
    assert run_id is not None
    return run_id


def _mark_day(
    engine: sqlite3.Connection, day: date, status: str, entries: int | None, matched: int | None,
    run_id: int, now: datetime,
) -> None:  # fmt: skip
    engine.execute(
        "INSERT INTO refresh_day (day, status, entries, matched, run_id, processed_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (day) DO UPDATE SET status = excluded.status, "
        "entries = excluded.entries, matched = excluded.matched, run_id = excluded.run_id, "
        "processed_at = excluded.processed_at",
        (day.isoformat(), status, entries, matched, run_id, iso(now)),
    )


# --- Matched filings not finished yet (D-SEC-34) ----------------------------------


def _todo(engine: sqlite3.Connection, cik: str) -> list[dict[str, Any]]:
    row = engine.execute(
        "SELECT detail FROM refresh_state WHERE name = ?", (TODO_STATE + cik,)
    ).fetchone()
    return json.loads(row[0]) if row else []


def _put_todo(
    engine: sqlite3.Connection, cik: str, items: list[dict[str, Any]], now: datetime
) -> None:
    if not items:
        engine.execute("DELETE FROM refresh_state WHERE name = ?", (TODO_STATE + cik,))
        return
    engine.execute(
        "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES (?, 'daily "
        "index', ?, ?) ON CONFLICT (name) DO UPDATE SET fetched_at = excluded.fetched_at, "
        "detail = excluded.detail",
        (TODO_STATE + cik, iso(now), json.dumps(items)),
    )


def _finish_day(
    engine: sqlite3.Connection, day: date, entries: int, hits: list[IndexEntry], run_id: int,
    now: datetime,
) -> None:  # fmt: skip
    """Mark the day processed and queue its matched filings, in one transaction."""
    by_cik: dict[str, list[IndexEntry]] = {}
    for e in hits:
        by_cik.setdefault(e.cik, []).append(e)
    engine.execute("BEGIN")
    try:
        for cik, found in by_cik.items():
            items = _todo(engine, cik)
            have = {i["accession"] for i in items}
            for e in found:
                if e.accession not in have:
                    have.add(e.accession)
                    items.append({**e.__dict__, "failed_since": None})
            _put_todo(engine, cik, items, now)
        _mark_day(engine, day, "processed", entries, len(hits), run_id, now)
        engine.execute("COMMIT")
    except Exception:
        engine.execute("ROLLBACK")
        raise


def _settle(
    engine: sqlite3.Connection, rep: CompanyReport, report: RunReport, now: datetime
) -> None:
    """After a company's step: drop its queued filings, or keep them after a failure and
    give them up, with a report line, once they have failed for `RETRY_DAYS` days."""
    items = _todo(engine, rep.cik)
    if not rep.failures:
        _put_todo(engine, rep.cik, [], now)
        return
    today = market_date(now)
    kept = []
    for i in items:
        i["failed_since"] = i["failed_since"] or today.isoformat()
        name = f"{rep.ticker} {i['form']} {i['accession']} (failing since {i['failed_since']})"
        if (today - date.fromisoformat(i["failed_since"])).days > RETRY_DAYS:
            report.given_up.append(name)
        else:
            kept.append(i)
            report.retrying.append(name)
    _put_todo(engine, rep.cik, kept, now)


def _not_listed(engine: sqlite3.Connection, entries: list[IndexEntry], forms: set[str]
                ) -> list[str]:  # fmt: skip
    """Filings of these forms that the daily index shows but SEC's submissions file does
    not list yet: a failure, so they are retried instead of dropped."""
    return [
        f"documents {e.accession}: not in the filing index yet"
        for e in entries
        if e.form in forms and filing_by_accession(engine, e.accession) is None
    ]


def _backfilled(engine: sqlite3.Connection, cik: str) -> bool:
    return (
        engine.execute(
            "SELECT 1 FROM refresh_state WHERE name = ?", (f"backfill:{cik}",)
        ).fetchone()
        is not None
    )


def _mark_backfilled(engine: sqlite3.Connection, cik: str, now: datetime) -> None:
    engine.execute(
        "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES (?, 'refresh', "
        "?, NULL) ON CONFLICT (name) DO UPDATE SET fetched_at = excluded.fetched_at",
        (f"backfill:{cik}", iso(now)),
    )


def _process_company(
    client: SecClient,
    engine: sqlite3.Connection,
    corpus: sqlite3.Connection,
    config: Config,
    rep: CompanyReport,
    entries: list[IndexEntry],
    now: datetime,
) -> None:
    cik, fails = rep.cik, rep.failures
    entity = _check(load_entity(client, engine, cik, now), "entity", fails)
    rep.name = entity.name if entity else None

    _check(sync_filings(client, engine, cik, now, fresh=bool(entries)), "filings", fails)
    rep.new_filings = [f"{e.form} {e.accession}" for e in entries]
    _check(build_events(engine, cik), "events", fails)
    new_acc = {e.accession for e in entries}
    for ev in events(engine, cik, min_severity="medium"):
        if ev.accession in new_acc:
            rep.notable_events.append(f"{ev.filed} {ev.form} {ev.item} {ev.severity}: {ev.title}")

    fails += _not_listed(engine, entries, {"4", "4/A"} - set(config.document_forms))
    since = (market_date(now) - timedelta(days=365 * config.form4_years)).isoformat()
    ins = _check(sync_insiders(client, engine, cik, now, since=since), "form 4", fails)
    if ins is not None:
        rep.insider_rows = ins.transactions
        fails.extend(f"form 4 {f}" for f in ins.failed)
        if ins.complete and not ins.deferred:  # M07 history start (D-SEC-27)
            record_coverage(engine, cik, since, now)
    form4_acc = [e.accession for e in entries if e.form in ("4", "4/A")]
    if form4_acc:
        marks = ",".join("?" * len(form4_acc))
        for r in engine.execute(
            f"SELECT txn_date, owner_name, role, code, shares, price, is_10b5_1 FROM insider_txn "
            f"WHERE accession IN ({marks}) AND code IN ('P', 'S') ORDER BY txn_date",
            form4_acc,
        ):
            price = "n/a" if r["price"] is None else f"{r['price']:,.2f}"
            plan = {1: "10b5-1", 0: "not 10b5-1", None: "plan n/a"}[r["is_10b5_1"]]
            rep.insider_trades.append(
                f"{r['txn_date']} {r['owner_name']} ({r['role']}) {r['code']} "
                f"{r['shares'] or 0:,.0f} @ {price} [{plan}]"
            )

    force_facts = rep.backfilled or facts_due(engine, entries)
    facts = sync_facts(client, engine, cik, now, force=force_facts)
    if isinstance(facts, NotFound):
        rep.facts = "no XBRL company facts (fund, foreign filer or no XBRL)"
    else:
        data = _check(facts, "facts", fails)
        if data is not None:
            rep.facts = (f"refreshed: {data.facts_new:,} new facts, {data.series_rows:,} series"
                         if data.refreshed else "up to date")  # fmt: skip

    wanted = [e.accession for e in entries if e.form in config.document_forms]
    if rep.backfilled:
        filings = stored_filings(engine, cik)
        if config.latest_annual:
            wanted += [f.accession for f in filings if f.form in ("10-K", "20-F")][:1]
        if config.latest_quarterly:
            wanted += [f.accession for f in filings if f.form == "10-Q"][:1]
        wanted += [f.accession for f in earnings_releases(engine, cik)][: config.earnings_8k]
    for accession in dict.fromkeys(wanted):
        filing = filing_by_accession(engine, accession)
        if filing is None:
            fails.append(f"documents {accession}: not in the filing index yet")
            continue
        docs = _check(ingest_filing(client, corpus, filing, now), f"documents {accession}", fails)
        if docs is not None:
            rep.documents += sum(1 for d in docs.stored if d.new)
            fails.extend(f"documents {accession} {f}" for f in docs.failed)

    if rep.backfilled and not fails:
        _mark_backfilled(engine, cik, now)


def _tracked_synced(engine: sqlite3.Connection, cik: str) -> bool:
    return engine.execute("SELECT 1 FROM refresh_state WHERE name = ?",
                          (f"tracked:{cik}",)).fetchone() is not None  # fmt: skip


def _releases_synced(engine: sqlite3.Connection, cik: str) -> bool:
    """Earnings releases of a tracked name collected once (names tracked before part 4)."""
    return engine.execute("SELECT 1 FROM refresh_state WHERE name = ?",
                          (f"tracked-releases:{cik}",)).fetchone() is not None  # fmt: skip


def _process_tracked(
    client: SecClient,
    engine: sqlite3.Connection,
    corpus: sqlite3.Connection,
    config: Config,
    rep: CompanyReport,
    entries: list[IndexEntry],
    now: datetime,
) -> None:
    """Tracked tier (D-M02-4): entity, filing index, events, XBRL facts, and earnings
    releases (8-K Item 2.02 + EX-99.1, ~2 requests a quarter, D-M02-20 (5)) so a
    spender's guidance arrives without promotion. No Form 4s, no other documents."""
    cik, fails = rep.cik, rep.failures
    entity = _check(load_entity(client, engine, cik, now), "entity", fails)
    rep.name = entity.name if entity else None
    _check(sync_filings(client, engine, cik, now, fresh=bool(entries)), "filings", fails)
    rep.new_filings = [f"{e.form} {e.accession}" for e in entries]
    _check(build_events(engine, cik), "events", fails)
    force = rep.backfilled or facts_due(engine, entries)
    facts = sync_facts(client, engine, cik, now, force=force)
    if isinstance(facts, NotFound):
        rep.facts = "no XBRL company facts"
    else:
        data = _check(facts, "facts", fails)
        if data is not None:
            rep.facts = "refreshed" if data.refreshed else "up to date"
    fails += _not_listed(engine, entries, {"8-K", "8-K/A"})
    releases = earnings_releases(engine, cik)
    new_acc = {e.accession for e in entries}
    wanted = [f.accession for f in releases if f.accession in new_acc]
    first_releases = not _releases_synced(engine, cik)
    if rep.backfilled or first_releases:
        wanted += [f.accession for f in releases][: config.earnings_8k]
    for accession in dict.fromkeys(wanted):
        filing = filing_by_accession(engine, accession)
        if filing is None:
            continue
        docs = _check(ingest_filing(client, corpus, filing, now), f"documents {accession}", fails)
        if docs is not None:
            rep.documents += sum(1 for d in docs.stored if d.new)
            fails.extend(f"documents {accession} {f}" for f in docs.failed)
    if not fails:
        for name in (f"tracked:{cik}", f"tracked-releases:{cik}"):
            engine.execute(
                "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES (?, "
                "'refresh', ?, NULL) ON CONFLICT (name) DO UPDATE SET "
                "fetched_at = excluded.fetched_at",
                (name, iso(now)),
            )


def _mark_peers_due(engine: sqlite3.Connection, entries: list[IndexEntry]) -> None:
    """M04 peers (D-M04-70): a fetched peer's new 10-K/10-Q/20-F/40-F marks it due for a
    companyfacts re-fetch in the M04 SEC part. Never fails the run."""
    try:
        from engine.financials.peer_facts import mark_due

        mark_due(engine, entries)
    except Exception:  # bookkeeping only; the next index day marks it again
        if engine.in_transaction:
            engine.execute("ROLLBACK")


def _mark_managers_due(engine: sqlite3.Connection, entries: list[IndexEntry]) -> None:
    """M07 Part 2 (D-SEC-28): a followed manager's new 13F-HR in the daily index marks it due
    for the managers SEC part. Never fails the run."""
    try:
        from engine.ownership.managers import mark_due

        mark_due(engine, entries)
    except Exception:  # bookkeeping only; the recheck day marks it again
        if engine.in_transaction:
            engine.execute("ROLLBACK")


def _read_day(
    client: SecClient, engine: sqlite3.Connection, report: RunReport, day: date, today: date,
    ciks: set[str], config: Config, now: datetime,
) -> None:  # fmt: skip
    """Read one daily index and store the day's status at once (D-SEC-33). The reply is not
    cached: a page that is not an index must not be served again (AUD-35)."""
    key = day.isoformat()

    def decide(status: str, note: str | None = None) -> None:
        _mark_day(engine, day, status, None, None, report.run_id, now)
        report.days[key] = status
        if note:
            report.day_notes[key] = note

    res = client.get_text(index_url(day), ttl_s=0, missing_403=True)
    if isinstance(res, NotFound) or (
        isinstance(res, Failed) and res.status == 403 and not res.throttled
    ):  # Archives answer 403 for an index not published yet
        if federal_holiday(day):
            decide("no_index")
        elif (today - day).days > config.missing_days:
            decide("no_index")
            report.written_off.append(key)
        else:
            decide("pending")
        return
    problems: list[str] = []
    text = _check(res, "not read", problems)
    if text is None:
        decide("pending", problems[0])
        return
    try:
        entries = parse_master_index(text)
    except ValueError as exc:
        decide("pending", str(exc))
        return
    _mark_peers_due(engine, entries)
    _mark_managers_due(engine, entries)
    hits = [e for e in entries if e.cik in ciks]
    _finish_day(engine, day, len(entries), hits, report.run_id, now)
    report.days[key] = "processed"


def _check_past_due(
    client: SecClient, engine: sqlite3.Connection, report: RunReport, names: dict[str, str],
    today: date, now: datetime,
) -> None:  # fmt: skip
    """A company whose report is past due while any index day up to yesterday is unread: fetch
    its filing list (one request), which settles whether it filed, late or not (D-SEC-36)."""
    for r in engine.execute(
        "SELECT DISTINCT cik FROM filing_status WHERE filed IS NULL AND due_date < ? ORDER BY cik",
        (today.isoformat(),),
    ).fetchall():
        cik = r["cik"]
        known = known_through(engine, cik, today)
        if cik not in names or known is None or up_to_date(known, today):
            continue
        problems: list[str] = []
        if _check(sync_filings(client, engine, cik, now, fresh=True), "filings", problems) is None:
            report.rechecked.append(f"{names[cik]} (failed: {problems[0]})")
            continue
        engine.execute(
            "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES (?, "
            "'refresh', ?, NULL) ON CONFLICT (name) DO UPDATE SET fetched_at = excluded.fetched_at",
            (LIST_STATE + cik, iso(now)),
        )
        report.rechecked.append(names[cik])


def run_refresh(
    client: SecClient,
    engine: sqlite3.Connection,
    corpus: sqlite3.Connection,
    config: Config,
    now: datetime,
    *,
    trigger: str = "manual",
    steps_follow: bool = False,
) -> RunReport:
    """The SEC part of a run. With `steps_follow` the stored row stays `running` until the
    caller has done the later passes and calls `finish_run` (D-SEC-35)."""
    run_id = _start(engine, trigger, now)
    report = RunReport(run_id, trigger, iso(now))
    try:
        watch: dict[str, str] = {}  # cik → ticker
        for ticker in config.tickers:
            res = resolve(client, engine, ticker, now)
            if isinstance(res, Ok):
                watch.setdefault(res.data, ticker)
                row = engine.execute(
                    "SELECT name FROM entity WHERE cik = ?", (res.data,)
                ).fetchone()
                name = row[0] if row else "name not loaded yet"
                report.watchlist[ticker] = f"{name} ({res.data})"
            elif isinstance(res, Failed) and res.throttled:
                raise Throttled(f"resolve {ticker}: {res.reason}")
            else:
                checked = getattr(res, "paths_checked", ()) or ()
                report.unresolved[ticker] = "; ".join(
                    f"{p.path}: {p.result}" for p in checked
                ) or str(res)

        core = set(watch)
        tier_of: dict[str, str] = {c: "core" for c in watch}
        light: dict[str, str] = {}  # tracked tier: cik → ticker
        for m in tiers.members(engine):
            if m.cik in core:
                continue  # the owner's core list wins
            if m.tier == "promoted":
                watch.setdefault(m.cik, m.ticker)
                tier_of[m.cik] = "promoted"
                row = engine.execute("SELECT name FROM entity WHERE cik = ?", (m.cik,)).fetchone()
                report.watchlist[m.ticker] = f"{row[0] if row else 'name not loaded yet'} ({m.cik})"
            else:
                light[m.cik] = m.ticker
                report.tracked[m.ticker] = m.cik

        today = market_date(now)
        for day in days_to_read(engine, today, config.recheck_days, config.missing_days):
            _read_day(client, engine, report, day, today, set(watch) | set(light), config, now)
        last_read = engine.execute(
            "SELECT max(day) FROM refresh_day WHERE status = 'processed'"
        ).fetchone()[0]
        report.still_missing = [
            d for d, s in report.days.items()
            if s == "pending" and d not in report.day_notes and last_read and d < last_read
        ]  # fmt: skip
        matched = {
            c: [IndexEntry(i["cik"], i["company"], i["form"], i["filed"], i["accession"])
                for i in items]
            for c in {*watch, *light} if (items := _todo(engine, c))
        }  # fmt: skip

        todo = sorted(
            (set(matched) & set(watch)) | {c for c in watch if not _backfilled(engine, c)}
        )
        fresh_light = {
            c for c in light if not _tracked_synced(engine, c) or not _releases_synced(engine, c)
        }
        todo += sorted((set(matched) & set(light)) | fresh_light)
        for cik in todo:
            is_light = cik in light and cik not in watch
            first = not (_tracked_synced(engine, cik) if is_light else _backfilled(engine, cik))
            tier = "tracked" if is_light else tier_of.get(cik, "core")
            ticker = light[cik] if is_light else watch[cik]
            rep = CompanyReport(ticker, cik, backfilled=first, tier=tier)
            report.companies.append(rep)
            entries = matched.get(cik, [])
            try:
                if is_light:
                    _process_tracked(client, engine, corpus, config, rep, entries, now)
                else:
                    _process_company(client, engine, corpus, config, rep, entries, now)
            except Throttled:
                raise
            except Exception as exc:  # one company's error must not stop the others
                if engine.in_transaction:
                    engine.execute("ROLLBACK")
                if corpus.in_transaction:
                    corpus.execute("ROLLBACK")
                where = traceback.extract_tb(exc.__traceback__)[-1]
                rep.failures.append(
                    f"internal error: {type(exc).__name__}: {exc} "
                    f"({Path(where.filename).name}:{where.lineno})"
                )
            _settle(engine, rep, report, now)

        _check_past_due(client, engine, report, light | watch, today, now)
        report.m02 = {
            "still_track_queued": proposals.queue_still_track(engine, now),
            "overflow_moved": proposals.flush_overflow(engine, now),
        }
        failed = any(c.failures for c in report.companies) or any(
            s == "pending" and d not in report.still_missing for d, s in report.days.items()
        )
        report.status = "partial" if failed else "ok"
        _note_read_through(engine, report, now)
    except Throttled as exc:
        report.status, report.error = "partial", f"stopped by SEC throttle: {exc}"
        _note_read_through(engine, report, now)
    except Exception as exc:  # recorded, then re-raised for the log
        report.status, report.error = "failed", f"{type(exc).__name__}: {exc}"
        finish_run(engine, report, now)
        raise
    if steps_follow:
        store_progress(engine, report)
    else:
        finish_run(engine, report, now)
    return report


def _note_read_through(engine: sqlite3.Connection, report: RunReport, now: datetime) -> None:
    through = read_through(engine, market_date(now))
    report.read_through = through.isoformat() if through else None


def behind(report: RunReport) -> str:
    """Why "nothing filed" cannot be said of this run; "" when every day due was read."""
    if not report.error and all(
        s != "pending" or d in report.still_missing for d, s in report.days.items()
    ):
        return ""
    return f"SEC data is read only through {report.read_through or 'an unknown day'}"


def store_progress(engine: sqlite3.Connection, report: RunReport) -> None:
    """Store the report so far; the row stays `running`."""
    engine.execute(
        "UPDATE refresh_run SET days = ?, companies = ?, report = ? WHERE run_id = ?",
        (json.dumps(report.days), len(report.companies), report.to_json(), report.run_id),
    )


def finish_run(engine: sqlite3.Connection, report: RunReport, now: datetime) -> None:
    report.finished_at = iso(max(now, datetime.now(now.tzinfo)) if now.tzinfo else now)
    engine.execute(
        "UPDATE refresh_run SET finished_at = ?, status = ?, days = ?, companies = ?, "
        "report = ?, error = ? WHERE run_id = ?",
        (report.finished_at, report.status, json.dumps(report.days), len(report.companies),
         report.to_json(), report.error, report.run_id),
    )  # fmt: skip


def last_success(engine: sqlite3.Connection) -> str | None:
    """Start of the last run that completed (ok, or partial with only per-item
    failures). Runs stopped by a throttle or an error do not count."""
    row = engine.execute(
        "SELECT max(started_at) FROM refresh_run "
        "WHERE status = 'ok' OR (status = 'partial' AND error IS NULL)"
    ).fetchone()
    return row[0] if row else None


def format_report(report: RunReport) -> str:
    done = (f"finished {report.finished_at}  status {report.status}" if report.finished_at
            else f"status running (SEC part {report.status})")  # fmt: skip
    lines = [
        f"Nightly SEC refresh — run {report.run_id} ({report.trigger})",
        f"started {report.started_at}  {done}",
    ]
    if report.error:
        lines.append(f"ERROR: {report.error}")
    lines.append("index days: " + (", ".join(f"{d} {s}" for d, s in report.days.items()) or "none"))
    if report.read_through:
        lines.append(f"SEC data read without a gap through {report.read_through}")
    lines += [f"  index {d} pending: {why}" for d, why in report.day_notes.items()]
    if report.still_missing:
        lines.append("index still missing, re-asked on every run for 30 days (a later day is "
                     f"read): {', '.join(report.still_missing)}")  # fmt: skip
    if report.written_off:
        lines.append("index written off, no file at SEC 30 days later and not a federal holiday: "
                     f"{', '.join(report.written_off)}")  # fmt: skip
    if report.watchlist:
        lines.append("watchlist: " + "; ".join(f"{t} = {n}" for t, n in report.watchlist.items()))
    if report.tracked:
        lines.append("tracked (filings, XBRL, earnings releases): " + ", ".join(report.tracked))
    if report.unresolved:
        lines.append("unresolved tickers (kept on the watchlist):")
        lines += [f"  {t}: {why}" for t, why in report.unresolved.items()]
    if not report.companies:
        lines.append(f"no watchlist company in the index days read; {behind(report)}: later "
                     "filings are unknown" if behind(report)
                     else "no watchlist company filed on the index days read; nothing to update"
                     if report.still_missing
                     else "no watchlist company filed; nothing to update")  # fmt: skip
    for c in report.companies:
        head = f"{c.ticker} {c.name or ''} (CIK {c.cik})" + (" — first run: backfilled" if
                                                            c.backfilled else "")  # fmt: skip
        if c.tier != "core":
            head += f" [{c.tier}]"
        lines.append("")
        lines.append(head)
        if c.new_filings:
            lines.append(f"  new filings: {', '.join(c.new_filings)}")
        lines += [f"  event: {e}" for e in c.notable_events]
        lines += [f"  insider: {t}" for t in c.insider_trades]
        lines.append(f"  form 4 rows parsed: {c.insider_rows}; facts: {c.facts}; "
                     f"documents stored: {c.documents}")  # fmt: skip
        lines += [f"  FAILED {f}" for f in c.failures]
    if report.rechecked:
        lines += ["", "past due while index days are missing, filing list asked directly: "
                  f"{', '.join(report.rechecked)}"]  # fmt: skip
    if report.retrying:
        lines += ["", f"retried on the next run after a failure: {'; '.join(report.retrying)}"]
    if report.given_up:
        lines += ["", f"given up after {RETRY_DAYS} days of failures, may be incomplete: "
                  f"{'; '.join(report.given_up)}"]  # fmt: skip
    if any(report.m02.values()):
        lines.append("")
        lines.append(
            f"M02 review: {report.m02.get('still_track_queued', 0)} still-track items queued; "
            f"{report.m02.get('overflow_moved', 0)} waiting proposals moved in"
        )
    return "\n".join(lines) + "\n"

"""Daily-index days and unfinished company work (AUD-1, AUD-2, AUD-6, AUD-35)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

import engine.refresh as refresh_mod
from engine.refresh import business_days, format_report, index_url, last_success, run_refresh
from engine.sec.results import Failed
from tests.conftest import FakeTransport, fixture_bytes, ok
from tests.test_refresh import CIK, CONFIG, EIGHT_K, FORM4, routes

DENIED = ok(b"<Error><Code>AccessDenied</Code></Error>", 403)
HEAD = "CIK|Company Name|Form Type|Date Filed|Filename\n" + "-" * 80 + "\n"


def d(s: str) -> date:
    return date.fromisoformat(s)


def index(day: str, *rows: tuple[str, str]):
    """A daily index with (form, accession) rows of the watched company."""
    body = "".join(f"42|Example Semis Inc.|{form}|{day.replace('-', '')}|edgar/data/42/{acc}.txt\n"
                   for form, acc in rows)  # fmt: skip
    return ok((HEAD + body + "999|Other Co|10-Q|20261201|edgar/data/999/0-26-1.txt\n").encode())


def quiet_run(make_client, dbs, clock, days: dict[str, object], now: datetime, config=CONFIG):
    clock.wall = now - timedelta(seconds=clock.t - 1000.0)
    r = routes()
    r.update({index_url(d(k)): [v] for k, v in days.items()})
    t = FakeTransport(r)
    return run_refresh(make_client(t), *dbs, config, now), t


def statuses(engine) -> dict[str, str]:
    return dict(engine.execute("SELECT day, status FROM refresh_day").fetchall())


def morning(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T14:00:00+00:00")


def test_replay_of_december_2026_reads_every_published_day(make_client, dbs, clock):
    """12-07, 12-08 and 12-09 answered 403 for days and were all published by 12-15 (runs
    85-94): no run aborts, the later days are read meanwhile, and nothing is lost."""
    engine, corpus = dbs
    names = {day.isoformat(): f"0000000042-26-9{i:05d}"
             for i, day in enumerate(business_days(d("2026-12-03"), d("2026-12-14")))}  # fmt: skip
    published = {k: index(k, ("144", acc)) for k, acc in names.items()}
    published["2026-12-08"] = index("2026-12-08", ("144", names["2026-12-08"]), ("8-K", EIGHT_K),
                                    ("4", FORM4))  # fmt: skip
    late = ("2026-12-07", "2026-12-08", "2026-12-09")
    seen: list[str] = []
    for n in range(4, 16):
        today = f"2026-12-{n:02d}"
        days = {k: DENIED if k in late and n < 15 else v for k, v in published.items()}
        report, _ = quiet_run(make_client, dbs, clock, days, morning(today))
        assert report.error is None, (today, report.error)
        seen += [f for c in report.companies for f in c.new_filings]
        if n == 9:
            assert report.status == "partial"  # nothing later read yet: a real gap
        if 11 <= n < 15:  # 12-10 is read although three days before it are missing
            assert statuses(engine)["2026-12-10"] == "processed"
            assert {k for k, v in statuses(engine).items() if v == "pending"} == set(late)
            assert report.status == "ok", format_report(report)
            assert "still missing, re-asked" in format_report(report)
    assert set(statuses(engine).values()) == {"processed"}
    assert {f"144 {acc}" for acc in names.values()} <= set(seen)
    assert f"8-K {EIGHT_K}" in seen and f"4 {FORM4}" in seen
    assert corpus.execute("SELECT count(*) FROM document WHERE accession = ?",
                          (EIGHT_K,)).fetchone()[0] == 2  # fmt: skip


def test_holiday_is_written_off_other_missing_days_wait_30_days(make_client, dbs, clock):
    engine, _ = dbs
    cfg = replace(CONFIG, tickers=("NOPE",))
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-12-22', 'processed', 'x')")  # fmt: skip
    days = {"2026-12-22": index("2026-12-22"), "2026-12-23": index("2026-12-23"),
            "2026-12-24": DENIED, "2026-12-25": DENIED,
            "2026-12-28": index("2026-12-28")}  # fmt: skip
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-12-29"), cfg)
    st = statuses(engine)
    assert st["2026-12-25"] == "no_index"  # Christmas
    assert st["2026-12-24"] == "pending"  # closed by executive order at most: stays visible
    assert report.status == "ok" and "2026-12-24" in report.still_missing
    # day 30: still asked; day 31: written off, and the report says so
    days |= {x.isoformat(): index(x.isoformat())
             for x in business_days(d("2026-12-29"), d("2027-01-22"))}  # fmt: skip
    days |= {"2027-01-01": DENIED, "2027-01-18": DENIED}
    quiet_run(make_client, dbs, clock, days, morning("2027-01-23"), cfg)
    assert statuses(engine)["2026-12-24"] == "pending"
    report, t = quiet_run(make_client, dbs, clock, days, morning("2027-01-24"), cfg)
    assert statuses(engine)["2026-12-24"] == "no_index"
    assert "2026-12-24" in report.written_off
    assert "written off" in format_report(report) and "2026-12-24" in format_report(report)
    report, t = quiet_run(make_client, dbs, clock, days, morning("2027-01-24"), cfg)
    assert index_url(d("2026-12-24")) not in [c[0] for c in t.calls]  # not asked again
    assert statuses(engine)["2027-01-01"] == statuses(engine)["2027-01-18"] == "no_index"


def test_recent_no_index_day_is_asked_again_and_read(make_client, dbs, clock):
    """Days the old 3-day rule wrote off are re-asked for 30 days, holidays are not."""
    engine, _ = dbs
    engine.executemany(
        "INSERT INTO refresh_day (day, status, processed_at) VALUES (?, ?, 'x')",
        [("2026-11-10", "no_index"), ("2026-11-26", "no_index"), ("2026-12-07", "no_index"),
         ("2026-12-14", "processed")],
    )  # fmt: skip
    acc = "0000000042-26-900001"
    days = {x.isoformat(): index(x.isoformat())
            for x in business_days(d("2026-11-10"), d("2026-12-15"))}  # fmt: skip
    days["2026-12-07"] = index("2026-12-07", ("144", acc))
    report, t = quiet_run(make_client, dbs, clock, days, morning("2026-12-16"))
    asked = {c[0] for c in t.calls}
    assert index_url(d("2026-12-07")) in asked and statuses(engine)["2026-12-07"] == "processed"
    assert index_url(d("2026-11-26")) not in asked and index_url(d("2026-11-10")) not in asked
    assert [c.new_filings for c in report.companies] == [[f"144 {acc}"]]


def test_expected_index_403s_leave_the_bare_403_streak_alone(make_client):
    idx = [index_url(d(f"2026-12-{n:02d}")) for n in (7, 8, 9, 10)]
    other = [f"https://www.sec.gov/Archives/x{i}" for i in range(3)]
    client = make_client(FakeTransport({u: [DENIED] for u in idx + other}))

    def ask(u):
        return client.get_text(u, ttl_s=0, missing_403=u in idx)

    got = [ask(u) for u in (*idx, other[0], other[1], idx[0])]
    assert all(isinstance(r, Failed) and r.status == 403 and not r.throttled for r in got)
    assert ask(other[2]).throttled  # a real block elsewhere still trips on the third


@pytest.mark.parametrize("page", [ok(b"", 429), ok(fixture_bytes("sec/throttle_page.html"), 403)])
def test_real_throttle_on_an_index_still_trips(make_client, dbs, clock, page):
    engine, _ = dbs
    days = {"2026-10-05": index("2026-10-05"), "2026-10-06": page}
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-10-02', 'processed', 'x')")  # fmt: skip
    days["2026-10-02"] = index("2026-10-02")
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-10-07"))
    assert "throttle" in report.error and report.status == "partial"
    # the days decided before the stop are kept and shown; the throttled day is not decided
    assert statuses(engine) == {"2026-10-02": "processed", "2026-10-05": "processed"}
    assert report.days == statuses(engine)


def test_a_stop_before_the_company_step_keeps_its_filings(make_client, dbs, clock, monkeypatch):
    engine, corpus = dbs
    real = refresh_mod.load_entity
    monkeypatch.setattr(refresh_mod, "load_entity",
                        lambda *a, **k: Failed("blocked", throttled=True))  # fmt: skip
    report, _ = quiet_run(make_client, dbs, clock, {}, morning("2026-10-07"))
    assert "throttle" in report.error
    monkeypatch.setattr(refresh_mod, "load_entity", real)
    # four days later the index of 10-06 is no longer re-read, yet its filings are handled
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-10-08', 'processed', 'x')")  # fmt: skip
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-10-07', 'processed', 'x')")  # fmt: skip
    days = {"2026-10-08": index("2026-10-08"), "2026-10-09": index("2026-10-09")}
    report, t = quiet_run(make_client, dbs, clock, days, morning("2026-10-10"))
    assert index_url(d("2026-10-06")) not in [c[0] for c in t.calls]
    [c] = report.companies
    assert c.new_filings == [f"8-K {EIGHT_K}", f"4 {FORM4}"] and c.failures == []
    assert not engine.execute("SELECT 1 FROM refresh_state WHERE name LIKE 'refresh_todo:%'"
                              ).fetchall()  # fmt: skip


def _backfilled(engine):
    engine.execute("INSERT INTO refresh_state (name, source_ref, fetched_at) VALUES (?, 'r', 'x')",
                   (f"backfill:{CIK}",))  # fmt: skip


def test_failed_document_is_retried_until_stored(make_client, dbs, clock, monkeypatch):
    """AUD-6: one 503 on an 8-K during a multi-day catch-up left it unstored for good."""
    engine, corpus = dbs
    _backfilled(engine)
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-10-05', 'processed', 'x')")  # fmt: skip
    days = {f"2026-10-{n:02d}": index(f"2026-10-{n:02d}") for n in range(1, 20)}
    days["2026-10-06"] = index("2026-10-06", ("8-K", EIGHT_K))
    real = refresh_mod.ingest_filing
    monkeypatch.setattr(refresh_mod, "ingest_filing", lambda *a, **k: Failed("HTTP 503"))
    for today in ("2026-10-09", "2026-10-10", "2026-10-13"):
        report, _ = quiet_run(make_client, dbs, clock, days, morning(today))
        [c] = report.companies
        assert c.new_filings == [f"8-K {EIGHT_K}"] and report.status == "partial"
    assert "retried on the next run" in format_report(report)
    monkeypatch.setattr(refresh_mod, "ingest_filing", real)
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-10-14"))
    assert report.status == "ok" and report.companies[0].documents == 2
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-10-15"))
    assert report.companies == []


def test_a_failure_that_never_heals_is_given_up_aloud_after_30_days(
    make_client, dbs, clock, monkeypatch
):
    engine, _ = dbs
    _backfilled(engine)
    monkeypatch.setattr(refresh_mod, "ingest_filing", lambda *a, **k: Failed("unreadable"))
    blank = {x.isoformat(): index(x.isoformat())
             for x in business_days(d("2026-10-07"), d("2026-11-09"))}  # fmt: skip
    quiet_run(make_client, dbs, clock, blank, morning("2026-10-07"))
    report, _ = quiet_run(make_client, dbs, clock, blank, morning("2026-11-06"))
    assert len(report.companies) == 1 and not report.given_up  # day 30
    report, _ = quiet_run(make_client, dbs, clock, blank, morning("2026-11-07"))
    assert any(EIGHT_K in x for x in report.given_up)
    assert "given up" in format_report(report)
    report, _ = quiet_run(make_client, dbs, clock, blank, morning("2026-11-09"))
    assert report.companies == [] and report.status == "ok"


def test_filing_missing_from_the_submissions_list_is_retried_for_tracked_names(
    make_client, dbs, clock
):
    """Sibling of AUD-6: SEC's submissions file can lag the index; the 8-K was dropped silently."""
    from engine.themes import tiers

    engine, _ = dbs
    now = morning("2026-10-07")
    tiers.add_tracked(engine, CIK, "XSEM", reason="r", theme_key=None, by="owner", now=now)
    days = {"2026-10-06": index("2026-10-06", ("8-K", "0000000042-26-777777"))}
    report, _ = quiet_run(make_client, dbs, clock, days, now, replace(CONFIG, tickers=()))
    assert any("0000000042-26-777777: not in the filing index yet" in f
               for f in report.companies[0].failures)  # fmt: skip
    state = engine.execute("SELECT detail FROM refresh_state WHERE name = ?",
                           (f"refresh_todo:{CIK}",)).fetchone()  # fmt: skip
    assert json.loads(state[0])[0]["accession"] == "0000000042-26-777777"


@pytest.mark.parametrize("body", [b"<html><body>Maintenance</body></html>", b""])
def test_a_200_reply_that_is_not_an_index_leaves_the_day_pending(make_client, dbs, clock, body):
    """AUD-35: the reply crashed the whole refresh, and its cached copy did so again."""
    engine, corpus = dbs
    report, _ = quiet_run(make_client, dbs, clock, {"2026-10-06": ok(body)}, morning("2026-10-07"))
    assert report.error is None and report.status == "partial"
    assert statuses(engine) == {"2026-10-06": "pending"}
    assert "not a daily index" in format_report(report)
    assert corpus.execute("SELECT count(*) FROM http_cache WHERE url LIKE '%daily-index%'"
                          ).fetchone()[0] == 0  # fmt: skip
    report, _ = quiet_run(make_client, dbs, clock, {}, morning("2026-10-07"))
    assert statuses(engine) == {"2026-10-06": "processed"} and report.status == "ok"
    assert last_success(engine) is not None


def test_a_wholesale_403_block_stays_partial(make_client, dbs, clock):
    engine, _ = dbs
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-12-04', 'processed', 'x')")  # fmt: skip
    days = {x.isoformat(): DENIED for x in business_days(d("2026-12-04"), d("2026-12-10"))}
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-12-11"),
                          replace(CONFIG, tickers=("NOPE",)))  # fmt: skip
    assert report.status == "partial" and set(statuses(engine).values()) == {"pending"}


def test_the_day_before_a_holiday_is_still_read_twice(make_client, dbs, clock):
    """A holiday is written off at once, so it became the "last finished" day: the re-read for
    late Form 4s asked for the holiday and skipped the real day before it."""
    engine, _ = dbs
    _backfilled(engine)
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-11-24', 'processed', 'x')")  # fmt: skip
    days = {"2026-11-24": index("2026-11-24"), "2026-11-25": index("2026-11-25"),
            "2026-11-26": DENIED, "2026-11-27": index("2026-11-27")}  # fmt: skip
    quiet_run(make_client, dbs, clock, days, morning("2026-11-27"))  # reads 25 and Thanksgiving
    assert statuses(engine)["2026-11-26"] == "no_index"
    days["2026-11-25"] = index("2026-11-25", ("8-K", EIGHT_K))  # landed a day later
    report, t = quiet_run(make_client, dbs, clock, days, morning("2026-11-28"))
    asked = [c[0] for c in t.calls]
    assert index_url(d("2026-11-25")) in asked and index_url(d("2026-11-26")) not in asked
    assert [c.new_filings for c in report.companies] == [[f"8-K {EIGHT_K}"]]


def test_nothing_filed_is_limited_to_the_days_read_while_one_is_missing(make_client, dbs, clock):
    engine, _ = dbs
    _backfilled(engine)
    engine.execute("INSERT INTO refresh_day (day, status, processed_at) VALUES "
                   "('2026-12-04', 'processed', 'x')")  # fmt: skip
    days = {"2026-12-04": index("2026-12-04"), "2026-12-07": DENIED,
            "2026-12-08": index("2026-12-08")}  # fmt: skip
    report, _ = quiet_run(make_client, dbs, clock, days, morning("2026-12-09"))
    assert report.companies == [] and report.still_missing == ["2026-12-07"]
    text = format_report(report)
    assert "filed on the index days read; nothing to update" in text
    assert "no watchlist company filed; nothing to update" not in text

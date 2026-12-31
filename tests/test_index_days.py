"""What may be said while index days are unread, and the NT / due-date cases (AUD-7, AUD-8)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from engine.financials import gate, status, step
from engine.index_days import known_through, read_through
from engine.m01_rules import read_m04
from engine.refresh import business_days, format_report
from tests.test_financials import filing
from tests.test_refresh import CIK
from tests.test_refresh_days import DENIED, index, morning, quiet_run

NVDA = "0001045810"
LARGE = "Large accelerated filer"


def nvda(engine) -> None:
    """A 52/53-week filer: quarters end on the last Sunday of April, July and October."""
    engine.execute("INSERT INTO entity (cik, name, category, source_ref, fetched_at) VALUES "
                   "(?, 'NVIDIA', ?, 'x', 'x')", (NVDA, LARGE))  # fmt: skip
    for acc, form, filed, end in (
        ("Q325", "10-Q", "2025-11-19", "2025-10-26"), ("K25", "10-K", "2026-02-25", "2026-01-25"),
        ("Q126", "10-Q", "2026-05-27", "2026-04-26"), ("Q226", "10-Q", "2026-08-26", "2026-07-26"),
    ):  # fmt: skip
        filing(engine, NVDA, acc, form, filed, end)


def days(engine, start: str, end: str, status_: str = "processed") -> None:
    engine.executemany(
        "INSERT INTO refresh_day (day, status, processed_at) VALUES (?, ?, 'x')",
        [(d.isoformat(), status_)
         for d in business_days(date.fromisoformat(start), date.fromisoformat(end))],
    )  # fmt: skip


def at(day: str, hour: int = 15) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00")


def test_not_overdue_on_the_due_date_in_the_evening(dbs):
    """2026-12-04 21:41 in New York is 12-05 in UTC: the run read "1 days past due"."""
    engine, _ = dbs
    nvda(engine)
    rec = status.refresh_status(
        engine, None, NVDA, "NVDA", datetime(2026, 12, 5, 2, 41, tzinfo=UTC)
    )
    assert (rec.due_date, rec.status) == ("2026-12-04", "stale")
    assert "due in 0 days" in rec.note


@pytest.mark.parametrize("nt_period", ["2026-10-25", "2026-10-31", None])
def test_nt_extension_applies_when_the_period_end_differs_by_days(dbs, nt_period):
    engine, _ = dbs
    nvda(engine)
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-05"))
    assert rec.status == "overdue"
    filing(engine, NVDA, "NT", "NT 10-Q", "2026-12-04", nt_period)
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-05", 16))
    assert (rec.due_date, rec.status, rec.nt_accession) == ("2026-12-09", "stale", "NT")
    # the earlier overdue row no longer hides the new state from M01
    assert read_m04(engine, NVDA).filing.text == "stale"
    assert rec.withdrawn == ["overdue 2026-12-04"]


def test_nt_of_another_quarter_is_not_used(dbs):
    engine, _ = dbs
    nvda(engine)
    filing(engine, NVDA, "NT", "NT 10-Q", "2026-09-04", "2026-07-26")
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-07"))
    assert (rec.due_date, rec.status, rec.nt_accession) == ("2026-12-04", "overdue", None)


def test_overdue_is_not_claimed_beyond_the_days_read(dbs):
    engine, corpus = dbs
    nvda(engine)
    filing(engine, NVDA, "NT", "NT 10-Q", "2026-12-04", "2026-10-31")
    days(engine, "2026-12-01", "2026-12-04")
    days(engine, "2026-12-07", "2026-12-09", "pending")
    lines = step.run_local_part(engine, corpus, {"NVDA": NVDA}, at("2026-12-14"))
    text = "\n".join(lines)
    assert "overdue 0" in text and "unknown since 2026-12-05" in text
    g = gate.evaluate(engine, NVDA, "NVDA", "2026-12-14", today="2026-12-14")
    assert not g.overdue and "unknown since" in g.filing_status
    # once every day is read and nothing was filed, overdue is a fact again
    engine.execute("UPDATE refresh_day SET status = 'processed'")
    days(engine, "2026-12-10", "2026-12-11")
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-14"))
    assert rec.status == "overdue" and "5 days past due" in rec.note


def test_read_through_stops_at_the_first_unread_day(dbs):
    engine, _ = dbs
    today = date(2026, 12, 30)
    assert read_through(engine, today) is None
    days(engine, "2026-12-21", "2026-12-29")
    engine.execute("UPDATE refresh_day SET status = 'no_index' WHERE day = '2026-12-25'")
    assert read_through(engine, today) == date(2026, 12, 29)  # Christmas is settled
    engine.execute("UPDATE refresh_day SET status = 'pending' WHERE day = '2026-12-24'")
    assert read_through(engine, today) == date(2026, 12, 23)
    # an owner database whose first day is still pending: nothing is known
    engine.execute("DELETE FROM refresh_day WHERE day < '2026-12-24'")
    assert read_through(engine, today) == date(2026, 12, 23)


def test_a_matched_filing_not_yet_listed_limits_that_company_only(dbs):
    engine, _ = dbs
    days(engine, "2026-12-01", "2026-12-11")
    engine.execute(
        "INSERT INTO refresh_state (name, source_ref, fetched_at, detail) VALUES (?, 'x', 'x', "
        "'[{\"accession\": \"Q326\", \"filed\": \"2026-12-08\"}]')", (f"refresh_todo:{NVDA}",),
    )  # fmt: skip
    assert known_through(engine, NVDA, date(2026, 12, 14)) == date(2026, 12, 7)
    assert known_through(engine, CIK, date(2026, 12, 14)) == date(2026, 12, 11)


def _past_due(engine, due="2026-12-09"):
    engine.execute(
        "INSERT INTO filing_status (cik, period_end, form, category_source, due_date, status, "
        "evaluated_at) VALUES (?, '2026-10-25', '10-Q', 's', ?, 'stale', 'x')", (CIK, due),
    )  # fmt: skip
    engine.execute("INSERT INTO refresh_state (name, source_ref, fetched_at) VALUES (?, 'r', 'x')",
                   (f"backfill:{CIK}",))  # fmt: skip


def test_a_past_due_name_is_asked_directly_while_a_day_is_missing(make_client, dbs, clock):
    """A closure by executive order leaves a day pending for 30 days; one request per past-due
    name settles whether it filed, so the overdue reading does not wait for the index."""
    engine, _ = dbs
    _past_due(engine)
    days(engine, "2026-12-04", "2026-12-04")
    idx = {"2026-12-04": index("2026-12-04"), "2026-12-07": DENIED, "2026-12-08": DENIED,
           "2026-12-09": index("2026-12-09"), "2026-12-10": index("2026-12-10")}  # fmt: skip
    report, _ = quiet_run(make_client, dbs, clock, idx, morning("2026-12-11"))
    assert report.rechecked == ["XSEM"] and report.read_through == "2026-12-04"
    assert "filing list asked directly: XSEM" in format_report(report)
    assert known_through(engine, CIK, date(2026, 12, 11)) == date(2026, 12, 10)
    engine.execute("UPDATE filing_status SET due_date = '2026-12-11'")  # not past due: not asked
    report, _ = quiet_run(make_client, dbs, clock, idx, morning("2026-12-11"))
    assert report.rechecked == []


def test_an_aborted_run_does_not_say_nothing_was_filed(make_client, dbs, clock):
    from tests.conftest import ok

    engine, _ = dbs
    days(engine, "2026-12-04", "2026-12-04")
    engine.execute("INSERT INTO refresh_state (name, source_ref, fetched_at) VALUES (?, 'r', 'x')",
                   (f"backfill:{CIK}",))  # fmt: skip
    idx = {"2026-12-04": index("2026-12-04"), "2026-12-07": ok(b"", 429)}
    report, _ = quiet_run(make_client, dbs, clock, idx, morning("2026-12-10"))
    text = format_report(report)
    assert "no watchlist company filed; nothing to update" not in text
    assert "SEC data is read only through 2026-12-04" in text


def test_end_box_says_how_far_sec_data_was_read(dbs):
    from engine.refresh import RunReport
    from tests.test_run_refresh_script import run_refresh as script

    engine, _ = dbs
    rep = RunReport(1, "scheduled", "x", read_through="2026-12-04", error="throttle")
    assert "SEC data is read only through 2026-12-04" in script.waiting_summary(engine, rep)
    rep = RunReport(
        1, "scheduled", "x", read_through="2026-12-29", days={"2026-12-29": "processed"}
    )
    assert script.waiting_summary(engine, rep) is None


def test_a_late_filing_on_an_unread_day_ends_the_overdue_reading(make_client, dbs, clock):
    """Every day through the due date is read, a later one is not: the report may have been
    filed late on that day, so the filing list is asked again on each run."""
    engine, _ = dbs
    _past_due(engine, "2026-12-04")
    days(engine, "2026-12-03", "2026-12-04")
    idx = {"2026-12-04": index("2026-12-04"), "2026-12-07": DENIED, "2026-12-08": DENIED}
    report, _ = quiet_run(make_client, dbs, clock, idx, morning("2026-12-09"))
    assert report.rechecked == ["XSEM"]
    report, _ = quiet_run(make_client, dbs, clock, idx, morning("2026-12-09"))
    assert report.rechecked == []  # known through yesterday: not asked twice a day


def test_overdue_names_the_last_day_read_when_later_days_are_unread(dbs):
    engine, _ = dbs
    nvda(engine)
    days(engine, "2026-12-01", "2026-12-04")
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-07"))  # a Monday
    assert rec.status == "overdue" and "read only through" not in rec.note
    rec = status.refresh_status(engine, None, NVDA, "NVDA", at("2026-12-10"))
    assert rec.status == "overdue" and "SEC data read only through 2026-12-04" in rec.note

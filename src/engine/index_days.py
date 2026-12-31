"""How far SEC data has been read (D-SEC-36): what a "not filed" statement may rest on.

`read_through` = the last day up to which every daily index was read or written off.
`known_through` = the same for one company: earlier when one of its filings is in a read
index but not yet in the stored filing list, later when its filing list was fetched fresh
after the past-due check of the refresh (`filing_list:<cik>` in `refresh_state`).
Both are None when no index day was ever stored (nothing to limit).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from engine.calendars import federal_holiday, market_date

TODO_STATE = "refresh_todo:"  # a company's matched filings not finished yet (D-SEC-34)
LIST_STATE = "filing_list:"  # when the company's submissions list was last fetched fresh
REASK_DAYS = 30


def read_through(engine: sqlite3.Connection, today: date) -> date | None:
    days = {
        date.fromisoformat(r[0]): r[1]
        for r in engine.execute("SELECT day, status FROM refresh_day").fetchall()
    }
    if not days:
        return None
    first = min(days)
    through, day = first - timedelta(days=1), first
    while day < today:
        if day.weekday() < 5:
            status = days.get(day)
            settled = status == "processed" or bool(federal_holiday(day))
            old = (today - day).days > REASK_DAYS and status != "pending"
            if not (settled or old):
                break
            through = day
        day += timedelta(days=1)
    return through


def up_to_date(known: date, today: date) -> bool:
    """Whether no business day (federal holidays aside) lies between `known` and `today`."""
    day = known + timedelta(days=1)
    while day < today:
        if day.weekday() < 5 and not federal_holiday(day):
            return False
        day += timedelta(days=1)
    return True


def known_through(engine: sqlite3.Connection, cik: str, today: date) -> date | None:
    known = read_through(engine, today)
    if known is None:
        return None
    state = {
        r[0]: r
        for r in engine.execute(
            "SELECT name, fetched_at, detail FROM refresh_state WHERE name IN (?, ?)",
            (LIST_STATE + cik, TODO_STATE + cik),
        )
    }
    fetched = state.get(LIST_STATE + cik)
    if fetched:  # complete up to the day before it was fetched
        day = market_date(datetime.fromisoformat(fetched["fetched_at"])) - timedelta(days=1)
        known = max(known, day)
    todo = state.get(TODO_STATE + cik)
    for item in json.loads(todo["detail"]) if todo else []:
        listed = engine.execute(
            "SELECT 1 FROM filing WHERE accession = ?", (item["accession"],)
        ).fetchone()
        if listed is None:
            known = min(known, date.fromisoformat(item["filed"]) - timedelta(days=1))
    return known

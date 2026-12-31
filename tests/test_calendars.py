from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from engine.calendars import easter, federal_holiday, market_date, nyse_holiday


def _days(year, fn):
    d, out = date(year, 1, 1), []
    while d.year == year:
        if fn(d):
            out.append(d.strftime("%m-%d"))
        d += timedelta(days=1)
    return out


@pytest.mark.parametrize(
    ("year", "want"),
    [  # NYSE's published closures (regular full days only)
        (1999, "01-01 01-18 02-15 04-02 05-31 07-05 09-06 11-25 12-24"),  # 12-31 traded
        (2010, "01-01 01-18 02-15 04-02 05-31 07-05 09-06 11-25 12-24"),  # 12-31 traded
        (2021, "01-01 01-18 02-15 04-02 05-31 07-05 09-06 11-25 12-24"),  # Juneteenth traded
        (2022, "01-17 02-21 04-15 05-30 06-20 07-04 09-05 11-24 12-26"),  # New Year on a Saturday
        (2023, "01-02 01-16 02-20 04-07 05-29 06-19 07-04 09-04 11-23 12-25"),
        (2024, "01-01 01-15 02-19 03-29 05-27 06-19 07-04 09-02 11-28 12-25"),
        (2026, "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25"),
        (2027, "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24"),
    ],
)
def test_nyse_holidays_match_the_published_calendars(year, want):
    assert _days(year, nyse_holiday) == want.split()


def test_nyse_sessions_that_must_never_count_as_holidays():
    for d in ("1997-01-20", "2020-06-19", "2021-06-18", "2021-12-31", "2026-10-12", "2026-11-11"):
        assert nyse_holiday(date.fromisoformat(d)) is None, d


def test_federal_holidays_with_observed_dates():
    want = "01-01 01-19 02-16 05-25 06-19 07-03 09-07 10-12 11-11 11-26 12-25"
    assert " ".join(_days(2026, federal_holiday)) == want
    assert federal_holiday(date(2021, 12, 31)) == "New Year's Day"  # 2022-01-01 was a Saturday
    assert federal_holiday(date(2026, 12, 24)) is None  # an executive-order closure at most
    assert federal_holiday(date(2026, 4, 3)) is None  # Good Friday: EDGAR is open


def test_easter_and_market_date():
    assert [easter(y) for y in (2000, 2008, 2024, 2026)] == [
        date(2000, 4, 23), date(2008, 3, 23), date(2024, 3, 31), date(2026, 4, 5),
    ]  # fmt: skip
    # 21:41 in New York on 4 December is already the 5th in UTC (AUD-8)
    assert market_date(datetime(2026, 12, 5, 2, 41, tzinfo=UTC)) == date(2026, 12, 4)

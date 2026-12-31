"""US market date, federal holidays and NYSE holidays, computed (no download).

- `market_date`: SEC's and the exchanges' business day is US Eastern (D-SEC-16).
- `federal_holiday`: 5 U.S.C. 6103 with observed dates (Saturday → the Friday before, Sunday →
  the Monday after). SEC publishes no daily index on these days (D-SEC-33). EDGAR also closes
  on days set by executive order: those are not computable and stay "missing".
- `nyse_holiday`: the regular full-day closures (NYSE Rule 7.2), from 1998 (first Martin
  Luther King Jr. Day closure). New Year's Day on a Saturday is not observed on the Friday,
  because that Friday ends the year. Special closures (storms, days of mourning) are not
  computed, so they are never treated as holidays here (D-STO-42).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

MARKET_TZ = ZoneInfo("America/New_York")
NYSE_FROM = 1998


def market_date(now: datetime) -> date:
    """Today's date in US Eastern time (SEC's business day)."""
    return now.astimezone(MARKET_TZ).date()


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_monday_of_may(year: int) -> date:
    d = date(year, 5, 31)
    return d - timedelta(days=d.weekday())


def _observed(d: date) -> date:
    return d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))


def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous / Meeus algorithm)."""
    a, (b, c) = year % 19, divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=256)
def _federal(year: int) -> dict[date, str]:
    out = {
        _observed(date(year, 1, 1)): "New Year's Day",  # may fall on 31 Dec of the year before
        _nth(year, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth(year, 2, 0, 3): "Washington's Birthday",
        _last_monday_of_may(year): "Memorial Day",
        _observed(date(year, 7, 4)): "Independence Day",
        _nth(year, 9, 0, 1): "Labor Day",
        _nth(year, 10, 0, 2): "Columbus Day",
        _observed(date(year, 11, 11)): "Veterans Day",
        _nth(year, 11, 3, 4): "Thanksgiving Day",
        _observed(date(year, 12, 25)): "Christmas Day",
    }
    if year >= 2021:
        out[_observed(date(year, 6, 19))] = "Juneteenth"
    return out


def federal_holiday(d: date) -> str | None:
    """Name of the US federal holiday observed on `d`, or None."""
    return _federal(d.year).get(d) or _federal(d.year + 1).get(d)


@lru_cache(maxsize=256)
def _nyse(year: int) -> dict[date, str]:
    if year < NYSE_FROM:
        return {}
    out = {
        _nth(year, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth(year, 2, 0, 3): "Washington's Birthday",
        easter(year) - timedelta(days=2): "Good Friday",
        _last_monday_of_may(year): "Memorial Day",
        _observed(date(year, 7, 4)): "Independence Day",
        _nth(year, 9, 0, 1): "Labor Day",
        _nth(year, 11, 3, 4): "Thanksgiving Day",
        _observed(date(year, 12, 25)): "Christmas Day",
    }
    new_year = date(year, 1, 1)
    if new_year.weekday() != 5:
        out[_observed(new_year)] = "New Year's Day"
    if year >= 2022:
        out[_observed(date(year, 6, 19))] = "Juneteenth"
    return out


def nyse_holiday(d: date) -> str | None:
    """Name of the regular NYSE full-day closure on `d`, or None (also None before 1998)."""
    return _nyse(d.year).get(d)

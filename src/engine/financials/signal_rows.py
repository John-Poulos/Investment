"""M04 signal rows whose `as_of` can go backwards (D-M04-110).

An M04 row is dated by its newest input (a filing, an 8-K, a due date), and readers take the
newest `as_of`. When that input stops counting (an 8-K 3.01 resolved, a late filing ingested, a
"no data" row dated on the day it was written), the row computed now is dated earlier and the
old one would stay "newest". `write` stores the row and then deletes the rows of the same
company, signal and timeframe that are dated later:

- only after a settled reading: a missing input never deletes anything (`settled=False` or a
  `missing` row), so an outage cannot wipe a reading;
- only rows dated up to the run's day: a run for a past day never touches later history;
- rows dated the same day or earlier (the history) are never touched;
- only when the caller passes a `dropped` list, where every deleted row is named: the pass
  prints it in the refresh report.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from engine.sec.identity import normalize_cik
from engine.signals import TIMEFRAMES, write_signal

MODULE = "M04"


def supersede(
    engine: sqlite3.Connection,
    cik: str,
    signal: str,
    as_of: str,
    today: str,
    dropped: list[str],
    *,
    timeframes: Sequence[str] = TIMEFRAMES,
    ticker: str | None = None,
) -> int:
    """Delete the signal's rows dated after `as_of` and up to `today`; name them in
    `dropped`. Caller owns the transaction."""
    norm = normalize_cik(cik) or cik
    where = (
        "cik = ? AND module_id = ? AND signal = ? AND as_of > ? AND as_of <= ? AND timeframe IN "
        f"({','.join('?' * len(timeframes))})"
    )
    args = (norm, MODULE, signal, as_of, today, *timeframes)
    old = engine.execute(
        f"SELECT DISTINCT as_of, value, value_text FROM signal WHERE {where} ORDER BY as_of", args
    ).fetchall()
    if not old:
        return 0
    n = engine.execute(f"DELETE FROM signal WHERE {where}", args).rowcount
    for day, value, text in old:
        what = text if text is not None else f"{value:g}" if value is not None else "missing"
        dropped.append(f"{ticker or norm}: {signal} {what} dated {day} removed (now dated {as_of})")
    return n


def write(
    engine: sqlite3.Connection,
    *,
    cik: str,
    signal: str,
    as_of: str,
    today: str | None = None,
    dropped: list[str] | None = None,
    settled: bool | None = None,
    timeframes: Sequence[str] = TIMEFRAMES,
    **kw,
) -> int:
    """`write_signal`, then `supersede`. `settled` says the reading is decided; by default a
    row with a value is and a missing row is not (a state like "not active" may say so)."""
    n = write_signal(engine, cik=cik, signal=signal, as_of=as_of, timeframes=timeframes, **kw)
    if settled is None:
        settled = kw.get("missing") is None
    if settled and today is not None and dropped is not None:
        supersede(engine, cik, signal, as_of, today, dropped, timeframes=timeframes,
                  ticker=kw.get("ticker"))  # fmt: skip
    return n


def lines(dropped: list[str]) -> list[str]:
    """The refresh report's lines (none when nothing was removed)."""
    if not dropped:
        return []
    return [
        f"  signal rows of a resolved state removed (D-M04-110): {len(dropped)}",
        *(f"    {d}" for d in dropped),
    ]

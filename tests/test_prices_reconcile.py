"""Late adjustments, withdrawn bars and holiday bars (AUD-10, AUD-22; D-STO-42, D-STO-43)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from engine.prices.store import refresh_prices, update_symbol, write_bars
from tests.test_prices import NOW, bar, client


def adj(d: str, close: float, adj_close: float, **kw) -> dict:
    factor = adj_close / close
    b = bar(d, close, **kw)
    return b | {k: b[k] * factor for k in ("adjOpen", "adjHigh", "adjLow", "adjClose")}


def stored(engine, symbol="META") -> dict[str, float]:
    sql = "SELECT date, adj_close FROM price_bar WHERE symbol = ? ORDER BY date"
    return {r[0]: r[1] for r in engine.execute(sql, (symbol,))}


def put(engine, rows, symbol="META"):
    write_bars(engine, symbol, rows, NOW)
    engine.execute("INSERT INTO price_fetch (symbol, last_fetched_at, last_outcome, bars) VALUES "
                   "(?, 'x', 'ok', ?)", (symbol, len(rows)))  # fmt: skip


def test_a_split_posted_late_refetches_the_history(dbs):
    """10:1 split on 10-07, posted a day late: the stored series read 1000, 1000, 100, 100."""
    engine, _ = dbs
    put(engine, [bar("2026-09-25", 1000), bar("2026-10-06", 1000), bar("2026-10-07", 100)])
    fixed = [adj("2026-10-06", 1000, 100), bar("2026-10-07", 100, split=10), bar("2026-10-08", 101)]
    c, t = client(engine, [(200, fixed), (200, [adj("2026-09-25", 1000, 100), *fixed])])
    u = update_symbol(engine, c, "META", None, NOW)
    assert u.full and t.calls[1][1]["startDate"] == "1962-01-02"
    assert "changed in the overlap" in u.detail
    assert list(stored(engine).values()) == [100, 100, 100, 101]


def test_a_dividend_posted_late_refetches_and_rounding_noise_does_not(dbs):
    engine, _ = dbs
    put(engine, [bar("2026-09-25", 50), bar("2026-10-06", 50), bar("2026-10-07", 50)])
    noise = [adj("2026-10-06", 50, 50.00000001), bar("2026-10-07", 50), bar("2026-10-08", 51)]
    c, t = client(engine, [(200, noise)])
    assert not update_symbol(engine, c, "META", None, NOW).full and len(t.calls) == 1
    late = [adj("2026-10-06", 50, 49.5), bar("2026-10-07", 50, div=0.5), bar("2026-10-08", 51)]
    c, t = client(engine, [(200, late), (200, [adj("2026-09-25", 50, 49.5), *late])])
    assert update_symbol(engine, c, "META", None, NOW).full
    assert stored(engine)["2026-09-25"] == 49.5


@pytest.mark.parametrize("reply", [[], [bar("2026-10-08", 101)]])
def test_an_empty_or_cut_history_reply_never_deletes_bars(dbs, reply):
    engine, _ = dbs
    days = [date(2026, 8, 3) + timedelta(days=i) for i in range(60)]
    rows = [bar(d.isoformat(), 100) for d in days if d.weekday() < 5]
    put(engine, rows)
    before = stored(engine)
    new = [bar("2026-10-01", 100), bar("2026-10-08", 101, div=1.0)]
    c, _ = client(engine, [(200, new), (200, reply)])
    u = update_symbol(engine, c, "META", None, NOW)
    assert u.outcome == "failed" and "stored bars kept" in u.detail
    assert stored(engine) == before  # retried on the next run: the newest stored day is the same
    c, _ = client(engine, [(200, [])])
    assert update_symbol(engine, c, "META", None, NOW).outcome == "ok" and stored(engine) == before


def test_a_withdrawn_bar_is_removed_inside_the_reply_only(dbs):
    engine, _ = dbs
    put(engine, [bar(f"2026-10-{n:02d}", 10) for n in (1, 2, 5, 6, 7, 8)])
    # the reply covers 10-05 to 10-08 without 10-06; the history confirms it is gone
    short = [bar(f"2026-10-{n:02d}", 10) for n in (5, 7, 8)]
    history = [bar("2026-10-01", 10), bar("2026-10-02", 10), *short]
    c, t = client(engine, [(200, short), (200, history)])
    u = update_symbol(engine, c, "META", None, NOW)
    assert list(stored(engine)) == [f"2026-10-{n:02d}" for n in (1, 2, 5, 7, 8)]
    assert "withdrawn bar removed: 2026-10-06" in u.detail and len(t.calls) == 2
    assert engine.execute("SELECT bars FROM price_fetch").fetchone()[0] == 5


def test_a_short_reply_alone_does_not_delete_a_real_session(dbs):
    """A vendor glitch leaves 10-06 out once: a tracked name is next fetched 3 days later, from
    after that day, so the hole would have stayed."""
    engine, _ = dbs
    rows = [bar(f"2026-10-{n:02d}", 10) for n in (1, 2, 5, 6, 7, 8)]
    put(engine, rows)
    c, _ = client(engine, [(200, [rows[2], rows[4], rows[5]]), (200, rows)])
    u = update_symbol(engine, c, "META", None, NOW)
    assert u.outcome == "ok" and "2026-10-06" in stored(engine) and "removed" not in u.detail
    c, _ = client(engine, [(200, [rows[2], rows[4], rows[5]]), (429, b"x")])
    assert update_symbol(engine, c, "META", None, NOW).outcome == "throttled"
    assert len(stored(engine)) == 6  # no confirmation, nothing deleted


def test_a_bar_on_a_market_holiday_is_not_stored(dbs):
    engine, _ = dbs
    put(engine, [bar("2026-12-23", 10), bar("2026-12-24", 10)])
    c, _ = client(engine, [(200, [bar("2026-12-23", 10), bar("2026-12-24", 10),
                                  bar("2026-12-25", 10), bar("2026-12-28", 11)])])  # fmt: skip
    u = update_symbol(engine, c, "META", None, NOW)
    assert list(stored(engine)) == ["2026-12-23", "2026-12-24", "2026-12-28"]
    assert "2026-12-25" in u.detail and u.outcome == "ok"


def test_stored_holiday_bars_are_purged_once_and_history_is_kept(dbs):
    engine, _ = dbs
    genuine = ["1980-01-21", "1997-01-20", "2020-06-19", "2021-06-18", "2021-12-31", "2026-11-11"]
    older = ["2010-12-24"]  # a closure, but outside the purge's years: left alone
    put(engine, [bar(d, 10) for d in [*genuine, *older, "2026-12-24", "2026-12-25"]])
    put(engine, [bar("2026-12-24", 20), bar("2026-12-25", 20)], "AAPL")
    c, _ = client(engine, [(429, b"x"), (429, b"x")])
    rep = refresh_prices(engine, c, {"META": None}, NOW)
    assert set(stored(engine)) == {*genuine, *older, "2026-12-24"}
    assert list(stored(engine, "AAPL")) == ["2026-12-24"]
    [line] = [x for x in rep.lines() if "holiday" in x]
    assert "2 stored bars" in line and "2026-12-25 (AAPL, META)" in line
    span = engine.execute("SELECT last_date, bars FROM price_fetch WHERE symbol = 'AAPL'")
    assert tuple(span.fetchone()) == ("2026-12-24", 1)
    engine.execute("UPDATE price_bar SET date = '2026-12-25' WHERE symbol = 'AAPL'")
    rep = refresh_prices(engine, c, {"META": None}, NOW)  # once only
    assert list(stored(engine, "AAPL")) == ["2026-12-25"]

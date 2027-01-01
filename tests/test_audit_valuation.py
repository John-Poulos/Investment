"""Audit fixes in M08 (docs/M08_VALUATION.md D-M08-19…27): AUD-5, 28, 29, 31, 48, 56, 57."""

from __future__ import annotations

import json

import pytest

from engine.themes import tiers
from engine.valuation import estimates, params, step
from engine.valuation.asof import Known
from engine.valuation.measures import snapshot
from tests.test_valuation import (
    MF,
    MSTR,
    NO_MODELS,
    NOW,
    TODAY,
    M,
    P,
    _app,
    annual_co,
    bars,
    base,
    confirm_stage,
    cover,
    entity,
    fact,
    rows_of,
)
from tests.test_valuation_estimates import IBM_RAW, IBMX, ibm_co, put

DAY = "2026-10-09"


def reply(**fy1) -> bytes:
    """The IBM reply with FY1 fields replaced."""
    d = json.loads(IBM_RAW)
    d["estimates"][1].update(fy1)
    return json.dumps(d).encode()


def losses(now: str, then: str) -> bytes:
    return reply(
        eps_estimate_average=now,
        eps_estimate_average_30_days_ago=then,
        eps_estimate_average_90_days_ago=then,
    )


# --- AUD-5: the sign of a revision on a negative base ---


@pytest.mark.parametrize(
    ("now", "then", "want", "band"),
    [
        (-2.0, -1.0, -100.0, "down"),  # the expected loss widened
        (-0.5, -1.0, 50.0, "up"),  # it narrowed
        (2.0, 1.0, 100.0, "up"),
        (0.5, 1.0, -50.0, "down"),
        (-1.0, -1.0, 0.0, "flat"),
    ],
)
def test_revision_sign_follows_the_direction_of_the_estimate(now, then, want, band):
    r = estimates.revision(now, then, 0.10)
    assert r.value == pytest.approx(want) and estimates.band(r, P) == band


def test_a_wider_expected_loss_reads_down_and_names_the_negative_base(dbs):
    engine, _ = dbs
    ibm_co(engine)
    put(engine, IBMX, "IBMX", losses("-0.2095", "-0.2014"), DAY)
    step.valuation_pass(engine, {"IBMX": IBMX}, NOW, mf=NO_MODELS)
    er = rows_of(engine, IBMX, "est_revision")[0]
    assert er["value"] == pytest.approx(-4.0218, abs=1e-3) and er["value_text"] == "down"
    assert "negative EPS base" in er["method"]
    assert er["method"].count("negative EPS base") == 2  # FY1 30 and 90 days, not FY2


def test_the_pass_corrects_a_stored_wrong_sign_row_and_leaves_older_weeks(dbs):
    engine, _ = dbs
    ibm_co(engine)
    put(engine, IBMX, "IBMX", losses("-2.0", "-1.0"), DAY)
    step.valuation_pass(engine, {"IBMX": IBMX}, NOW, mf=NO_MODELS)
    engine.execute(  # as the old formula stored this week, and an older one
        "UPDATE signal SET value = 100, value_text = 'up' WHERE signal = 'est_revision'"
    )
    cols = [
        r["name"]
        for r in engine.execute("PRAGMA table_info(signal)")
        if not r["pk"] or r["name"] != "signal_id"
    ]
    sel = ", ".join("'2026-10-02'" if c == "as_of" else c for c in cols)
    engine.execute(
        f"INSERT INTO signal ({', '.join(cols)}) SELECT {sel} FROM signal "
        "WHERE signal = 'est_revision'"
    )
    step.valuation_pass(engine, {"IBMX": IBMX}, NOW, mf=NO_MODELS)
    got = {
        (r["as_of"], r["value"], r["value_text"])
        for r in engine.execute("SELECT * FROM signal WHERE signal = 'est_revision'")
    }
    assert got == {(DAY, -100.0, "down"), ("2026-10-02", 100.0, "up")}


# --- AUD-28: "non-operating earnings" and the EV/EBIT headline (owner 4a, D-M08-27) ---


def test_net_income_above_operating_income_moves_the_headline_to_ev_ebit(dbs):
    engine, _ = dbs
    a = "0000000601"
    annual_co(engine, a, "GAIN", [base(2024), base(2025, oi=94, ni=134)], close=100.0)
    confirm_stage(engine, a, "mature")
    r = step.evaluate(engine, "GAIN", a, DAY, TODAY, P, NO_MODELS, with_peers=False)
    rows = {o.signal: o for o in r.rows}
    for sig in ("val_pe_ttm", "valuation_multiple"):
        assert "non-operating earnings: net income 134M exceeds operating income 94M" in (
            rows[sig].method
        )
    assert r.headline.measure == "val_ev_ebit" and r.route.beside == "val_pe_ttm"
    assert r.headline.value == pytest.approx((10000 + 300 - 200) / 94)
    assert rows["val_pe_ttm"].value == pytest.approx(100 / 1.34)  # still shown (D10)
    assert "beside: P/E TTM (GAAP)" in rows["valuation_multiple"].method
    assert r.headline_pctile is r.pctiles["val_ev_ebit"]
    assert "non-operating earnings" not in rows["val_ev_ebit"].method
    assert "non-operating earnings" in step.line(r)
    b = "0000000602"
    annual_co(engine, b, "PLAIN", [base(2024), base(2025)])
    confirm_stage(engine, b, "mature")
    r = step.evaluate(engine, "PLAIN", b, DAY, TODAY, P, NO_MODELS, with_peers=False)
    assert all("non-operating earnings" not in o.method for o in r.rows)
    assert r.headline.measure == "val_pe_ttm"


def test_a_distorted_pe_stays_the_headline_when_ev_ebit_is_missing_or_the_owner_chose_it(dbs):
    engine, _ = dbs
    a = "0000000603"
    annual_co(engine, a, "NOEV", [base(2024), base(2025, oi=94, ni=134, debt=None)], close=100.0)
    confirm_stage(engine, a, "mature")
    r = step.evaluate(engine, "NOEV", a, DAY, TODAY, P, NO_MODELS, with_peers=False)
    assert r.headline.measure == "val_pe_ttm" and "EV/EBIT is missing: P/E kept" in r.route.why
    b = "0000000604"
    annual_co(engine, b, "OWNS", [base(2024), base(2025, oi=94, ni=134)], close=100.0)
    confirm_stage(engine, b, "mature")
    own = {"ticker": "OWNS", "headline": "val_pe_ttm", "reason": "test"}
    p = params.parse({"version": "v1", "company": [own]})
    r = step.evaluate(engine, "OWNS", b, DAY, TODAY, p, NO_MODELS, with_peers=False)
    assert r.headline.measure == "val_pe_ttm" and r.route.basis == "owner override"


def test_a_profit_made_only_outside_operations_has_no_headline_multiple(dbs):
    engine, _ = dbs
    a = "0000000605"
    annual_co(engine, a, "LOSSOP", [base(2024), base(2025, oi=-20, ni=134)], close=100.0)
    confirm_stage(engine, a, "mature")
    r = step.evaluate(engine, "LOSSOP", a, DAY, TODAY, P, NO_MODELS, with_peers=False)
    assert r.headline.measure == "val_ev_ebit" and r.headline.text == "not_meaningful"


def test_the_label_is_a_note_on_the_tab(tmp_path, monkeypatch):
    a = "0000000601"

    def fill(engine):
        annual_co(engine, a, "GAIN", [base(2024), base(2025, oi=94, ni=134)], close=100.0)

    html = _app(tmp_path, monkeypatch, fill, ["GAIN"]).get("/c/GAIN?tab=valuation").text
    assert '<td class="warn">non-operating earnings: net income 134M' in html


# --- AUD-29: FY1 for 52/53-week filers ---


@pytest.mark.parametrize("reported", ["2026-09-26", "2026-09-30", "2026-10-03"])
def test_fy1_is_never_the_reported_year_of_a_52_53_week_filer(reported):
    mk = estimates.EstRow
    rows = tuple(mk("fiscal year", f"{y}-09-30", {}, {}) for y in (2026, 2027, 2028))
    snap = estimates.Snap("AAPX", "2026-11-06", "u", rows)
    fy1, fy2, _ = estimates.fiscal_years(snap, reported, "2026-11-06")
    assert (fy1.period_end, fy2.period_end) == ("2027-09-30", "2028-09-30")


# --- AUD-31: preferred held as temporary equity ---

TEMP = "TemporaryEquityCarryingAmountAttributableToParent"


def pref_co(engine, cik, **tags):
    """A filer whose FY2025 balance sheet carries the given preferred facts ($M or shares)."""
    annual_co(engine, cik, "PREF", [base(2024), base(2025)])
    acc = f"{cik}-26-021504"
    for tag, v in tags.items():
        flow = "Dividends" in tag
        shares = "Shares" in tag
        per = tag.endswith(("LiquidationPreference", "PerShare")) and v < 1  # $ a share ÷ 1M
        fact(
            engine, cik, tag, "2025-01-01" if flow else None, "2025-12-31", v * M, "2026-02-15",
            unit="USD/shares" if per else "shares" if shares else "USD", acc=acc,
        )  # fmt: skip
    return snapshot(Known(engine, cik, TODAY), DAY)


def test_preferred_in_temporary_equity_is_added_to_ev(dbs):
    engine, _ = dbs
    s = pref_co(
        engine, "0000000611", PreferredStockValue=0, DividendsPreferredStock=70, **{TEMP: 900}
    )
    assert s.ev == pytest.approx((5000 + 300 + 900 - 200) * M)
    assert "+ preferred 900M (temporary equity)" in s.ev_text


def test_the_same_preferred_under_both_tags_is_added_once(dbs):
    engine, _ = dbs
    s = pref_co(engine, "0000000617", PreferredStockValue=900, **{TEMP: 900})
    assert s.ev == pytest.approx((5000 + 300 + 900 - 200) * M)
    assert "same amount under both tags" in s.ev_text


def test_preferred_known_but_without_a_carrying_value_makes_ev_incomplete(dbs):
    engine, _ = dbs
    s = pref_co(engine, "0000000612", PreferredStockValue=0, DividendsPreferredStock=70)
    assert s.ev is None and s.ev_missing.startswith("preferred (dividends on preferred 70M")
    assert s.m("val_ev_sales").missing.startswith("EV incomplete (preferred")
    s = pref_co(engine, "0000000613", PreferredStockSharesOutstanding=5)
    assert s.ev is None and "5,000,000 preferred shares outstanding" in s.ev_missing


def test_preferred_without_a_carrying_value_takes_the_stated_liquidation_preference(dbs):
    engine, _ = dbs
    total = "PreferredStockLiquidationPreferenceValue"
    plain = 5000 + 300 - 200
    s = pref_co(engine, "0000000618", DividendsPreferredStock=70, **{total: 5750})
    assert s.ev == pytest.approx((plain + 5750) * M)
    assert "+ preferred 5,750M (liquidation preference)" in s.ev_text
    assert "preferred has no carrying value at 2025-12-31" in s.ev_text
    # $1,000 a share × 2M shares, when no total is stated
    per = {"PreferredStockLiquidationPreference": 1000 / M}
    s = pref_co(engine, "0000000619", PreferredStockSharesOutstanding=2, **per)
    assert s.ev == pytest.approx((plain + 2000) * M)
    assert "1,000.00 a share × 2,000,000 preferred shares" in s.ev_text
    # a carrying value wins over the preference; no preferred outstanding → nothing added
    s = pref_co(engine, "0000000620", PreferredStockValue=900, **{total: 1200})
    assert s.ev == pytest.approx((plain + 900) * M)
    s = pref_co(engine, "0000000621", PreferredStockSharesOutstanding=0, **{total: 1200})
    assert s.ev == pytest.approx(plain * M)
    # a preference per share without a share count at that date gives no amount
    s = pref_co(engine, "0000000622", DividendsPreferredStock=70, **per)
    assert s.ev is None and "no liquidation preference stated" in s.ev_missing


def test_an_older_liquidation_preference_is_named_never_carried_forward(dbs):
    engine, _ = dbs
    a = "0000000623"
    pref_co(engine, a, DividendsPreferredStock=70)
    fact(engine, a, "PreferredStockLiquidationPreferenceValue", None, "2024-12-31", 5750 * M,
         "2025-02-15", acc=f"{a}-25-021504")  # fmt: skip
    s = snapshot(Known(engine, a, TODAY), DAY)
    assert s.ev is None
    assert "liquidation preference last stated 5,750M at 2024-12-31" in s.ev_missing


def test_no_preferred_and_unidentified_temporary_equity_leave_ev_as_it_was(dbs):
    engine, _ = dbs
    plain = (5000 + 300 - 200) * M
    s = pref_co(engine, "0000000614", PreferredStockValue=0, PreferredStockSharesOutstanding=0)
    assert s.ev == pytest.approx(plain)
    # redeemable common (a SPAC's class A) is already in the cover count: named, not added
    s = pref_co(engine, "0000000615", **{TEMP: 400})
    assert s.ev == pytest.approx(plain) and "temporary equity 400M not added" in s.ev_text
    # preferred redeemed in the year: the carrying value is tagged as zero
    s = pref_co(engine, "0000000616", DividendsPreferredStock=10, **{TEMP: 0})
    assert s.ev == pytest.approx(plain)


# --- AUD-48: tracked names are not asked ---


def test_tracked_names_read_not_requested_and_apart_from_missed_ones(dbs):
    engine, _ = dbs
    ibm_co(engine)
    a = "0000000621"
    annual_co(engine, a, "TRKD", [base(2024), base(2025)])
    tiers.add_tracked(engine, a, "TRKD", reason="t", theme_key=None, by="owner", now=NOW)
    vp = step.valuation_pass(engine, {"IBMX": IBMX, "TRKD": a}, NOW, mf=NO_MODELS)
    text = "\n".join(step.summary_lines(vp))
    assert "no usable estimate snapshot (missed, budget or no coverage): IBMX\n" in text + "\n"
    assert "estimates not requested (tracked tier): TRKD" in text
    for sig in ("est_revision", "peg", "val_pe_fwd"):
        m = rows_of(engine, a, sig)[0]["method"]
        assert m.startswith("missing: no estimate snapshot: not requested (tracked tier"), sig
    # once promoted it is asked, so the old wording returns
    tiers.promote(engine, a, "owner", NOW)
    vp = step.valuation_pass(engine, {"TRKD": a}, NOW, mf=NO_MODELS)
    assert "no coverage): TRKD" in "\n".join(step.summary_lines(vp))


# --- AUD-56: a split between the snapshot and the close ---


def test_forward_pe_puts_eps_on_the_share_basis_of_the_close(dbs):
    engine, _ = dbs
    ibm_co(engine)  # close 20 × 12.3121 on 2026-10-09
    put(engine, IBMX, "IBMX", IBM_RAW, "2026-10-02")
    plain = step.evaluate(engine, "IBMX", IBMX, DAY, TODAY, P, NO_MODELS, with_peers=False)
    assert "split" not in plain.snap.m("val_pe_fwd").detail
    close = 20 * 12.3121 / 10
    bars(engine, IBMX, "IBMX", [("2026-10-07", close, 0.0, 10.0), (DAY, close)])
    r = step.evaluate(engine, "IBMX", IBMX, DAY, TODAY, P, NO_MODELS, with_peers=False)
    fwd = r.snap.m("val_pe_fwd")
    assert fwd.value == pytest.approx(20.0) and "÷ 10 (split 2026-10-07 ×10" in fwd.detail
    assert r.peg.value == pytest.approx(plain.peg.value)
    # the live tab may read a snapshot newer than the close: the split between is undone
    engine.execute("DELETE FROM estimate_snapshot")
    put(engine, IBMX, "IBMX", reply(eps_estimate_average="1.23121"), "2026-10-07")
    r = step.evaluate(
        engine, "IBMX", IBMX, "2026-10-06", TODAY, P, NO_MODELS, with_peers=False, est_upto=TODAY
    )
    assert r.snap.missing  # no close within 5 days stored before the split
    bars(engine, IBMX, "IBMX", [("2026-10-06", close * 10)])
    r = step.evaluate(
        engine, "IBMX", IBMX, "2026-10-06", TODAY, P, NO_MODELS, with_peers=False, est_upto=TODAY
    )
    assert r.snap.m("val_pe_fwd").value == pytest.approx(20.0)


# --- AUD-57: mNAV needs the crypto value of the newest balance sheet ---


def test_mnav_is_missing_when_the_crypto_value_is_older_than_the_balance_sheet(dbs):
    engine, _ = dbs
    entity(engine, MSTR, "Strategy Inc", "MSTR", sic="7372")
    for end, filed in (("2026-03-31", "2026-05-01"), ("2026-06-30", "2026-08-01")):
        acc = fact(engine, MSTR, "StockholdersEquity", None, end, 50_000 * M, filed, "10-Q")
        if end == "2026-03-31":
            fact(engine, MSTR, "CryptoAssetFairValue", None, end, 60_000 * M, filed, "10-Q",
                 acc=acc)  # fmt: skip
    cover(engine, MSTR, "2026-07-30", "2026-08-01", 280 * M)
    bars(engine, MSTR, "MSTR", [("2026-07-01", 300.0), (DAY, 300.0)])
    r = step.evaluate(engine, "MSTR", MSTR, DAY, TODAY, P, MF, with_peers=False)
    m = r.snap.m("mnav")
    assert m.value is None and "last tagged at 2026-03-31, not at the newest balance sheet" in (
        m.missing
    )
    assert next(o for o in r.rows if o.signal == "valuation_multiple").missing == m.missing
    # before the June report the March value is the newest balance sheet's
    cover(engine, MSTR, "2026-04-28", "2026-05-01", 280 * M)
    s = snapshot(Known(engine, MSTR, TODAY), "2026-07-01")
    assert s.m("mnav").value == pytest.approx(84_000 / 60_000)

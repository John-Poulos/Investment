# ruff: noqa: E501  (fixture rows and expected log lines)
"""M03 Part 1: the curve map, curve series (breaks, renames, recasts, external revenue, shell
boundary), curve_stage and curve_type, the refresh hook, the owner script and the "Leaders &
curve" tab (docs/M03_LEADERS.md Part 1; D-M03-9…12, D-UI-41).

Fixtures: labelled synthetic `fact_dim` / `fact` rows on published figures in
tests/fixtures/m03 (README there); M04 Part 7a's real trimmed NVIDIA instances for the
segment table."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.financials import models as models_mod
from engine.financials import stage as m04_stage
from engine.leaders import curves, stage, step, views
from engine.signals import Source, write_signal
from tests.conftest import FIXTURES
from tests.test_technicals import load_script

ROOT = Path(__file__).resolve().parent.parent
M03 = FIXTURES / "m03"
NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
NO_MODELS = models_mod.ModelFile("none", ())
M = 1_000_000
AMZN, NVDA, INTC, MU, BA, INFQ = ("0001018724", "0001045810", "0000050863", "0000723125",
                                  "0000012927", "0002007825")  # fmt: skip
CONS, PHARMA = "0009300001", "0009300002"


def load_case(engine, name: str) -> dict:
    d = json.loads((M03 / name).read_text(encoding="utf-8"))
    cik = d["cik"]
    engine.execute(
        "INSERT OR REPLACE INTO entity (cik, name, fiscal_year_end, source_ref, fetched_at) "
        "VALUES (?, ?, ?, 't', 'n')",
        (cik, d["name"], d["fiscal_year_end"]),
    )
    engine.execute("INSERT OR IGNORE INTO ticker (ticker, cik, valid_from, source) VALUES "
                   "(?, ?, '2000-01-01', 't')", (d["ticker"], cik))  # fmt: skip
    filed = {}
    for acc, form, fdate, rdate in d["filings"]:
        filed[acc] = fdate
        engine.execute(
            "INSERT OR IGNORE INTO filing (accession, cik, form, filed, report_date, is_xbrl, "
            "ingested_at) VALUES (?, ?, ?, ?, ?, 1, 'n')",
            (acc, cik, form, fdate, rdate),
        )
        engine.execute("INSERT OR IGNORE INTO filing_cik (accession, cik) VALUES (?, ?)",
                       (acc, cik))  # fmt: skip
    for acc, s, e, v in d["company_revenue"]:
        engine.execute(
            "INSERT INTO fact (cik, taxonomy, tag, unit, period_start, period_end, value, "
            "accession, form, filed) VALUES (?, 'us-gaap', 'Revenues', 'USD', ?, ?, ?, ?, '10-K', ?)",
            (cik, s, e, v * M, acc, filed[acc]),
        )
    for acc, axis, member, s, e, v, *extra in d["fact_dim"]:
        pairs = sorted([f"{axis}={member}", *extra])
        engine.execute(
            "INSERT INTO fact_dim (cik, accession, form, filed, concept, axis, member, dims, "
            "period_start, period_end, value, unit) VALUES (?, ?, '10-K', ?, ?, ?, ?, ?, ?, ?, ?, 'USD')",
            (cik, acc, filed[acc], d["concept"], axis, member, ";".join(pairs), s, e, v * M),
        )
    return d


def cvd(engine, cik, state, as_of="2026-10-01"):
    write_signal(engine, cik=cik, module_id="M04", signal="cvd_state", as_of=as_of,
                 method="test", value_text=state, sources=[Source("T-1", as_of)])  # fmt: skip


def entry(ticker, member, label, cik=None, **kw) -> curves.CurveEntry:
    return curves.CurveEntry(member, label, ticker, cik, kw.pop("category", "cat"), **kw)


def cfile(*entries) -> curves.CurveFile:
    return curves.CurveFile("test.toml", tuple(entries))


def result(engine, e, companies=None, mf=NO_MODELS) -> step.CurveResult:
    return step.curve_result(engine, e, companies or {}, NOW, mf=mf)


def signal_rows(engine, cik, name, tf="MY"):
    return engine.execute(
        "SELECT * FROM signal WHERE cik = ? AND module_id = 'M03' AND signal = ? AND timeframe = ?",
        (cik, name, tf),
    ).fetchall()


# --- curve file (D-M03-2, D-M03-9) ---------------------------------------------------------------


def test_curve_file_parses_defaults_and_rejects_broken_entries(tmp_path):
    cf = curves.parse({"curve": [
        {"ticker": "amzn", "member": "AmazonWebServices", "label": "aws", "theme": "ai_infrastructure"},
        {"cik": "0001045810", "member": "company", "label": "nvda", "category": "chips",
         "type": "A", "axis": "product", "acquisition_years": ["FY2024"]},
    ]})  # fmt: skip
    aws, nv = cf.entries
    assert aws.ticker == "AMZN" and aws.category == "ai_infrastructure" and not aws.is_company
    assert nv.is_company and nv.type == "A" and nv.acquisition_years == ("FY2024",)
    assert cf.for_company("0001045810", "WHATEVER") == [nv]  # cik wins
    assert cf.for_company("0000000001", "AMZN") == [aws]
    bad = [
        ({"ticker": "X", "member": "m", "label": "x", "colour": 1}, "unknown field"),
        ({"ticker": "X", "member": "m", "label": "X-1"}, "label must be"),
        ({"ticker": "X", "member": "m", "label": "x", "type": "C"}, "type must be"),
        ({"ticker": "X", "member": "m", "label": "x", "axis": "geo"}, "axis must be"),
        ({"ticker": "X", "member": "m", "label": "x", "acquisition_years": ["2024"]}, "acquisition"),
        ({"ticker": "X", "label": "x"}, "needs a member"),
        ({"member": "m", "label": "x"}, "needs a cik or a ticker"),
        ({"cik": "123", "member": "m", "label": "x"}, "10 digits"),
    ]  # fmt: skip
    for item, msg in bad:
        with pytest.raises(curves.CurveFileError, match=msg):
            curves.parse({"curve": [item]})
    with pytest.raises(curves.CurveFileError, match="used twice"):
        curves.parse({"curve": [{"ticker": "A", "member": "m", "label": "x"},
                                {"ticker": "B", "member": "n", "label": "x"}]})  # fmt: skip
    p = tmp_path / "c.toml"
    p.write_text('[[curve]]\nticker = "A"\nmember = "m"\nlabel = "Bad Label"\n', encoding="utf-8")
    safe = curves.load_safe(p)
    assert safe.entries == () and "label must be" in safe.error
    assert curves.load_safe(tmp_path / "none.toml").entries == ()


def test_shipped_curve_file_is_valid():
    cf = curves.load(ROOT / "config" / "m03_curves.toml")
    assert {e.label for e in cf.entries} >= {"aws", "nvda_data_center", "intel_foundry", "infq"}


def test_member_key_ignores_prefix_case_and_suffixes():
    k = curves.member_key
    assert k("amzn:AmazonWebServicesSegmentMember") == k("AmazonWebServices") == "amazonwebservices"
    assert k("nvda:DataCenterMember") == k("datacenter")
    assert k("intc:IntelFoundryMember") != k("intc:IntelFoundryServicesMember")


# --- worked examples (brief; D-M03-4, -5) -------------------------------------------------------


def test_aws_2021_25_accelerating_not_past_inflection_and_type_b(dbs):
    engine, _ = dbs
    load_case(engine, "amzn_aws_synthetic_20261025.json")
    m04_stage.confirm(engine, AMZN, "2025-12-31", "mature", "owner", NOW)
    cvd(engine, AMZN, "NO_SLOWDOWN")
    r = result(engine, entry("AMZN", "AmazonWebServices", "aws"))
    assert [p.label for p in r.staged] == ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025"]
    h = {y.label: y for y in r.stage.history}
    assert h["FY2023"].raw is None and h["FY2023"].stage == "not_identified"  # one year below
    assert h["FY2024"].stage == "accelerating"  # 2 years below the 2022 peak, but rising
    assert r.stage.stage == "accelerating" and not r.stage.first_reading
    assert r.stage.growth == pytest.approx(128725 / 107556 - 1)
    assert r.basis == "total revenue" and "external unknown" in " ".join(r.notes)
    assert r.type_text == "B" and r.share == pytest.approx(0.1796, abs=1e-4)
    o = r.row("curve_stage")
    assert o.as_of == "2026-02-06" and o.text == "accelerating"
    assert "new curve or cycle? read with cvd_state NO_SLOWDOWN" in o.method
    assert any("accelerating — new curve or cycle? (cvd_state NO_SLOWDOWN)" in x
               for x in step.open_items([r]))  # fmt: skip


def test_nvda_data_center_product_axis_steep_and_unassigned(dbs):
    engine, _ = dbs
    load_case(engine, "nvda_data_center_synthetic_20261025.json")
    r = result(engine, entry("NVDA", "DataCenter", "nvda_data_center"))
    assert r.found.role == "product"
    assert [y.stage for y in r.stage.history] == [
        "not_identified",
        "not_identified",
        "steep",
        "steep",
    ]
    assert r.stage.stage == "steep" and "growth falling" in r.stage.why
    assert r.share == pytest.approx(0.897, abs=1e-3)
    assert r.type_text == "unassigned" and "not confirmed" in r.type_why


def test_intel_foundry_break_external_revenue_and_captive_flag(dbs):
    engine, _ = dbs
    load_case(engine, "intc_foundry_synthetic_20261025.json")
    r = result(engine, entry("INTC", "IntelFoundry", "intel_foundry"))
    s = r.series
    assert [p.label for p in s.points] == ["FY2022", "FY2023", "FY2024", "FY2025"]  # restart
    assert "IntelFoundryServices" in s.restart and not s.new_segment
    assert r.basis == "external revenue"
    assert [p.value / M for p in r.staged] == [474, 953, 1100, 1500]
    assert r.staged[1].value / s.points[1].value == pytest.approx(0.0504, abs=1e-3)
    assert r.captive.startswith("captive 92%")
    assert r.stage.history[1].growth == pytest.approx(953 / 474 - 1)  # +101%
    o = r.row("curve_stage")
    assert "basis external revenue" in o.method and "captive 92%" in o.method
    ccg = result(engine, entry("INTC", "ClientComputingGroup", "intel_ccg"))
    assert ccg.basis == "total revenue" and "external unknown" in " ".join(ccg.notes)


def test_mu_segment_set_break_is_never_merged_and_reads_new_segment(dbs):
    engine, _ = dbs
    load_case(engine, "mu_segment_break_synthetic_20261025.json")
    [t] = curves.axis_tables(engine, MU)
    assert any(n.startswith("Break") and "ComputeAndNetworkingBusinessUnit" in n
               and "CloudMemoryBusinessUnit" in n for n in t.notes)  # fmt: skip
    assert {s.name for s in t.series} == {"CloudMemoryBusinessUnit", "CoreDataCenterBusinessUnit",
                                          "MobileAndClientBusinessUnit",
                                          "AutomotiveAndEmbeddedBusinessUnit"}  # fmt: skip
    r = result(engine, entry("MU", "CloudMemoryBusinessUnit", "mu_cmbu"))
    assert [p.label for p in r.series.points] == ["FY2023", "FY2024", "FY2025"]
    assert r.series.new_segment and r.stage.stage == "not_identified"
    assert "new segment" in r.stage.why
    old = result(engine, entry("MU", "ComputeAndNetworkingBusinessUnit", "mu_cnbu"))
    assert old.series is None and "not in the newest annual filing's set" in old.found.missing


def test_ba_renamed_member_continues_the_series(dbs):
    engine, _ = dbs
    load_case(engine, "ba_rename_synthetic_20261025.json")
    [t] = curves.axis_tables(engine, BA)
    assert any(n.startswith("Renamed member: BoeingDefenseSpaceSecuritySegment → "
                            "DefenseSpaceAndSecuritySegment") for n in t.notes)  # fmt: skip
    r = result(engine, entry("BA", "DefenseSpaceAndSecurity", "ba_bds"))
    assert [p.label for p in r.series.points] == ["FY2021", "FY2022", "FY2023", "FY2024"]
    assert r.series.renamed_from == ["BoeingDefenseSpaceSecuritySegment"]
    assert r.series.points[0].value == 26540 * M  # from the older filing, under the old name
    assert r.stage.stage == "declining"  # below the 2021 peak three years (D32: lumpy defense)


def test_infq_shell_periods_left_out(dbs):
    engine, _ = dbs
    load_case(engine, "infq_boundary_synthetic_20261025.json")
    r = result(engine, entry("INFQ", "company", "infq"))
    assert r.series is None and "no company revenue" in r.found.missing
    assert "shell" in r.found.missing
    t, s = r.rows
    assert t.missing and s.missing and r.type_text == "missing"


# --- D32 non-tech cases and rule edges ------------------------------------------------------------


def test_d32_flat_consumer_segment_reads_flat_never_accelerating(dbs, monkeypatch):
    engine, _ = dbs
    load_case(engine, "consumer_flat_synthetic_20261025.json")
    r = result(engine, entry("SYNC", "HouseholdCare", "household"))
    assert [y.stage for y in r.stage.history] == ["not_identified"] * 5
    assert r.stage.why.startswith("flat: growth +1.0%")
    vals = [(p.label, p.value) for p in r.staged]
    monkeypatch.setattr(stage, "FLAT_BAND", 0.0)  # without the band: noise reads accelerating
    assert stage.stage_series(vals).history[3].stage == "accelerating"


def test_d32_pharma_product_past_its_patent_cliff(dbs):
    engine, _ = dbs
    load_case(engine, "pharma_cliff_synthetic_20261025.json")
    r = result(engine, entry("SYNP", "BrandX", "brand_x"))
    h = {y.label: y.stage for y in r.stage.history}
    assert h["FY2022"] == "not_identified" and h["FY2023"] == "past_inflection"
    assert h["FY2024"] == "declining" and r.stage.first_reading
    assert r.row("curve_stage").value == pytest.approx(8993 / 14404 - 1, abs=1e-6)


def test_cyclical_trough_holds_a_declining_reading():
    mu_rev = [("FY2021", 27705), ("FY2022", 30758), ("FY2023", 15540), ("FY2024", 25111)]
    assert stage.stage_series(mu_rev).stage == "declining"
    held = stage.stage_series(mu_rev, cvd_state="CYCLICAL_TROUGH")
    assert held.stage == "not_identified" and held.why.startswith("held: cycle")


def test_emerging_from_share_or_launch_and_acquisition_years():
    small = [("FY2022", 100), ("FY2023", 160), ("FY2024", 230)]
    assert stage.stage_series(small, shares={"FY2024": 0.02}).stage == "emerging"
    assert stage.stage_series(small, shares={"FY2024": 0.30}).stage == "steep"
    launch = [("FY2021", 0), ("FY2022", 50), ("FY2023", 120), ("FY2024", 300)]
    r = stage.stage_series(launch, shares={"FY2024": 0.5})
    assert r.stage == "emerging" and "launched FY2022" in r.why
    acq = stage.stage_series(small, acquisition={"FY2024"})
    assert acq.missing.startswith("acquisition year FY2024")
    # an acquisition year's increment does not set the peak that past_inflection reads
    jump = [("FY2020", 100), ("FY2021", 110), ("FY2022", 300), ("FY2023", 320), ("FY2024", 330)]
    assert stage.stage_series(jump).stage == "past_inflection"
    assert stage.stage_series(jump, acquisition={"FY2022"}).stage != "past_inflection"
    assert stage.stage_series([("FY2024", 1), ("FY2025", 2)]).why.startswith("fewer than 3")


def test_curve_type_rules():
    t = stage.curve_type
    assert t(0.9, "growth", None, None)[0] == "A"
    assert t(0.18, "mature", None, None)[0] == "B"
    assert t(0.18, "growth", None, None)[0] == "unassigned"  # young company, small curve
    assert t(0.9, None, None, None)[0] == "unassigned"
    assert t(None, "mature", None, None)[0] == "unassigned"
    assert t(0.5, "mature", "fund", None)[0] == "n_a"
    assert t(0.9, None, "spac_shell", "B") == ("B", "owner type B (curve file)")


# --- missing readings, grades, model tags ---------------------------------------------------------


def test_missing_member_tracked_name_owner_type_and_fund_tag(dbs):
    engine, _ = dbs
    load_case(engine, "amzn_aws_synthetic_20261025.json")
    r = result(engine, entry("AMZN", "Advertising", "amzn_ads"))
    assert "member Advertising not among the stored members" in r.row("curve_stage").missing
    assert "AmazonWebServicesSegment" in r.row("curve_stage").missing
    engine.execute("INSERT INTO tier_member (cik, ticker, tier, status, added_at, added_by, "
                   "changed_at, changed_by, last_evidence_at) VALUES (?, 'AMZN', 'tracked', "
                   "'active', 'n', 'o', 'n', 'o', 'n')", (AMZN,))  # fmt: skip
    tr = result(engine, entry("AMZN", "AmazonWebServices", "aws"))
    assert "tracked names enter as whole-company curves only" in tr.row("curve_stage").missing
    own = result(engine, entry("AMZN", "Advertising", "amzn_ads", type="B"))
    o = own.row("curve_type")
    assert o.text == "B" and o.grade_b and o.sources[0].grade == "B"
    nocik = result(engine, entry("ZZZZ", "company", "zz"))
    assert nocik.cik is None and "no CIK resolved" in nocik.error and nocik.rows == []
    mf = models_mod.ModelFile("t", (models_mod.ModelTag("fund", "AMZN", None, "r", "s"),))
    fund = result(engine, entry("AMZN", "company", "amzn_co"), mf=mf)
    assert fund.type_text == "n_a" and fund.row("curve_stage").missing == "not applicable (fund)"


def test_pass_writes_d13_rows_and_a_rerun_updates_them(dbs):
    engine, _ = dbs
    load_case(engine, "amzn_aws_synthetic_20261025.json")
    load_case(engine, "infq_boundary_synthetic_20261025.json")
    cf = cfile(entry("AMZN", "AmazonWebServices", "aws"), entry("INFQ", "company", "infq"),
               entry("ZZZZ", "company", "zz"))  # fmt: skip
    comps = {"AMZN": AMZN, "INFQ": INFQ}
    lp = step.leaders_pass(engine, comps, NOW, cf=cf, mf=NO_MODELS)
    assert lp.written == 12 and not lp.errors  # 2 curves × 2 signals × 3 timeframes
    [my] = signal_rows(engine, AMZN, "curve_stage.aws")
    assert my["value_text"] == "accelerating" and my["value"] == pytest.approx(0.196818, abs=1e-6)
    assert (
        my["evidence_grade"] == "A" and my["source_ref"] == "0001018724-26-000004"
    )  # FY2023–25 all from the newest 10-K
    assert my["as_of"] == "2026-02-06" and "info (weight 0)" not in my["method"]
    assert "MY: medium until calibrated (D-M01-8)" in my["method"]
    [pt] = signal_rows(engine, AMZN, "curve_stage.aws", "PT")
    assert pt["method"].endswith("info (weight 0)")
    [ty] = signal_rows(engine, AMZN, "curve_type.aws")
    assert ty["value_text"] == "unassigned" and ty["method"].endswith("info (weight 0)")
    [inf] = signal_rows(engine, INFQ, "curve_stage.infq")
    assert inf["value"] is None and inf["value_text"] is None
    assert inf["method"].startswith("missing: no company revenue")
    step.leaders_pass(engine, comps, NOW, cf=cf, mf=NO_MODELS)
    n = engine.execute("SELECT count(*) FROM signal WHERE module_id = 'M03'").fetchone()[0]
    assert n == 12  # same as_of: rows updated, not added
    lines = step.summary_lines(lp)
    assert "2 mapped curve(s)" not in lines[0] and "3 mapped curve(s)" in lines[0]
    assert "ZZZZ zz: ZZZZ: no CIK resolved" in " ".join(step.open_items(lp.results))


def test_local_part_never_fails_and_reports(dbs):
    engine, _ = dbs
    out = step.run_local_part(engine, {}, NOW, clock=iter([0.0, 0.5]).__next__)
    assert out[0].startswith("M03 curves — local pass (Part 1, 0 requests) (0.5 s)")


def test_refresh_runs_m03_after_m05_and_before_m07():
    src = (ROOT / "scripts" / "run_refresh.py").read_text(encoding="utf-8")
    i = src.index("prices += leaders_local_step(engine, report)")
    assert src.index("prices += future_spend_commitments_local_step(engine, corpus, report)") < i
    assert i < src.index("prices += ownership_local_step(engine, report)")


# --- owner script -----------------------------------------------------------------------------


def test_script_list(capsys):
    rl = load_script("run_leaders")
    assert rl._main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "curves" in out and "leaders  Part 2" in out and "(not built)" in out
    assert rl._main(["leaders"]) == 2  # unbuilt: never runs


def test_script_curves_on_an_injected_db(dbs, tmp_path, capsys):
    engine, _ = dbs
    load_case(engine, "amzn_aws_synthetic_20261025.json")
    load_case(engine, "mu_segment_break_synthetic_20261025.json")
    rl = load_script("run_leaders")
    log = rl.Log(tmp_path / "logs" / "l.txt")
    args = argparse.Namespace(no_sec=True, tickers=None, companies={"AMZN": AMZN, "MU": MU},
                              curve_file=cfile(entry("AMZN", "AmazonWebServices", "aws")))  # fmt: skip
    assert rl.run_curves(args, log, tmp_path, engine=engine, now=NOW) == 0
    log.close()
    text = (tmp_path / "logs" / "l.txt").read_text(encoding="utf-8")
    assert (
        "AMZN aws [cat]: curve_type unassigned 18.0% · curve_stage accelerating growth +19.7%"
        in text
    )
    assert "FY2023: $90,757M, growth +13.3%, increment $10,661M → not_identified (held)" in text
    assert "MU segments (0000723125-25-000028): AutomotiveAndEmbeddedBusinessUnit" in text
    assert "; CloudMemoryBusinessUnit FY2025 $13,500M 36% +145.5% (3 FY);" in text
    assert "Break: the set of segments changed" in text
    assert (
        "=== Summary" in text and "SEC requests: 0" in text and "M03 signal rows added: +6" in text
    )
    out = capsys.readouterr().out
    assert "=== Summary" in out and "Per curve" not in out


# --- the Leaders & curve tab (D-UI-41) -----------------------------------------------------------


def test_view_lists_every_segment_mapped_or_not_with_candidates(dbs):
    engine, _ = dbs
    load_case(engine, "amzn_aws_synthetic_20261025.json")
    v = views.company_view(engine, AMZN, "AMZN", TODAY,
                           cf=cfile(entry("AMZN", "AmazonWebServices", "aws")), mf=NO_MODELS)  # fmt: skip
    [t] = v.tables
    names = {r.name: r for r in t.rows}
    assert set(names) == {"AmazonWebServicesSegment", "InternationalSegment", "NorthAmericaSegment"}
    assert names["AmazonWebServicesSegment"].mapped == "aws"
    assert (
        names["NorthAmericaSegment"].share == "59.5%" and names["NorthAmericaSegment"].mapped == ""
    )
    assert [c.name for c in v.candidates] == ["NorthAmericaSegment", "InternationalSegment"]
    assert 'member = "NorthAmericaSegment"' in v.candidates[0].snippet
    assert curves.parse(__import__("tomllib").loads(v.candidates[0].snippet)).entries
    assert v.company.growth == "+12.4%" and v.curves[0].stage == "accelerating"


def test_tab_renders_curves_segments_open_list_and_r14(tmp_path, monkeypatch):
    from tests.test_financials_7a import nvda_stored
    from tests.test_technicals_tab import _app

    def fill(engine, corpus):
        load_case(engine, "amzn_aws_synthetic_20261025.json")
        nvda_stored(engine)  # real trimmed instances: Compute & Networking FY2025 recast

    cf = cfile(entry("AMZN", "AmazonWebServices", "aws"), entry("NVDA", "DataCenter", "nvda_dc"))
    monkeypatch.setattr(curves, "load_safe", lambda *a: cf)
    client = _app(tmp_path, monkeypatch, fill, {"AMZN": AMZN})  # NVDA: ticker from nvda_stored
    html = client.get("/c/AMZN?tab=m03").text
    for text in ("Leaders &amp; curve (M03) — AMZN", "accelerating", "All disclosed segments (D32)",
                 "NorthAmericaSegment", "Unmapped candidates", "Base rate (R14)", "Bessembinder",
                 "Open for the owner", "new curve or cycle?", "128,725", "Stage that year"):  # fmt: skip
        assert text in html, text
    html = client.get("/c/NVDA?tab=m03").text
    assert "115,186 recast" in html and "ComputeAndNetworking" in html and "Graphics" in html
    assert "member DataCenter not among the stored members" in html
    for h in (html, client.get("/c/AMZN?tab=m03").text):
        assert "object at 0x" not in h and "<built-in method" not in h
    assert "Leaders &amp; curve" in client.get("/c/AMZN").text  # the tab is listed

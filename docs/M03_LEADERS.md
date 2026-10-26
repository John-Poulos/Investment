# M03 — Leaders & S-curve

Status: MVP design decided 2026-10-21 (sitting 3, D-M03-1…8, every recommended option; M01 weights amendment D-M01-8); Part 1 built 2026-10-25 (branch `m03-part1`, D-M03-9…12, D-UI-41, DS22; live check pending); Part 2 next (wave W7) · Updated: 2026-10-25 · Outline headings: Catch the S-curve early (items 1, 3); Identify the leaders (items 1, 3) · Depends on: M00 (`fact`, `fact_dim`, `frame_value`, signals), M02 (themes), M04 (stage, peers, 7a instances, 8a `cvd_state` and `market_share`) · Sources: S01, S93, S-new-M03-n (pack; numbered into SOURCES.md at Part 1)

Research: `docs/M03_DESIGN_PACK.md`; MVP cut and sitting record: `docs/mvp/M03_MVP_BRIEF.md`; cross-module plan: `docs/mvp/MVP_PLAN.md`. Thresholds marked † are starting values, never tuned on the watchlist alone (D32). Missing data stays missing (`method` = "missing: <reason>"), never zero (D-M04-9). Research signals, not financial advice.

## Purpose
Where each revenue curve sits on its S-curve, and which curve leads its category. Binding: R6 (type A, a young company on its first curve; type B, a new curve inside an established company, from segment data), R14 (Bessembinder stated as dollar wealth, not returns), D8, D9, D10, D13/D14, D16, D-M02-3 (no blended score). Owned elsewhere: latency before appreciation → M11 (R4 milestones); positioning before the crowd → M02 crowding flag (D-M02-10) and M08; product competitiveness, roadmaps, switching costs → M06. No TAM (no free source, S93; DS22).

## Inputs
| Data | Source (stored in; code) | Grade | Refresh |
|---|---|---|---|
| Segment / product revenue and operating income, 3 years of 10-K/10-Q instances (core + promoted) | `fact_dim` (0035); `sec/instance_dim.py`, `financials/units_view.py` `segment_table()`, `renames()` | A | Per new filing |
| Company revenue (from 2009) | `fact`, `financials/capex.py` `fy_points` | A | Same |
| Confirmed firm stage | `company_stage` (0032) | Owner / A | On confirmation |
| Model tags, shell boundary | `config/company_models.toml`, `entity_link` | Owner | On edit |
| Themes, peers | `theme`, `theme_company`, `tier_member`; `peer_member`, `financials/peer_facts.py` | A / owner | Per M02 / M04 run |
| CvD state, market share | `signal` (`cvd_state`, M04 8a); `market_share` (0039, owner entries, DS16) | per M04 | Per M04 run |
| All-filer CY revenue (median growth) | `frame_value`, `sec/frames.py` (CY2024–25 stored; CY2019–23 fetched once in Part 2, D-SEC-32) | A | 30 days |
| Curve map | `config/m03_curves.toml` (owner-edited, D-M03-2, D-M03-9) | Owner | On edit |
| Market size (K, TAM) | none (no free source, S93) | — | DS22 gap |

## Signals out
Every row: `cik` key (ticker for display), `module_id = "M03"`, one row per timeframe, number in `value`, state in `value_text`, `as_of` = filing date of the newest deciding annual report, `source_ref` = newest accession "+N", inputs in `method`, grade = weakest deciding input (D-M04-9). The curve label is part of the signal name (D-M03-8).

| Signal | value / value_text | Meaning | MY | PT | ST | Grade |
|---|---|---|---|---|---|---|
| `curve_type.<label>` | % of company revenue; A / B / n_a / unassigned | R6 type (D-M03-5) | info | info | info | A; B when the owner sets a type with no filing input |
| `curve_stage.<label>` | latest FY growth %; emerging / accelerating / steep / past_inflection / declining / not_identified | Position on the curve (D-M03-4) | ✓ medium until calibrated (D-M01-8) | info | info | A |
| `leader_rank.<label>` | rank; "k of n with data" | Dollar rank in the owner's category; growth gap to the category median in `method`; M04 `market_share_chg_pp` beside it (D-M03-3) | ✓ (same) | info | info | A; "among SEC filers" when a peer does not file |
| `growth_runs.<label>` | years; `at_least` when the run reaches the start of history | Consecutive years above the all-filer median growth; CKL baselines in `method` (D-M03-6) | ✓ (same) | info | info | A |

Shown with the signals (no D13 rows): every disclosed segment of every covered company with revenue, growth, increment and share of company revenue (D32, D-M03-2); unmapped segments; the "Open for the owner" list; the R14 base-rate card (D-M03-7).

## Timeframe parameters
| Parameter | MY | PT | ST |
|---|---|---|---|
| Role | stage, rank and runs weigh "medium until calibrated" | info until M01 builds PT profiles | info |
| Period | fiscal years (no quarterly TTM in the MVP) | — | — |

## Rules
1. **Curve source** (D-M03-1): a mapped segment or product member from `fact_dim`, or "company" (whole-company revenue from `fact`), axis labelled. Tracked names and peers only as whole-company curves.
2. **Series** (D-M03-4): fiscal-year revenue and dollar increment; a changed segment set is a break and the series restarts (never merged, D-M04-42); a renamed member with agreeing values continues (`renames()`); the latest filing wins within its 3 years, first-filed value on hover; shell periods (`entity_link`) left out.
3. **External revenue** (default kept at sitting 3): where intersegment revenue is disclosed, stage on external revenue and flag "captive" below 50%† external; else total, "external unknown".
4. **Stage** (D-M03-4), cases in order of precedence declining > past_inflection > emerging > accelerating > steep:
   - fewer than 3 fiscal years or a new segment → `not_identified`;
   - `emerging`: curve < 10%† of company revenue or first disclosed < 3 years ago, and growth > 40%†;
   - `steep`: increment rising, growth falling;
   - `accelerating`: increment and growth rising, noted "new curve or cycle?" with the stored `cvd_state`;
   - one year below the increment peak → no change (prior stage holds; none → `not_identified`);
   - `past_inflection`: ≥ 2 years below the increment peak **and** the latest increment not rising (default kept at sitting 3; AWS 2024–25 read `accelerating`);
   - `declining`: revenue below its prior peak ≥ 2 fiscal years; under CYCLICAL_TROUGH it reads "held: cycle";
   - a changed stage is labelled "first reading" until the next year agrees; an acquisition year is marked, not staged.
5. **Type** (D-M03-5): A = curve ≥ 50% of revenue and confirmed M04 stage introduction or growth; B = curve < 50% and confirmed stage mature, shake_out or decline; n_a = fund, treasury-asset or shell periods; else unassigned; owner override in the curve file.
6. **Rank** (D-M03-3): dollar rank of the latest fiscal-year curve revenue among the curves in the owner's category with data; needs ≥ 2 curves with data, else "missing: k of n with data"; non-SEC peers → "among SEC filers".
7. **Runs** (D-M03-6): consecutive fiscal years with curve growth above the all-filer median (revenue > 0 in both years, robust to scaling errors); segment runs labelled indicative.

## Failure modes
| Input or indicator | How it can mislead | Guard |
|---|---|---|
| Deceleration | read as maturity | stage needs an increment peak |
| One-year pause | read as the inflection | the not-rising clause |
| Captive revenue | read as a market curve | external revenue and the captive flag |
| Recast segment set | read as growth | breaks; never merged |
| Watchlist of winners | survivorship | the R14 card |
| CKL baselines | US 1951–1998 | labelled "indicative" |
| HBM inside CMBU | invisible in facts | owner shares (DS16) or text at tuning; "missing: not disclosed as a fact" |
| **D32: stage rules derived from tech curves only** (AWS, NVDA, Intel) | price-driven cycles (memory, autos, commodities) can fire `past_inflection` / `declining` | `cvd_state` note; non-tech synthetic fixtures at build (a flat mature consumer segment, a pharma patent cliff); checked on non-tech names at tuning |
| **D32: `emerging` cut-offs** (10%, 40%) | starting values from tech examples | †, calibrated at tuning |
| **D32: captive 50%** | from one company (Intel Foundry) | †, shown with the external share |
| **D32: flat curves** (mature consumer, utilities) | ±1% increments alternate, so "increment and growth rising" fires on noise (`accelerating`, a +1 vote) | flat band ±3%† reads `not_identified` "flat" (D-M03-11); synthetic consumer fixture |
| **D32: lumpy non-tech segments** (defense, Boeing BDS 2021–24) | three years below a 2021 peak read `declining` | checked on non-tech names at tuning; `cvd_state` beside |
| Intersegment tagging | external revenue read only from `ConsolidationItemsAxis` intersegment members; another tagging reads "external unknown" | the label; Intel's real tagging checked at the live check |
| Member names in the curve file | a name that does not match reads missing | forgiving match (prefix, case, "Member"/"Segment" ignored); the tab and the log list every stored member |
| All-filer median | includes micro-caps and SPACs, may sit low | labelled; calibrated later |
| Short history | 3-year filing window ≈ 5 fiscal years, 3 after a break | `at_least`, `not_identified` |
| Unassigned types | 8 names until their M04 stage is confirmed | listed on the tab |

## Decisions
- D-M03-1 (2026-10-21, sitting 3, Q03.1a): curves come from `fact_dim` as stored (core and promoted, about 5 fiscal years); tracked names and peers enter as whole-company curves only; no new requests. The owner may promote AMD or ALAB in the UI as RIVN was (D-M02-11, D-M04-81; about 25 requests plus about 12 instance reads each, once). Why: the stored years already cover AWS, NVDA, INTC and MU (D-M04-42, -80).
- D-M03-2 (2026-10-21, Q03.2a + the D32 default): an owner-edited `config/m03_curves.toml` (ticker, member or "company", label, category, optional type) maps curves; the app never writes it. No review items: ambiguous readings (unassigned types, "new curve or cycle?") go to an "Open for the owner" list on the tab, answered in the file (D8's queue in MVP form). Every disclosed segment of every covered company is shown with revenue, growth, increment and share, mapped or not; mapping only chooses curves (D10, D32). Why: the `company_models.toml` pattern (D-M04-8) with no queue load.
- D-M03-3 (2026-10-21, Q03.3a): a category is owner-named per curve inside an M02 theme (default: the theme); a segment in two categories is two entries, overlap shown. Why: AI infrastructure mixes chips and cloud, so a rank there would compare different layers.
- D-M03-4 (2026-10-21, Q03.4a + the two defaults): stage by rules on fiscal-year increment and growth (rule 4), no K fit; a change is labelled "first reading" until the next year agrees; `maturing` deferred. Kept defaults: the not-rising clause for `past_inflection` and external-revenue staging with the 50%† captive flag. Why: K is biased before the inflection (S-new-M03-11, -12) and fiscal years avoid lumpy quarters.
- D-M03-5 (2026-10-21, Q03.5a): type per rule 5, owner override in the curve file. Why: listing age misleads (SPCX, SPAC CIKs); R6's "established company" needs the confirmed stage (AMZN mature → AWS B).
- D-M03-6 (2026-10-21, Q03.6a): `growth_runs` against the all-filer median from the CY frames (about 10–15 requests once in Part 2, re-used 30 days, D-SEC-32), CKL baselines shown (S-new-M03-4). Why: CKL's baselines are all-firm medians; a segment is not a firm, so segment runs are labelled indicative.
- D-M03-7 (2026-10-21, Q03.7a): an R14 base-rate card on the tab, a paraphrase of S01 (dollar wealth above T-bills, not a return forecast); `wealth_created` deferred. Why: states R14 exactly with no new source.
- D-M03-8 (2026-10-21, Q03.8a; **D-M01-8**): the curve label goes in the signal name (`curve_stage.aws`), no schema change; MY ✓ at "medium until calibrated" in M01's weights row, PT and ST info. M01 and the confluence readers read the prefix before the dot as the signal family. Why: fits D13 as built; thresholds uncalibrated.
- D-M03-9 (2026-10-25, Part 1 build; open for owner): **curve file** `config/m03_curves.toml`, `[[curve]]` with `ticker` / `cik` (wins), `member` (or "company"), `label` (`^[a-z][a-z0-9_]{0,39}$`, unique), optional `category` (default: `theme`, else "uncategorised"), `theme`, `type` (A / B / n_a), `axis` (segment / product), `acquisition_years` (["FY2024"]), `note`. A member matches by its local name, case and prefix ignored, without a trailing "Member" / "Segment"; segment axis first. Any broken entry rejects the file (the tab and the log show the error; no curve mapped), as `company_models.toml` and `m05_channels.toml`. Starter entries = the brief's worked examples (AWS, Google Cloud, NVDA Data Center, Intel Foundry, INFQ company), member names **not yet checked** against stored instances. A segment member of a tracked name reads "missing: … tracked names enter as whole-company curves only"; an unresolvable ticker writes no row (no CIK) and is listed. Why: the D-M04-8 pattern; names are checked from the live log's member list.
- D-M03-10 (2026-10-25, Part 1 build): **series construction** (rule 2). Annual 10-K-type `fact_dim` rows on revenue tags (priority `Revenues` > `RevenueFromContractWithCustomerExcludingAssessedTax` > `SalesRevenueNet`), the member alone on its axis (`OperatingSegments` consolidation member allowed), keyed by fiscal label. Walking annual filings newest first, a changed member set is a break unless `renames()` pairs every changed member; the series restarts at the newer filing and older values are never merged (they stay listed under the break note). Latest filing wins per year, first-filed value kept (recast on hover, > 0.5% apart). Only the newest run of consecutive fiscal years. Shell rows left out on the document's period end (filing `report_date`, else its newest period), as `facts_as_of`. External revenue = total − |intersegment| where an intersegment member on `ConsolidationItemsAxis` is tagged for that member and year; otherwise "external unknown" (never assumed external). Company curves use `fy_points(revenue)`. Segment and product axes are both shown on the tab (D32). Why: reuses M04's break/rename rule (D-M04-42) on the same rows `segment_table()` reads, without its 3-year display window.
- D-M03-11 (2026-10-25, Part 1 build; open for owner): **stage reading details** (rule 4). (a) Each fiscal year is read in turn, so "no change" holds the prior year's stage and "first reading" = the latest stage differs from the year before. (b) **Flat band ±3%†**: with |growth| < 3% (after the declining and past_inflection tests) the year reads `not_identified` "flat" — a new starting value: the D32 consumer fixture otherwise reads `accelerating` on alternating 150 / 100 increments. (c) "Launched < 3 years ago" counts only a launch visible in the curve's own series (a year at zero before the first positive year), never listing age or a segment-set restart, so a recast segment is not "young". (d) A new segment = a member whose series restarted at a break in the newest annual filing, read `not_identified` until the next annual report. (e) `declining` under CYCLICAL_TROUGH reads `not_identified` with "held: cycle — … would read declining" (no −1 vote on a cycle, no stale +1 either). (f) Growth from a year at or below zero is n/m: the row's value stays empty. (g) The emerging share uses the staged basis (external revenue when known). (h) Acquisition years are owner-marked in the file: left out of the increment peak, the prior stage holds through them, and a latest-year acquisition writes `curve_stage` missing; a year whose business-acquisition payments are ≥ 10%† of company revenue is listed as a question, never applied. Why: conservative readings for the cases the brief left open.
- D-M03-12 (2026-10-25, Part 1 build): **rows**. `curve_type.<label>`: value = latest-year curve revenue ÷ company revenue (fraction, total basis), text A / B / n_a / unassigned, info everywhere. `curve_stage.<label>`: value = latest growth on the staged basis (fraction), text = stage, MY ✓ (method "MY: medium until calibrated (D-M01-8)"), PT and ST info. `as_of` = filing date of the newest deciding annual report; sources = the last three staged years' accessions and the company-revenue fact; grade A; an owner type with no filing input is B with `config/m03_curves.toml` as its source. Model tags `fund` / `asset_treasury` → type n_a and stage "missing: not applicable (<tag>)". No fiscal year after a shell boundary (INFQ) → both rows "missing: no company revenue after the shell boundary …" (the brief wrote not_identified / unassigned; missing stays missing). Unmapped companies get no rows (their segments are on the tab). Rows of a curve later removed from the file stay, dated. Why: D13 / D-M04-9 as M05 applies them.

## Deferred to tuning
Curve proposals (S1.2), FSN and older instances (S1.5), basis detector (S1.4), components c/d and S2.4 (M04 `gm_trend_pp`, DS16), pioneer tags (S2.3), `maturing` and quarterly TTM (S3.1), K interval (S3.3), unit curves and adoption (S3.5), calibration including failed curves (S3.6, S3.3, S4.3), `wealth_created` (S4.1), tenure (S4.3, S4.4), tier caps and PT alerts (M11 sitting), SOURCES fixes (S4.5).

## Build parts
**Part 1 — Curves** (wave W6; branch `m03-part1`; no migration expected; D-UI-41; DS22 market-size gap row; decisions from D-M03-9). Code: `src/engine/leaders/` `curves.py` (map loader; series with breaks, recasts, captive flag, shell boundary), `stage.py`, `views.py`, `step.py` (local refresh pass, 0 requests, after M05 and M06 in the MVP_PLAN order); company curves reuse `fy_points`, `entity_link` / tags and `segment_table()`'s break and rename logic. UI: "Leaders & curve" tab (`tabs/m03.html`): all segments (D32), the curve table, unmapped candidates, the open list, the R14 card. Live check: `uv run python scripts/run_leaders.py curves --no-sec` (0 requests, under a minute). Fixtures: AWS 2021–25, NVDA Data Center FY2024–26, Intel Foundry (total and external), the MU segment-set break, the BA rename, the INFQ boundary, and D32 non-tech synthetic cases (a flat mature consumer segment; a pharma product past its patent cliff) — real instances need an owner probe, else labelled synthetic `fact_dim` rows on published figures.

*Built 2026-10-25* (D-M03-9…12; no migration, no review kinds). Code: `src/engine/leaders/curves.py` (file loader, `member_key`, `axis_tables()` / `company_series()`, `find()`), `stage.py` (`stage_series`, `curve_type`, † constants), `step.py` (`curve_result`, `leaders_pass`, `open_items`, `run_local_part`), `views.py` (tab). Refresh: `leaders_local_step` after M05 Part 2's pass and before M07 (`scripts/run_refresh.py`; M06 Part 1's pass sits before it once merged). Script: `scripts/run_leaders.py curves`. UI: tab "Leaders & curve" (`?tab=m03`, D-UI-41). Fixtures: `tests/fixtures/m03/` (labelled synthetic, README) and M04 7a's real NVIDIA instances; tests `tests/test_leaders.py` (22).

**Part 2 — Leaders and persistence** (wave W7; branch `m03-part2`; D-SEC-32 CY frames 2019–23; D-UI-43 theme leader table). Code: `leaders/rank.py`, `leaders/runs.py`. UI: leader table per category on the theme page, rows on the M03 tab, M04's `market_share_chg_pp` beside the rank (else "missing: no share data"). Live check: `uv run python scripts/run_leaders.py leaders` (about 10–15 frame requests the first time), then `--no-sec`.

## Live checks (owner runs, sends the log)
- Part 1: `uv run python scripts/run_leaders.py curves --no-sec` (0 requests; writes `logs\m03_curves_<date>.txt`). What to look at: (1) per curve, the year-by-year readings against the brief's checkpoints printed at the end (AWS FY2024–25 accelerating, type B; NVDA Data Center steep, unassigned; Intel Foundry external and captive; INFQ missing after the shell boundary); (2) "Stored segment and product members per covered company": whether the starter names match (AWS, Google Cloud, Data Center, Intel Foundry), whether NVDA's Data Center is on the product axis, whether Intel's intersegment revenue is tagged; (3) the "Open for the owner" list. Then the tab `/c/AMZN?tab=m03` (and NVDA, INTC, MU, BA).
- Part 2: `uv run python scripts/run_leaders.py leaders`.

## Open for the owner (Part 1)
1. Starter member names are unchecked: fix `config/m03_curves.toml` from the live log's member list (NVDA: map ComputeAndNetworking, labelled, if Data Center is not stored).
2. Flat band ±3%† (D-M03-11 b) is a new starting value: keep, change, or strike.
3. "held: cycle" reads `not_identified`, not the prior stage (D-M03-11 e).
4. INFQ writes missing rows, not "not_identified / unassigned" (D-M03-12).
5. A young company's whole-company curve cannot read `emerging` (share 100%, launch not visible in stored facts): add a `young = true` override, or leave it to `accelerating` / `steep`?
6. Real instance fixtures for AMZN, INTC, MU, BA would replace the synthetic ones (an export subcommand like `run_m05.py export`, 0 requests, if wanted).

## Open for the coordinator
- `S-new-M03-n` sources are not yet numbered into SOURCES.md (M06 Part 1 numbers its pack in the same wave): number them at the rebase, after M06's.

## Open questions
- Google Cloud and Azure dollar figures and NVDA's Data Center axis: checked at Part 1 (leader rows may read "missing" more often than expected).
- INFQ: the shell boundary excludes the operating company's own prior-year comparatives, so its stage waits about 2 years unless the owner sets a series start.

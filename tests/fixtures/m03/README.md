# M03 fixtures (Part 1)

Hand-built, not recorded: Claude may not call SEC or read `data\` (CLAUDE.md), and no owner probe saved trimmed instances for these companies, so every file is **labelled synthetic** `fact_dim` / `fact` rows on published figures where known (D-M03-1 build note). Byte-exact once written (D24). Real XBRL instances replace them when the owner exports them (open item in `docs/M03_LEADERS.md`).

Layout (one JSON per case): `note`, `cik`, `ticker`, `name`, `fiscal_year_end`, `concept` (the revenue concept of every `fact_dim` row), `filings` (`[accession, form, filed, report_date]`), `company_revenue` (`[accession, start, end, $M]` → `fact` rows, tag `us-gaap:Revenues`), `fact_dim` (`[accession, axis, member, start, end, $M]`, an optional 7th element is an extra `axis=member` pair, e.g. the intersegment member). `tests/test_leaders.py` `load_case()` loads them.

| File | Figures and their source | Synthetic / placeholder |
|---|---|---|
| amzn_aws_synthetic_20261025.json | Amazon segments 2021–24 as reported (AWS 62,202 · 80,096 · 90,757 · 107,556; company 469,822 … 637,959); AWS 2025 128,725 and company 716,924 from the sitting-3 brief (S-new-M03-19/20) → FY2023 held, FY2024–25 accelerating, 18.0% → type B | North America / International 2025 split; FY2025 10-K accession |
| nvda_data_center_synthetic_20261025.json | NVIDIA Data Center FY2023–25 15,005 · 47,525 · 115,186 as reported, FY2026 193,737 (the brief's $193.7B); company revenue as reported → steep, 89.7% → unassigned | on `srt:ProductOrServiceAxis` (the real axis is checked at the live check); FY2026 last digits; Gaming FY2026 |
| intc_foundry_synthetic_20261025.json | Intel Foundry 2022–23 total 27,491 / 18,910, external 474 / 953 (2024-04-02 8-K recast, S-new-M03-24); 2024 total 17,543 → break at the FY2024 10-K, staged on external, captive | 2024–25 external, 2025 total, other segments, 2025 company revenue, intersegment tagging, accessions, calendar period ends |
| mu_segment_break_synthetic_20261025.json | Micron company revenue FY2022–25 as reported; the Q4 FY2025 segment-set change (CNBU/MBU/EBU/SBU → CMBU/CDBU/MCBU/AEBU) → break, CMBU a new segment | every segment value, member names, accessions |
| ba_rename_synthetic_20261025.json | Boeing BCA, BDS, BGS 2021–24 (as recalled; check before relying); the BDS member rename named in M04 Part 7a (D-M04-42) → continued | which filing renamed it; accessions |
| infq_boundary_synthetic_20261025.json | Infleqtion's de-SPAC closing 2026-02-13 (entity_link from migration 0029) → the FY2025 10-K is the shell's, left out | revenue values, accession |
| consumer_flat_synthetic_20261025.json | D32 non-tech case: a flat mature consumer segment (+1–1.5% a year, increments 150 / 100 / 150 / 100) → `not_identified` "flat", never `accelerating` on noise | **all figures synthetic** (CIK 0009300001) |
| pharma_cliff_synthetic_20261025.json | D32 non-tech case: a product past its patent cliff on the shape of AbbVie's reported Humira net revenues 2019–24 (as recalled) → FY2023 `past_inflection`, FY2024 `declining` | not AbbVie's filings (CIK 0009300002), member names, accessions |

The tab test also uses M04 Part 7a's **real** trimmed NVIDIA instances (`tests/fixtures/m04/nvda_10k_fy2025_instance_trimmed.xml`, `…fy2026…`): Compute & Networking FY2025 115,186 recast (first filed 116,193).

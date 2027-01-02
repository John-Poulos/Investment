# Decisions for the owner — 2026-12-31

Items that need your input and are **not** being changed by the audit fixes now running. Nothing here is applied until you answer (D6).
How to answer: item number plus option letter, e.g. "1a, 2a, 5b". "Rec" marks the recommended option. Everything here sets how the engine reads data; none of it is investment advice.

**Updated 2027-01-01 (live checks):** items 1, 2, 4, 8, 9, 10, 16b, 16c, 16d, 16i, 16k and 16l and three points of 12 are answered (8, 9, 16d, 16l and `capex_demand` on 2027-01-02); the rest are open. New: 16k and 16l. **Item 5 (moat verdicts) is open to answer:** the moat check was re-run on 2027-01-02; INTC and ORCL changed as expected.

**Suggested order:** 1–4 first (they stop wrong or missing readings), then 5 and 6 (they unlock modules), then the rest at your pace.

| # | Item | Recommended | Your effort |
|---|---|---|---|
| 1 | Second backup location | **Answered: Koofr, encrypted, weekly** | Setup and trial |
| 2 | Slowdown test with too little data | **Answered: 2a; built (D-M04-126)** | — |
| 3 | S-curve stage rules | Fix both rules; add a captive tag | Yes / no |
| 4 | Headline when P/E is distorted | **Answered: 4a, EV/EBIT; built (D-M08-27)** | — |
| 5 | 17 moat verdicts | A few at a time, by source | Most research |
| 6 | Peer sets, including Micron's | Lists below | Medium |
| 7 | 8 company stages (NVDA, RIVN done; 6 left) | INFQ and SPCX first | Short |
| 8 | AVGO and ORCL: channel and tier | **Answered: channels set (D-M05-31); promote both in the app** | Two clicks |
| 9 | INFQ moat routing | Treat as unrated | Yes / no |
| 10 | Deepening losses | **Answered: 10a, information only; built (D-M04-127)** | — |
| 11 | Review queue overflow | Reserve a news slot, expire old items | Yes / no |
| 12 | Calibration set (six points) | See the table | Yes / no each |
| 13 | M03 leftovers | Keep the band; add a `young` override | Yes / no |
| 14 | "CEO of equity" manager | Drop until you find the name | Look up your note |
| 15 | Options data | Decide at M12 | None now |
| 16 | Questions found while fixing | See the table | Yes / no each |

---

## 1. Where the second backup copy lives (AUD-3)
The fix in progress makes a dated copy of `engine.db` after a refresh, on the same disk by default. That protects against mistakes and corruption, not against a failed or stolen disk.

- **a. External drive, copied weekly (Rec).** Pros: free, private, survives a disk failure and most malware if unplugged. Cons: you must remember it; it is in the same building.
- **b. Cloud folder, backup files only.** Pros: automatic and off-site. Cons: positions and notes leave the PC; uploads may be large. Never put the *live* database in a synced folder (D20).
- **c. Same disk only.** Pros: no work. Cons: one disk failure loses your decisions and the estimate snapshots, which cannot be downloaded again.

*Actions:* choose the place; keep 7 daily copies (default); test one restore.
*Links:* [CISA on backups and the 3-2-1 rule](https://www.cisa.gov/back-business-data) · [SQLite: how a copied database gets corrupted](https://www.sqlite.org/howtocorrupt.html)

## 2. Slowdown test with too little data (AUD-13)
**Answered 2027-01-01: a. Built (D-M04-126).** INFQ had none of its inputs, yet read NO_SLOWDOWN and was treated as qualified.

- **a. Need revenue growth plus either margin or operating income; otherwise `insufficient_data` (Rec).** Pros: missing data stays missing; M01 already blocks on this state. Cons: new listings stay blocked until they have a year of comparisons.
- **b. Need any one input.** Pros: fewer blocks. Cons: one number can still clear a company.
- **c. Leave it.** Pros: no work. Cons: the error spreads as you add young companies.

## 3. S-curve stage rules (AUD-19)
Sales of 100, 50, 95 read "declining" in a year that grew 90%. Sales of 100, 150, 225, 340, 200 still read "accelerating" in a year that fell 41%.

- **a. "Declining" needs latest growth ≤ 0, and a positive stage is never held through a falling year (Rec).** Pros: fixes both cases; simple. Cons: one weak year ends a stage; a one-year rebound no longer shows as declining, so the tab should note the earlier fall.
- **b. As a, but wait for a second falling year.** Pros: steadier. Cons: up to a year late.
- **c. Leave it.** Pros: none beyond no work. Cons: M03 votes in the wrong direction at turning points.

**Intel Foundry.** Search extracts of Intel's FY2025 10-K give external foundry revenue of $307M out of $17.8B (2024: $159M; 2023: $547M), so nearly all of it is sold to Intel itself. I did not open the filing; please check the segment note.
- **a. Tag it captive: show the stage, cast no vote until external revenue passes 50% (Rec).** Pros: internal transfers cannot look like market demand. Cons: the vote starts late if outside customers arrive.
- **b. Stage it on external revenue only.** Pros: measures what matters. Cons: small, jumpy figures; the FY2024 10-K defined them differently ($385M for 2024), so the years do not join cleanly.

*Link:* [Intel FY2025 10-K](https://www.sec.gov/Archives/edgar/data/50863/000005086326000011/intc-20251227.htm)

## 4. Headline measure when P/E is distorted (AUD-28)
**Answered 2027-01-01: a. Built (D-M08-27).** Gains on shareholdings count in net income. On 2026-10-16 AMZN read 20.1× P/E beside 28.9× EV/EBIT; GOOG read 17.0× beside 26.9×. A warning label is being added now; this is about the headline.

- **a. Use EV/EBIT as the headline when net income exceeds operating income; keep P/E visible (Rec).** Pros: compares like with like; works outside tech (D32). Cons: the headline can switch between quarters and break its own history; a smaller gain stays below the trigger.
- **b. Strip the gains out of P/E.** Pros: keeps a P/E. Cons: needs tax assumptions and tags that companies use differently.
- **c. Label only.** Pros: stable. Cons: the distorted number still drives the headline and its percentile.

*Links:* [Fortune on Google, Amazon and their Anthropic gains](https://fortune.com/2026/04/30/google-amazon-ai-profits-anthropic-stake-bubble-earnings-2026/) · [Trefis on Alphabet's P/E](https://www.trefis.com/articles/626644/why-alphabet-s-cheap-p-e-may-mislead-investors/2026-11-19)

## 5. The 17 moat verdicts
Until a name has a verdict, its first multi-year entry stays blocked. The engine measures returns on capital; only you can judge how long a rival needs to catch up. Your bands: ≤ 3 years = NONE, 3–10 = NARROW, > 10 = WIDE.

**How to work**
- **a. Three or four names at a time, starting with those you may act on (Rec).** Pros: each gets proper evidence; the rest stay safely blocked. Cons: takes several sessions.
- **b. Accept all engine proposals at once.** Pros: quick. Cons: the proposal knows past returns, not rivals; it would anchor you.
- **c. Mark all UNRATED.** Pros: honest and quick. Cons: every gate reads not met.

**For each name:** (1) name the source: intangibles, switching costs, network, cost, efficient scale or vertical integration; (2) read "Competition" and "Risk factors" in the latest 10-K; (3) name the strongest challenger and the years it needs; (4) write the fact that would change your mind; (5) paste one filing quote to lift the grade from B to A.

| Name | Engine proposal (years with ROIC above 8%) | Question to settle |
|---|---|---|
| AAPL | NARROW candidate (10 of 10) | What keeps users on the iPhone, and could regulators or AI assistants loosen it? |
| MSFT | NARROW candidate (10 of 10) | How costly is it for a business to leave Office and Azure? |
| GOOG | NARROW candidate (10 of 10) | Do AI assistants weaken search within your band? |
| META | NARROW candidate (10 of 10) | Does the network hold as users move between apps? |
| AMZN | NARROW candidate (10 of 10) | Judge AWS and retail separately: which carries the moat? |
| NVDA | NARROW candidate (10 of 10) | How fast can custom chips and rival software catch up? |
| AVGO | NARROW candidate (8 of 10) | Are its few large chip customers locked in or able to switch? |
| MU | NARROW candidate (7 of 10) | Is a three-supplier market a moat, or a cycle? CXMT's progress? |
| TSLA | NARROW candidate (5 of 10) | What do rivals lack that takes more than 3 years? |
| BA | NONE (4 of 10) | Returns are weak, but how long would a new entrant need? |
| INTC | NONE (weak: 6 of 10, none of the last 3) | Is x86 still protected, given AMD and Arm? |
| GFS | UNRATED (2 of 5) | Do specialty processes and location hold customers? |
| MRVL | UNRATED (0 of 6) | Do design wins renew, or are they re-bid each generation? |
| ORCL | NARROW candidate (7 of 7; 3 of 10 years missing) | Database switching costs against cloud competition and debt |
| RIVN | UNRATED (0 of 4) | Is there a source at all yet? |
| INFQ | UNRATED (no rated year yet; after D-M06-17) | Is there a source at all yet? |
| SPCX | No proposal: no data stored (no queue item yet) | Launch cost lead: how many years, and shown by what? |

Counts from the moat check of 2027-01-02. AUD-11 is fixed: MSFT's median ROIC now reads 73%.
*Link:* [Morningstar: five moat sources and how ratings work](https://www.morningstar.com/business/insights/blog/equity-economic-moat-ratings). Morningstar uses 10 and 20 years, stricter than your bands.

## 6. Peer sets
Peers decide whether a slowdown is the industry's or the company's own. The industry-code lists are poor for several names (Boeing's are drone and air-taxi firms).

**Micron.** In the 2023 test it read AMBIGUOUS where a cyclical trough was expected; its peers were general chip makers.
- **a. Memory set: Sandisk, SK hynix, Western Digital, with Samsung as a manual note (Rec).** Pros: same cycle. SK hynix now files with the SEC (US listing, July 2026), which the project notes do not reflect. Cons: only 3 filers, below the 5 the main test needs, so the low-confidence fallback applies; Sandisk's older history is carved out of Western Digital; SK hynix reports under IFRS and probably has few machine-readable years.
- **b. Memory set plus 2–3 broad chip names.** Pros: reaches 5. Cons: brings back the dilution that caused the miss.
- **c. Keep the present set.** Pros: no work. Cons: the known miss stays.

**NVDA.** Its present set holds 9 broad chip names.
- **a. Keep AMD, AVGO, MRVL, INTC and add ARM (Rec).** Pros: closer business; still 5. Cons: fewer names, noisier score.
- **b. Keep the present 9.** Pros: steadier median. Cons: analog and equipment makers follow other cycles.

**The seven unset names, plus two to check.** Starting lists to check; choose by "same customers, same cycle", and aim for 5 or more SEC filers.

| Name | Starting list | Pros | Cons |
|---|---|---|---|
| MSFT | Oracle, Alphabet, Amazon, Salesforce, SAP, Adobe | Cloud and business software | Amazon's margins are retail-heavy |
| GOOG | Meta, Microsoft, Amazon, Pinterest, Trade Desk | Ads plus cloud | Mixed sizes |
| META | Alphabet, Pinterest, Snap, Trade Desk, AppLovin | Pure advertising cycle | Much smaller firms |
| AMZN | Walmart, Costco, Microsoft, Alphabet, eBay | Covers both halves | No single true peer |
| BA | Airbus (does not file with the SEC, note only), Lockheed, RTX, General Dynamics, Northrop, Embraer | Aerospace and defence cycle | Few make airliners |
| INFQ | IonQ, Rigetti, D-Wave, Quantum Computing Inc. | Same field and stage | Tiny revenue, so growth rates swing; only 4 |
| MSTR | **No peers** | The bitcoin holding drives results | Peer rows stay missing, correctly |
| RIVN (unset in the October log; skip if done) | Tesla, Lucid, NIO, Li Auto, Ford, GM | Electric-vehicle demand cycle | Ford and GM are far larger and mostly not electric |
| SPCX (set, but Alphabet is its only peer) | Rocket Lab, AST SpaceMobile, Iridium, Viasat, EchoStar | Launch and satellite internet | None has the same mix |

*Links:* [SK hynix prospectus](https://www.sec.gov/Archives/edgar/data/0002120882/000119312526299963/d32785d424b4.htm) · [Sandisk FY2026 results](https://www.sandisk.com/company/newsroom/press-releases/2026/2026-08-05-sandisk-reports-fiscal-fourth-quarter-2026-financial-results) · [Quantum company results compared](https://www.datacenterdynamics.com/en/news/quantum-earnings-q2-2026-d-wave-ionq-and-rigetti-publish-financial-results-alongside-newly-ipo-ed-iqm-quantum-computers/) · [EDGAR company search](https://www.sec.gov/search-filings)

## 7. Eight company stages
**NVDA (mature) and RIVN (introduction) confirmed by the owner 2027-01-01;** six left: BA, INFQ, INTC, MU, SPCX, TSLA.

Low urgency: only **INFQ and SPCX** lack a valuation headline because of this. The other six are flagged cyclical, which overrides the stage there.

| Name | Engine reading | Suggested label | For | Against |
|---|---|---|---|---|
| INFQ | None (short history) | Introduction | Tiny revenue, operating losses | Under 3 years of data |
| SPCX | None (no annual data stored) | Wait for the first 10-K | Nothing to judge from | Headline stays empty |
| RIVN | No stored reading checked | Introduction | Four years of negative returns, cash burn | Revenue is already $5B |
| TSLA | Growth | Growth | Cash-flow pattern, 3 years in a row | Only +5% a year over 3 years |
| INTC | Growth, with falling revenue | Shake-out | Sales shrank 5.7% a year; growth pattern is only borrowing to build | The build could renew growth |
| BA | None (a different stage each year) | Shake-out | Restructuring, asset sales | Revenue +10% a year over 3 years |
| MU | Mature, sales doubling yearly | Mature | Cash pattern; the surge is the cycle | Growth is far above mature |
| NVDA | Mature, sales doubling yearly | Growth | Sales growth | Pays out cash like a mature firm |

- **a. Answer INFQ now, leave SPCX, confirm the rest from the table (Rec).** Pros: fast; reversible. Cons: judgement calls on BA and INTC.
- **b. Accept only what the cash-flow method computes.** Pros: consistent. Cons: BA and INFQ stay blank; INTC reads "growth".

*Link:* [Dickinson (2011), the method used](https://econbiz.de/Record/cash-flow-patterns-as-a-proxy-for-firm-life-cycle-dickinson-victoria/10009502151)

## 8. AVGO and ORCL (AUD-48, AUD-52)
**Answered 2027-01-02: channel a, tier a. Channels built (D-M05-31); the owner promotes both in the app.** Neither has a spend channel, so AVGO's capex casts a positive vote it should not. As "tracked" names neither gets analyst estimates or segment data.

**Channel**
- **a. AVGO `fabless`, ORCL `hyperscaler` (Rec).** Pros: AVGO is judged on purchase commitments, ORCL on data-centre spending. Cons: AVGO is also a large software business; much of ORCL's build is leased or paid by customers, so its capex alone understates it.
- **b. Leave unset.** Pros: none. Cons: the wrong vote stays.

**Tier**
- **a. Promote both (Rec).** Pros: estimates, segments, S-curves; both matter to your AI theme. Cons: more requests, longer refreshes, two more names to review.
- **b. Promote ORCL only.** Pros: fixes the emptier one. Cons: AVGO's chip segment stays unseen.
- **c. Keep tracked.** Pros: lighter. Cons: permanent gaps.

*Links:* [Broadcom FY2025 10-K](https://www.sec.gov/Archives/edgar/data/1730168/000173016825000121/avgo-20251102.htm) (check Manufacturing and the commitments note; I could not confirm the wording) · [Oracle FY2026 results](https://www.oracle.com/news/announcement/q4fy26-earnings-release-2026-06-10/)

## 9. INFQ and the moat gate (AUD-20)
**Answered 2027-01-02: a. Built (D-M06-17).** INFQ was treated as a shell company, so it escaped the "invest only with a moat" gate (R1).

- **a. Judge by the operating company; it becomes UNRATED and needs your verdict (Rec).** Pros: R1 applies to it; matches the original brief. Cons: one more verdict.
- **b. Keep "not applicable".** Pros: no work. Cons: a loss-making young company passes a gate that Microsoft does not.

## 10. Losses that get deeper (AUD-16)
**Answered 2027-01-01: a. Built (D-M04-127).** If operating income goes from −1B to −5B on flat sales, no slowdown is triggered, because a percentage of a loss has no meaning.

- **a. Add an operating-margin test at −3 points, shown as information until tested on past cases (Rec).** Pros: works for losses; the 3-point line matches your gross-margin rule. Cons: the number has no source for operating margin; small firms swing more than that.
- **b. Same, active at once.** Pros: immediate warning. Cons: likely false alarms on RIVN and INFQ.
- **c. Leave it.** Pros: no false alarms. Cons: the survival gate is the only guard.

## 11. Review queue overflow (AUD-46)
Ten items a week are shared by all kinds, so the weekly news digest is dropped (again on 2026-12-21).

- **a. Reserve one slot for the digest, expire digests after 3 weeks, add "dismiss all of this kind" (Rec).** Pros: news always arrives; the backlog shrinks. Cons: 9 slots for the rest; an expired digest is not reviewed.
- **b. Raise the cap to 20.** Pros: simple. Cons: more work each week; it fills again.
- **c. Clear it by hand.** Pros: no code. Cons: it returns.

*Action either way:* spend one session clearing the queue in the UI, moat items last.

## 12. Calibration points
| Point | Recommended | Pros | Cons | Alternative |
|---|---|---|---|---|
| **Insider clusters.** Three Boeing directors bought within weeks; not counted, as only "opportunistic" buyers qualify | Show a separate "any 3 open-market buyers in 90 days" line, no vote yet | Nothing is missed; evidence builds up | One more line to read | Let it vote: stronger, but the research disagrees on whether outsiders can still profit |
| **Cyclical flag** covers 10 of 19 names — **answered 2027-01-01: count separate loss periods, built (D-M08-29)** | Need two loss periods, or one plus the margin range; use the latest 10 years | Drops one-off loss years and names whose margin only rose | May miss a real cyclical with a short history | Override names by hand, as you did for AMZN |
| **`capex_demand`** can only add, never subtract — **answered 2027-01-02: yes, built (D-M05-32); also for a negative return (D-M05-35)** | Neutral when growth-capex return reads DILUTING | Stops rewarding poor spending (MSFT today) | Early build-outs look diluting | A −1 vote: symmetric, but no source yet |
| **`steep`** (NVDA at +68%) has no vote | Treat as accelerating (+1) | Fastest growth no longer counts as blank | Steep growth is often near its peak | 0 with a "check for a peak" label |
| **`band_z`** follows the whole market | Add a second band relative to SPY, beside the first | Separates stock moves from market moves | Two numbers to read | Replace the first: simpler, but loses the plain price range |
| **Guidance hit rate** from 1 or 2 guides — **answered 2027-01-01: yes, built (D-M04-128)** | Need 4 or more before it feeds the slowdown test | No false confidence | Missing for newer names | 8 or more: firmer, but two years of quarters |

*Links:* [Cohen, Malloy, Pomorski: routine and opportunistic insiders](https://www.nber.org/papers/w16454) · [Alldredge and Blank: clustered insider buying](https://ideas.repec.org/a/bla/jfnres/v42y2019i2p331-360.html) · [Alpha Architect: how fast the signal fades](https://alphaarchitect.com/insider-trading-signals/) · [McKinsey: valuing cyclical companies](https://www.mckinsey.com/capabilities/strategy-and-corporate-finance/our-insights/how-to-value-cyclical-companies)

## 13. M03 leftovers
- **Flat band ±3%.** *Keep it as a starting value (Rec).* Pros: stops noise changing the stage. Cons: no source; about the rate of inflation. Alternative: remove it, and tiny moves count.
- **Young companies cannot read "emerging".** *Add a `young = true` setting (Rec).* Pros: INFQ can be labelled correctly. Cons: set by hand. Alternative: leave as accelerating or steep.

## 14. "CEO of equity" in your 13F note (Q3)
I cannot recommend a name: a search found no one known by that title, and the Fidelity reading is a guess.
- **a. Drop it until you find the source (Rec).** Pros: no wrong manager followed. Cons: one idea parked.
- **b. Name a manager.** Pros: works within one check. Cons: a very large firm such as Fidelity holds nearly everything, so its filing says little.

*Where to look:* the video or article behind your note, then [SEC full-text search](https://www.sec.gov/edgar/search/) for the firm's 13F.

## 15. Options data for M12 (Q5)
No decision needed yet, and no free source with full history was confirmed.
- **a. Decide at M12 (Rec).** Pros: prices and limits will be current. Cons: no volatility history builds up meanwhile.
- **b. Start saving a daily snapshot now.** Pros: a year of history by the time you need it. Cons: another daily job on a PC that is not always on, so gaps.
- **c. Pay for history.** Pros: complete. Cons: breaks S2 (free sources only).

*Links:* [EODHD](https://eodhd.com/financial-academy/stocks-data-analysis-examples/options-data-api-guide) · [Marketdata.app](https://www.marketdata.app/data/options/) · [ORATS](https://orats.com/data)

## 16. Questions found while fixing
| Point | Recommended | Pros | Cons | Alternative |
|---|---|---|---|---|
| **a. Filing due dates** move for weekends but not federal holidays | Move for both | Matches the SEC's rule; no false "overdue" for a day | None found | Leave it |
| **b. ROIC leaves out short-term borrowings and commercial paper** (AAPL, GOOG) — **answered 2026-12-31: yes, built (D-M04-120)** | Include them, as the survival gate now does | Same debt everywhere; ROIC no longer reads high | Changes ROIC, M05 and M06 readings; answer before your moat verdicts | Leave it, with a label |
| **c. Companies with annual revenue only** (new listings) now read "missing" in the slowdown test about 100 days after year end — **answered 2027-01-01: keep as built** | Keep as built | Old data never passes as current | Blocked for most of the year | Keep the annual reading, labelled "annual only" |
| **d. Companies that report order backlog (RPO) once a year** now read missing between annual reports — **answered 2027-01-02: yes, built (D-M05-33)** | Keep the figure for 12 months, labelled with its date | Uses the best data there is | Up to a year old | Missing after 100 days, as built |
| **e. Capex guides with no stated definition** are not scored | Keep as built | No false misses (Meta FY2024 was one) | Fewer scored guides | Score on plant and equipment payments, labelled |
| **f. Unused amounts in guidance sentences:** only ambiguous ones go to review | Keep as built | Your queue is already full | A few guides may be missed unseen | Queue all of them |
| **g. "Keep other" answers** cannot be reopened | Allow reopening | You can correct a slip | A little work | Leave final |
| **h. Old analyst-revision rows** keep the wrong sign for loss-making names (INFQ) | Correct them once from the stored snapshots | History is right | One rewrite of computed rows; no decision of yours is touched | Leave; new weeks are right |
| **i. Preferred stock in enterprise value** — **answered 2027-01-01: yes, built (D-M08-26).** MSTR's counts at its carrying value. **Boeing, Marvell and Alphabet** have preferred outstanding but state no carrying value, so their EV measures are missing; Boeing and Marvell fall back to P/S as headline (valuation check 2027-01-01) | Use the liquidation preference when stated | Closer to what holders are owed; would bring EV back for the three where it is tagged | Needs one tag check on your data; a convertible issue deep in the money is worth more than its preference | Leave, labelled |
| **j. Whole-company curves (M03)** may mix figures from before and after a restatement | Leave out the earlier years, as segment curves do | One basis per curve | Shorter history | Keep, with a mark |
| **k. A Form 4 correction that lists no trades** (MU, director Wright) — **answered 2027-01-01: drop if the balance proves it; built (D-M07-26)**. Printed 2027-01-01: its footnote says the December 21–23 sales were rescinded by the broker, and its balance is back at 23,333 shares, the figure before those sales; the new form is the corrected sale of December 29 | Drop the original's trades when a 4/A with no trades names that form's filing date and period, and its share balance equals the balance before those trades. Otherwise keep both and name the case in the run report | MU reads $3.92M of selling, not $7.83M; the balance proves the reversal, no wording is guessed | A rescission without a matching balance stays counted until you see the report line | Leave both counted |
| **l. Customer deposits** can be two quarters old and still carry a "more than doubled" mark (MRVL, May) — **answered 2027-01-02: yes, built (D-M05-34)** | Judge age against the newest report, as order backlog is | One rule for both lines | A few names lose the line until they report it again | Leave, the date is shown |

**Two checks on the SEC site** (the engine now treats stored filing times as UTC; that was inferred from your logs). Open each filing's index page and read "Accepted":
- [Micron 0000723125-26-000018](https://www.sec.gov/Archives/edgar/data/723125/000072312526000018/0000723125-26-000018-index.htm): expected about 16:02.
- [Tesla 0001628280-26-064366](https://www.sec.gov/Archives/edgar/data/1318605/000162828026064366/0001628280-26-064366-index.htm): expected about 09:04.

---
**Not checked:** I read search extracts, not the full pages, so confirm figures in the linked filings. Peer lists come from general knowledge plus the stored industry lists; each name's filing history still needs a check when it is added.

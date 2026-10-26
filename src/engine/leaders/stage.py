"""M03 Part 1: curve stage (rule 4, D-M03-4) and curve type (rule 5, D-M03-5); D-M03-11.

Stage by rules on fiscal-year revenue R, its dollar increment I = R − R(prior) and growth
g = I ÷ R(prior), read year by year so a "no change" year can hold the prior stage and a
changed stage is labelled "first reading" until the next year agrees. Cases, in order of
precedence (declining > past_inflection > emerging > accelerating > steep):

- fewer than 3 fiscal years, or a new segment (the first filing after a set break) →
  `not_identified`;
- `declining`: revenue below its prior peak ≥ 2 consecutive fiscal years; with `cvd_state`
  CYCLICAL_TROUGH the latest year reads `not_identified`, "held: cycle" (no −1 on a cycle);
- `past_inflection`: the increment below its prior peak ≥ 2 consecutive years **and** the
  latest increment not rising (the sitting-3 default: AWS 2024–25 read `accelerating`);
- flat band (D-M03-11): |growth| < 3%† reads `not_identified` "flat" — rising and falling
  increments of a mature, flat curve are noise, so no positive stage is read there (D32: a
  flat consumer segment would otherwise flip to `accelerating`); `maturing` is deferred;
- `emerging`: (curve < 10%† of company revenue on the staged basis, or launched < 3 fiscal
  years ago in its own series — a year at zero before it, never listing age or a set
  restart) and growth > 40%†;
- `accelerating`: increment and growth rising — noted "new curve or cycle?" with `cvd_state`;
- `steep`: increment rising, growth falling;
- otherwise (one year below the increment peak, or an increment that is not rising) the
  prior year's stage holds; with none, `not_identified`.

An owner-marked acquisition year (curve file) is not staged: its increment is left out of
the increment peak, the prior stage holds through it, and when it is the latest year the
stage row reads missing. Thresholds marked † are starting values from tech examples (D32);
calibrated at tuning.

Type: A = curve ≥ 50% of company revenue and confirmed M04 stage introduction or growth; B =
curve < 50% and confirmed stage mature, shake_out or decline (R6 "established company"); n_a
= fund, treasury-asset or shell periods (model tag); else unassigned; the owner's type in the
curve file wins. Never typed by listing age (SPCX, SPAC CIKs).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

EMERGING_SHARE = 0.10  # † (D32: from the pack's tech examples)
EMERGING_GROWTH = 0.40  # †
CAPTIVE_EXTERNAL = 0.50  # † (D32: from one company, Intel Foundry)
FLAT_BAND = 0.03  # † (D-M03-11)
YOUNG_YEARS = 3
TYPE_SHARE = 0.50  # rule 5 (R6)
STAGES = ("emerging", "accelerating", "steep", "past_inflection", "declining", "not_identified")
A_STAGES = ("introduction", "growth")
B_STAGES = ("mature", "shake_out", "decline")
NA_TAGS = ("fund", "asset_treasury", "spac_shell")
CYCLICAL_TROUGH = "CYCLICAL_TROUGH"
FROM_ZERO = math.inf  # growth from a year at or below zero (shown "n/m, from zero")


def pct(x: float | None) -> str:
    if x is None:
        return "—"
    if math.isinf(x):
        return "n/m (from zero)"
    return f"{x:+.1%}".replace("-", "−")


def money(x: float | None) -> str:
    if x is None:
        return "—"
    return f"${x / 1e6:,.0f}M".replace("$-", "−$")


def growth(prior: float, now: float) -> float | None:
    if prior > 0:
        return (now - prior) / prior
    if now > 0:
        return FROM_ZERO
    return None


@dataclass(frozen=True)
class YearReading:
    label: str
    value: float
    growth: float | None
    increment: float | None
    raw: str | None  # the case that fired, None = hold
    stage: str  # after holds
    why: str


@dataclass
class StageResult:
    stage: str  # value_text
    growth: float | None  # latest growth (FROM_ZERO possible)
    why: str
    history: list[YearReading]
    first_reading: bool = False
    missing: str = ""  # an acquisition year as the latest year
    notes: list[str] = field(default_factory=list)


def _below_peak_run(xs: list[float | None], t: int) -> int:
    """Consecutive years ending at t whose value lies below the peak of the values before it
    (None = left out of the peak and breaks the run)."""
    n = 0
    j = t
    while j >= 1:
        if xs[j] is None:
            break
        prior = [x for x in xs[:j] if x is not None]
        if not prior or xs[j] >= max(prior):
            break
        n += 1
        j -= 1
    return n


def stage_series(
    values: list[tuple[str, float]],
    *,
    shares: dict[str, float] | None = None,
    cvd_state: str | None = None,
    new_segment: bool = False,
    acquisition: frozenset[str] | set[str] = frozenset(),
) -> StageResult:
    """Stage of a curve from its consecutive fiscal-year values, oldest first."""
    shares = shares or {}
    labels = [lab for lab, _ in values]
    rev = [v for _, v in values]
    inc: list[float | None] = [None] + [rev[j] - rev[j - 1] for j in range(1, len(rev))]
    gro: list[float | None] = [None] + [growth(rev[j - 1], rev[j]) for j in range(1, len(rev))]
    peak_inc = [None if (labels[j] in acquisition) else inc[j] for j in range(len(rev))]
    first_pos = next((j for j, v in enumerate(rev) if v > 0), None)
    launched = first_pos is not None and first_pos > 0  # a year at or below zero before it
    history: list[YearReading] = []
    prior_stage: str | None = None
    for t in range(len(rev)):
        raw, why = _classify(t, labels, rev, inc, gro, peak_inc, shares, launched, first_pos,
                             acquisition)  # fmt: skip
        if raw is None:
            stage = prior_stage or "not_identified"
            why = f"{why}: prior stage holds ({prior_stage})" if prior_stage else (
                f"{why}; no prior stage")  # fmt: skip
        else:
            stage = raw
        history.append(YearReading(labels[t], rev[t], gro[t], inc[t], raw, stage, why))
        prior_stage = stage if t >= 2 else None
    if not history:
        return StageResult("not_identified", None, "no fiscal years", history)
    last = history[-1]
    res = StageResult(last.stage, last.growth, last.why, history)
    if last.label in acquisition:
        res.missing = (f"acquisition year {last.label} (owner-marked in the curve file): "
                       "marked, not staged")  # fmt: skip
        return res
    if new_segment:
        res.stage, res.why = "not_identified", (
            "new segment: the first filing after a segment-set break (first reading after the "
            "next annual report)")  # fmt: skip
        return res
    if last.raw == "declining" and cvd_state == CYCLICAL_TROUGH:
        res.stage = "not_identified"
        res.why = f"held: cycle — {last.why}; cvd_state CYCLICAL_TROUGH (would read declining)"
    if res.stage == "accelerating":
        res.notes.append(f"new curve or cycle? read with cvd_state {cvd_state or 'missing'}")
    prev = history[-2].stage if len(history) >= 3 else None
    res.first_reading = res.stage != "not_identified" and prev != res.stage
    return res


def _classify(t, labels, rev, inc, gro, peak_inc, shares, launched, first_pos, acquisition):
    if t < 2:
        return "not_identified", f"fewer than 3 fiscal years ({t + 1})"
    if labels[t] in acquisition:
        return None, f"{labels[t]} acquisition year (owner-marked): not staged"
    below_rev = _below_peak_run(rev, t)
    if below_rev >= 2:
        return "declining", f"revenue below its prior peak {below_rev} fiscal years"
    i_t, i_p, g_t, g_p = inc[t], inc[t - 1], gro[t], gro[t - 1]
    rising = i_t is not None and i_p is not None and i_t > i_p
    below_inc = _below_peak_run(peak_inc, t)
    if below_inc >= 2 and not rising:
        return "past_inflection", (f"increment {money(i_t)} below its peak {below_inc} years "
                                   f"and not rising (prior {money(i_p)})")  # fmt: skip
    if g_t is not None and not math.isinf(g_t) and abs(g_t) < FLAT_BAND:
        return "not_identified", (f"flat: growth {pct(g_t)} within ±{FLAT_BAND:.0%}† "
                                  "(increments too small to read a stage)")  # fmt: skip
    share = shares.get(labels[t])
    young = launched and first_pos is not None and t - first_pos < YOUNG_YEARS
    if (
        g_t is not None
        and g_t > EMERGING_GROWTH
        and ((share is not None and share < EMERGING_SHARE) or young)
    ):
        size = (f"{share:.1%} of company revenue < {EMERGING_SHARE:.0%}†"
                if share is not None and share < EMERGING_SHARE else
                f"launched {labels[first_pos]} (< {YOUNG_YEARS} fiscal years)")  # fmt: skip
        return "emerging", f"{size} and growth {pct(g_t)} > {EMERGING_GROWTH:.0%}†"
    if rising and g_t is not None and g_p is not None:
        if g_t >= g_p:
            return "accelerating", (f"increment rising {money(i_p)} → {money(i_t)} and growth "
                                    f"rising {pct(g_p)} → {pct(g_t)}")  # fmt: skip
        return "steep", (f"increment rising {money(i_p)} → {money(i_t)}, growth falling "
                         f"{pct(g_p)} → {pct(g_t)}")  # fmt: skip
    if below_inc == 1:
        return None, f"one year below the increment peak ({money(i_t)})"
    return None, f"increment not rising ({money(i_p)} → {money(i_t)})"


def curve_type(
    share: float | None, confirmed: str | None, tag: str | None, override: str | None
) -> tuple[str, str]:
    """(A | B | n_a | unassigned, why) per rule 5; the owner's type wins."""
    if override:
        return override, f"owner type {override} (curve file)"
    if tag in NA_TAGS:
        return "n_a", f"model tag {tag}: no curve type (fund, treasury-asset or shell periods)"
    if share is None:
        return "unassigned", "no curve share of company revenue for the latest fiscal year"
    if confirmed is None:
        return "unassigned", (f"curve {share:.1%} of revenue; M04 stage not confirmed (M04 setup "
                              "page)")  # fmt: skip
    if share >= TYPE_SHARE and confirmed in A_STAGES:
        return "A", f"curve {share:.1%} ≥ 50% of revenue, confirmed stage {confirmed}"
    if share < TYPE_SHARE and confirmed in B_STAGES:
        return "B", f"curve {share:.1%} < 50% of revenue, confirmed stage {confirmed}"
    return "unassigned", (f"curve {share:.1%} of revenue with confirmed stage {confirmed} "
                          "matches neither A nor B (owner may set type)")  # fmt: skip

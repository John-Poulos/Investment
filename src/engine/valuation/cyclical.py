"""The R6 cyclical flag (D-M08-3, -28, -29, rule 5; MVP_PLAN item 5: M08 owns it per company).

Computed over the last 10† fiscal years (fewer labelled; fewer than 5† → not computed), from
two tests: separate loss periods in GAAP diluted EPS (net income's sign when EPS is untagged,
labelled), and an operating-margin range (max − min) ≥ 30 pp†. A loss period is a run of loss
years with a profit year before or after it, however long the run. Cyclical =

- two or more loss periods, or
- one loss period plus the margin range.

The margin range alone does not flag: it also catches a margin that only rose (NVDA, AVGO). A
start-up that never earned (RIVN) has no loss period, as there is no profit to swing from.

The owner's `cyclical = true / false` in `config/valuation.toml` wins and is shown with the
computed tests beside it. D32 / D9: the rule's evidence is one memory company (MU) and the
PEG trap note (S18) — tech-only; a low-margin cyclical (retail, distribution) with one loss
period never reaches 30 pp and is missed. Both test values are always shown so the owner
can override.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.financials.nep import Year
from engine.valuation.params import Override, Params


@dataclass
class Flag:
    cyclical: bool | None  # None = not computed (too few years) and no override
    computed: bool | None
    n_years: int
    span: str
    eps_test: str
    margin_test: str
    override: Override | None = None

    @property
    def source(self) -> str:
        if self.override is not None and self.override.cyclical is not None:
            return "owner"
        return "computed" if self.computed is not None else "not computed"

    def text(self) -> str:
        if self.computed is None:
            comp = f"not computed: {self.n_years} fiscal years (needs 5)"
        else:
            comp = f"computed {'cyclical' if self.computed else 'not cyclical'}"
        head = {True: "cyclical", False: "not cyclical", None: "not flagged"}[self.cyclical]
        own = ""
        if self.source == "owner":
            own = f" (owner override: {self.override.reason}; {comp})"
        else:
            own = f" ({comp})"
        return (
            f"cyclical flag: {head}{own}; {self.span}: {self.eps_test}; "
            f"{self.margin_test}; cyclical = 2 loss periods, or 1 plus the margin range "
            "(rule 5, D-M08-29)"
        )


def flag(ys: list[Year], p: Params, override: Override | None = None) -> Flag:
    last = ys[-p.cyclical_years :]
    n = len(last)
    span = (
        f"{last[0].label}–{last[-1].label} ({n} of {p.cyclical_years} fiscal years)"
        if last
        else "no fiscal years"
    )
    # EPS sign changes and loss periods (net income's sign when EPS is untagged)
    signs, basis = [], "diluted EPS"
    for y in last:
        v = y.eps if y.eps is not None else y.ni
        if y.eps is None and y.ni is not None:
            basis = "diluted EPS (net income where EPS untagged)"
        if v is not None and v != 0:
            signs.append((y.label, v))
    flips = [
        f"{a[0]} {a[1]:+.2f} → {b[0]} {b[1]:+.2f}"
        for a, b in zip(signs, signs[1:], strict=False)
        if (a[1] > 0) != (b[1] > 0)
    ]
    # a run of loss years counts once, and only with a profit year in the window
    starts = [i for i, (_, v) in enumerate(signs) if v < 0 and (i == 0 or signs[i - 1][1] > 0)]
    periods = len(starts) if flips else 0
    eps_test = f"{basis} loss periods {periods}, sign change " + (
        f"yes ({len(flips)}): {'; '.join(flips[:3])}" if flips else "no"
    )
    margins = [(y.label, m) for y in last if (m := y.op_margin) is not None]
    if margins:
        lo, hi = min(margins, key=lambda x: x[1]), max(margins, key=lambda x: x[1])
        rng = hi[1] - lo[1]
        m_hit = rng >= p.margin_range_pp
        margin_test = (
            f"operating-margin range {rng:.1f} pp ({lo[0]} {lo[1]:.1f}% to {hi[0]} "
            f"{hi[1]:.1f}%; line {p.margin_range_pp:g} pp†) → "
            f"{'yes' if m_hit else 'no'}"
        )
    else:
        m_hit, margin_test = False, "operating margin: no year with revenue and operating income"
    swings = periods >= 2 or (periods == 1 and m_hit)
    computed = None if n < p.cyclical_min_years else swings
    final = computed
    if override is not None and override.cyclical is not None:
        final = override.cyclical
    return Flag(final, computed, n, span, eps_test, margin_test, override)

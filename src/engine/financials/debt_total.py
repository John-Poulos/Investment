"""One rule for a company's total debt at a balance-sheet date (D-M04-120), read by the debt
rows, enterprise value (M08) and ROIC.

- Long-term debt: the noncurrent line; without it the total that includes current maturities.
- Current debt: `DebtCurrent` (commercial paper and short-term borrowings inside), else current
  maturities + short-term borrowings (commercial paper only without them).
- Current maturities without a tag = total − noncurrent line, when both are tagged on the same
  basis (the noncurrent line without leases).
- Short-term borrowings equal to the current maturities are the same debt under two tags
  (Marvell): counted once, named.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.sec.asof import AsOfPoint

SAME = 0.01  # two tags within 1% state the same amount


@dataclass
class Debt:
    total: float | None
    text: str
    used: list[tuple[AsOfPoint, str]] = field(default_factory=list)
    no_long: bool = False  # neither long-term line is tagged at the date
    no_current: bool = False  # nothing says what falls due within a year


def same_amount(a: float, b: float) -> bool:
    return a > 0 and b > 0 and abs(a - b) <= SAME * max(a, b)


def total_debt(
    nonc: AsOfPoint | None,
    total: AsOfPoint | None,
    dc: AsOfPoint | None,
    ltdc: AsOfPoint | None,
    stb: AsOfPoint | None,
    cp: AsOfPoint | None,
) -> Debt:
    used: list[tuple[AsOfPoint, str]] = []
    other, name = (stb, "ShortTermBorrowings") if stb is not None else (cp, "CommercialPaper")

    def take(p: AsOfPoint, what: str) -> float:
        used.append((p, what))
        return float(p.value)

    def plus_other(maturities: float | None) -> tuple[float, str]:
        if other is None:
            return 0.0, ""
        if other is stb and maturities is not None and same_amount(maturities, float(other.value)):
            return 0.0, f" ({name} states the same amount, counted once)"
        return take(other, name), f" + {name}"

    if nonc is None and total is not None:
        value = take(total, "LongTermDebt (incl. current)")
        # the maturities inside the total may be tagged as short-term borrowings as well
        more, text = plus_other(float(ltdc.value) if ltdc is not None else None)
        return Debt(value + more, "LongTermDebt (incl. current maturities)" + text, used)

    cur: float | None = None
    ctext = ""
    if nonc is not None:
        long = take(nonc, "long-term debt")
    if dc is not None:
        cur, ctext = take(dc, "DebtCurrent"), "DebtCurrent"
    else:
        mat: float | None = None
        if ltdc is not None:
            notes = "NotesPayableCurrent" in ltdc.method  # Oracle (D-M04-124)
            what = "NotesPayableCurrent" if notes else "LongTermDebtCurrent"
            mat, ctext = take(ltdc, what), what
        elif nonc is not None and total is not None and "Lease" not in nonc.method:
            gap = float(total.value) - float(nonc.value)
            if gap >= 0:
                take(total, "LongTermDebt (incl. current)")
                mat, ctext = gap, "current maturities (LongTermDebt − noncurrent)"
        more, text = plus_other(mat)
        if mat is not None or other is not None:
            cur = (mat or 0.0) + more
            ctext = (ctext + text).removeprefix(" + ")
    if nonc is None:
        if cur is None:
            return Debt(None, "no debt tags", used, no_long=True, no_current=True)
        return Debt(cur, ctext + " (no long-term debt tag)", used, no_long=True)
    text = "long-term debt + " + (ctext or "no current-debt tag (taken as none, named)")
    return Debt(long + (cur or 0.0), text, used, no_current=cur is None)

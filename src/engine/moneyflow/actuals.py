"""Actual capex on each company's own definition (D-M02-29, D-M02-32).

Recipe from the guidance clause:
- "including principal payments on finance leases" → PP&E payments + finance-lease
  principal (Meta);
- "including finance leases" → PP&E payments + new finance-lease right-of-use assets,
  always approximate (Microsoft: assets obtained, not principal paid);
- no clause → PP&E payments, fallback productive assets (broader: includes software and
  intangibles; labelled);
- `config/capex_definitions.toml` overrides a company's recipe (Amazon's cash capex).
The first plus term is required; any other missing term makes the value approximate,
"excludes …".

Shown actual (D-M02-32): a recipe that agrees with a stated actual within 1% is
"reconciled"; when the recipe is approximate, partial or off by more than 1%, the
stated figure is shown with the recipe and the gap beside it (a gap on an exact recipe
also raises an `m02_capex_gap` review item); with no statement the recipe stands with
its label; with no recipe value the stated figure stands alone. Missing stays missing.

A guide stored without a clause (D-M02-68, AUD-34) is compared on the company's own stated
figure for that period when there is one; else on the nearest clause the company stated in
another guide or actual; else on PP&E only when its stated capex equals PP&E payments in some
period; else it is not scored (`guide_definition`).
"""

from __future__ import annotations

import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from engine.moneyflow.periods import (
    Span,
    calendar_fiscal,
    fiscal_year_end,
    span_of,
    tag_points,
    value_for,
)
from engine.moneyflow.stated import StatedRow, stated_for
from engine.sec.xbrl_facts import Point

DEFINITIONS = Path("config/capex_definitions.toml")
TOLERANCE = 0.01  # reconciled within 1%
# An exact recipe this far from a stated figure means the sentence was misread (live check:
# a fiscal-year figure taken as a quarter), not that the recipe is wrong: the recipe stays.
MISREAD = 0.25
# A recipe known to leave parts out (a clause it cannot map, a term with no value) is a lower
# bound: a stated total above it is expected. Twice the recipe is a half-year or a year figure.
MISREAD_TIMES = 2.0
PPE = "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment"
PRODUCTIVE = "us-gaap:PaymentsToAcquireProductiveAssets"
LEASE_PRINCIPAL = "us-gaap:FinanceLeasePrincipalPayments"
LEASE_ROU = "us-gaap:RightOfUseAssetObtainedInExchangeForFinanceLeaseLiability"
_PRINCIPAL = re.compile(
    r"principal (?:payments? )?(?:on|of|for|under) finance leases?"
    r"|finance[- ]lease principal",
    re.IGNORECASE,
)
_FIN_LEASE = re.compile(r"\bfinance leases?\b", re.IGNORECASE)
_NAMES = {
    PPE: "payments for property and equipment",
    PRODUCTIVE: "payments for productive assets",
    LEASE_PRINCIPAL: "finance-lease principal payments",
    LEASE_ROU: "new finance-lease assets",
}


@dataclass(frozen=True)
class Recipe:
    key: str
    label: str
    plus: tuple[str, ...]
    minus: tuple[str, ...] = ()
    approximate: bool = False
    fallback: str | None = None  # replaces plus[0] when it has no value (labelled broader)
    source: str = "clause"  # clause | override | default
    unmapped: bool = False  # the company's clause names something the recipe does not read


@dataclass(frozen=True)
class RecipeValue:
    value: float
    approximate: bool
    note: str  # "", "approximate: excludes …", "fallback: … (broader)"
    how: str  # tags and periods used
    recipe: Recipe
    incomplete: bool = False  # known to leave parts of the company's definition out


def name_of(term: str) -> str:
    return _NAMES.get(term, term)


def load_overrides(path: Path = DEFINITIONS) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return {k.upper(): v for k, v in data.items() if isinstance(v, dict)}


def recipe_for(clause: str | None, override: dict[str, Any] | None = None) -> Recipe:
    if override:
        return Recipe(
            "override",
            override.get("definition") or "company definition (config/capex_definitions.toml)",
            tuple(override.get("plus") or (PPE,)),
            tuple(override.get("minus") or ()),
            bool(override.get("approximate", False)),
            None,
            "override",
        )
    if clause and _PRINCIPAL.search(clause):
        return Recipe(
            "ppe+lease_principal", "PP&E payments + finance-lease principal", (PPE, LEASE_PRINCIPAL)
        )
    if clause and _FIN_LEASE.search(clause):
        return Recipe(
            "ppe+lease_assets",
            "PP&E payments + new finance-lease assets",
            (PPE, LEASE_ROU),
            approximate=True,
        )
    if clause:
        return Recipe(
            "ppe",
            f'PP&E payments (clause not mapped: "{clause}")',
            (PPE,),
            approximate=True,
            fallback=PRODUCTIVE,
            unmapped=True,
        )
    return Recipe("ppe", "PP&E payments", (PPE,), fallback=PRODUCTIVE, source="default")


class Book:
    """Per-company cache of tag points (one build per tag)."""

    def __init__(self, engine: sqlite3.Connection, cik: str) -> None:
        self.engine, self.cik = engine, cik
        self.fye = fiscal_year_end(engine, cik)
        self._points: dict[str, tuple[Point, ...]] = {}

    def points(self, term: str) -> tuple[Point, ...]:
        if term not in self._points:
            tax, _, tag = term.partition(":")
            built = tag_points(self.engine, self.cik, tax, tag)
            self._points[term] = built.points if built else ()
        return self._points[term]


def compute(book: Book, recipe: Recipe, span: Span) -> RecipeValue | None:
    first = recipe.plus[0]
    found = value_for(book.points(first), span)
    notes = []
    if found is None and recipe.fallback:
        found = value_for(book.points(recipe.fallback), span)
        if found is not None:
            notes.append(
                f"fallback: {name_of(recipe.fallback)} (broader: includes software and intangibles)"
            )
    if found is None:
        return None
    total, how, missing = found.value, [f"{name_of(first)} {found.how}"], []
    for sign, terms in ((1, recipe.plus[1:]), (-1, recipe.minus)):
        for t in terms:
            f = value_for(book.points(t), span)
            if f is None:
                missing.append(name_of(t))
                continue
            total += sign * f.value
            how.append(f"{'+' if sign > 0 else '−'} {name_of(t)}")
    if missing:
        notes.append("approximate: excludes " + ", ".join(missing))
    approximate = recipe.approximate or bool(missing) or bool(notes and "fallback" in notes[0])
    return RecipeValue(
        total,
        approximate,
        "; ".join(notes),
        "; ".join(how),
        recipe,
        incomplete=recipe.unmapped or bool(missing and recipe.plus[1:] and not recipe.minus),
    )


@dataclass(frozen=True)
class Actual:
    period: str
    shown: float | None
    source: str  # recipe | stated | none
    status: str  # reconciled | gap | approximate | no statement | stated only | missing
    recipe: RecipeValue | None
    stated: StatedRow | None
    gap: float | None  # (recipe − stated) ÷ stated
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        if self.status == "reconciled":
            return f"reconciled ({abs(self.gap or 0):.1%})"
        if self.status == "approximate" and self.gap is not None:
            return f"stated shown; recipe ≈, gap {self.gap:+.1%}"
        if self.status == "gap" and self.gap is not None:
            return f"stated shown; recipe off by {self.gap:+.1%}"
        if self.status == "doubtful statement" and self.gap is not None:
            return (
                f"recipe shown; stated figure {-self.gap / (1 + self.gap):+.0%} off, likely misread"
            )
        return self.status


def _stated_key(label: str, fye: str | None) -> str:
    """CY2026 on a calendar-year company is stated as FY2026."""
    if label.startswith("CY") and calendar_fiscal(fye):
        return "FY" + label[2:]
    return label


def actual_for(
    book: Book,
    label: str,
    clause: str | None,
    override: dict[str, Any] | None = None,
    stated: dict[str, StatedRow] | None = None,
) -> Actual:
    span = span_of(label, book.fye)
    stated = stated if stated is not None else stated_for(book.engine, book.cik)
    st = stated.get(_stated_key(label, book.fye))
    rv = compute(book, recipe_for(clause, override), span) if span else None
    if rv is None and st is None:
        return Actual(label, None, "none", "missing", None, None, None)
    if rv is None:
        return Actual(label, st.value, "stated", "stated only", None, st, None)
    if st is None:
        status = "approximate" if rv.approximate else "no statement"
        return Actual(label, rv.value, "recipe", status, rv, None, None)
    gap = (rv.value - st.value) / st.value
    if abs(gap) <= TOLERANCE and not rv.approximate:
        return Actual(label, rv.value, "recipe", "reconciled", rv, st, gap)
    # a period taken from the call is an inference: far off even an approximate recipe, doubt it
    far = abs(gap) > MISREAD
    if far and gap < 0 and rv.incomplete:
        far = st.value >= MISREAD_TIMES * rv.value
    if far and (not rv.approximate or st.period_how == "call quarter"):
        return Actual(label, rv.value, "recipe", "doubtful statement", rv, st, gap)
    status = "approximate" if rv.approximate else "gap"
    return Actual(label, st.value, "stated", status, rv, st, gap)


NO_DEFINITION = "capex definition not stated by the company"


@dataclass(frozen=True)
class Definition:
    """The definition a guide is compared on: its clause (None = PP&E payments), where a
    clause it did not state itself came from, or why it cannot be scored."""

    clause: str | None
    source: str = ""
    unscored: str = ""


def nearest_clause(engine: sqlite3.Connection, cik: str, on: str) -> tuple[str, str] | None:
    """(clause, date stated) nearest in time to `on`, from the company's capex guides and
    stated actuals; the earlier one on a tie."""
    rows = engine.execute(
        "SELECT clause, substr(stated_on, 1, 10) AS d FROM guidance WHERE cik = ? AND "
        "metric = 'capex' AND clause IS NOT NULL UNION SELECT clause, substr(stated_on, 1, 10) "
        "FROM capex_stated WHERE cik = ? AND clause IS NOT NULL ORDER BY 2, 1",
        (cik, cik),
    ).fetchall()
    day = date.fromisoformat(on[:10])
    best = min(rows, key=lambda r: abs((date.fromisoformat(r[1]) - day).days), default=None)
    return (best[0], best[1]) if best else None


def guide_definition(
    book: Book,
    period: str,
    clause: str | None,
    stated_on: str,
    override: dict[str, Any] | None,
    stated: dict[str, StatedRow],
) -> Definition:
    """Which definition an ended guide is compared on (D-M02-68)."""
    if clause or override:
        return Definition(clause)
    own = actual_for(book, period, None, None, stated)
    if own.stated is not None and own.status in ("reconciled", "gap", "stated only"):
        return Definition(None)  # the company's own figure for the period is the actual
    near = nearest_clause(book.engine, book.cik, stated_on)
    if near is not None:
        return Definition(near[0], f'definition from {near[1]}: "{near[0]}"')
    if any(actual_for(book, p, None, None, stated).status == "reconciled" for p in stated):
        return Definition(None)
    return Definition(None, unscored=NO_DEFINITION)


def overrides_by_cik(engine: sqlite3.Connection, path: Path = DEFINITIONS) -> dict[str, dict]:
    """Override sections keyed by CIK (tickers resolved through the stored ticker table)."""
    out = {}
    for ticker, section in load_overrides(path).items():
        row = engine.execute(
            "SELECT cik FROM ticker WHERE ticker = ? AND valid_to IS NULL", (ticker,)
        ).fetchone()
        if row:
            out[row[0]] = section | {"ticker": ticker}
    return out


def latest_clause(engine: sqlite3.Connection, cik: str) -> str | None:
    """The clause of the company's latest capex guidance row, if any."""
    row = engine.execute(
        "SELECT clause FROM guidance WHERE cik = ? AND metric = 'capex' AND clause IS NOT NULL "
        "ORDER BY stated_on DESC LIMIT 1",
        (cik,),
    ).fetchone()
    return row[0] if row else None

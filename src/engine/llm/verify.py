"""Mechanical checks on LLM output (M00_SEARCH D21, grounded pipeline step 5).

- A quote must appear in the passage it cites, after normalizing whitespace,
  curly quotes and dashes (case kept). Quotes shorter than MIN_QUOTE are rejected.
- Every number in a claim must appear in the cited quotes or in the code-supplied
  facts the claim is about, number and scale word read together ("$145 million" is not
  a fact of 145 billion), so the model can neither invent nor rescale a figure.
- A claim may not say the guidance moved the other way than the code computed (AUD-49).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

MIN_QUOTE = 12

_SPACE = re.compile(r"\s+")
_TRANS = str.maketrans(
    {"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "−": "-", "\xa0": " "}
)
_NUMBER = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])\d+(?:\.\d+)?")


def normalize(text: str) -> str:
    return _SPACE.sub(" ", text.translate(_TRANS)).strip()


def quote_found(quote: str, passage: str) -> bool:
    q = normalize(quote).strip(" .…\"'")
    return len(q) >= MIN_QUOTE and q in normalize(passage)


def numbers(text: str) -> set[Decimal]:
    out = set()
    for m in _NUMBER.finditer(text):
        try:
            out.add(Decimal(m.group(0).replace(",", "")).normalize())
        except InvalidOperation:
            continue
    return out


def scaled_forms(values: Iterable[Decimal]) -> set[Decimal]:
    """A fact in the forms a sentence may state it: raw, in millions, in billions."""
    out = set()
    for v in values:
        for f in (Decimal(1), Decimal(10) ** 6, Decimal(10) ** 9):
            out.add((abs(v) / f).normalize())
    return out


@dataclass(frozen=True)
class Amount:
    """A number as a text states it: every value it can mean, with its unit if stated."""

    number: Decimal  # as written, without its scale
    values: frozenset[Decimal]
    unit: str | None  # $ | % | None
    scaled: bool
    start: int
    end: int


_AMOUNT = re.compile(
    r"(?P<cur>\$\s?)?(?<![\w.])(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:[\s-]*(?P<word>(?i:trillion|billion|million|thousand|tn|bn|mn))\b|(?P<letter>[TBMK])\b)?"
    r"(?P<pct>\s?%|\s?percent\b)?",
)
_SCALE = {
    "trillion": 12, "tn": 12, "T": 12, "billion": 9, "bn": 9, "B": 9,
    "million": 6, "mn": 6, "M": 6, "thousand": 3, "K": 3,
}  # fmt: skip
_RANGE_JOIN = re.compile(r"\s*(?:-|to)\s*", re.IGNORECASE)
_LIST_JOIN = re.compile(r"\s*(?:,|and|or|,\s*and|,\s*or)\s*", re.IGNORECASE)


def amounts(text: str) -> list[Amount]:
    """The numbers of a text with scale and unit read together. "$125-145 billion" gives both
    ends in billions; in "2.5 and 3 billion" the first may mean 2.5 or 2.5 billion."""
    text = normalize(text)
    found = list(_AMOUNT.finditer(text))
    out: list[Amount] = []
    for m, nxt in zip(reversed(found), [None, *reversed(found)], strict=False):
        n = Decimal(m["n"].replace(",", ""))
        exp = _SCALE.get((m["word"] or "").lower() or m["letter"] or "")
        unit = "%" if m["pct"] else "$" if m["cur"] else None
        values, scaled = {n * Decimal(10) ** (exp or 0)}, exp is not None
        year = m["cur"] is None and re.fullmatch(r"(?:19|20)\d\d", m["n"]) is not None
        if nxt is not None and exp is None and not m["pct"]:  # shares the next number's scale?
            after, gap = out[-1], text[m.end() : nxt.start()]
            ranged = _RANGE_JOIN.fullmatch(gap) is not None and not year
            if ranged or _LIST_JOIN.fullmatch(gap):
                shared = {n * v / after.number for v in after.values if after.number}
                values = (shared or values) if ranged else values | shared
                scaled = ranged and after.scaled
                unit = unit or (after.unit if ranged else None)
        out.append(Amount(n, frozenset(values), unit, scaled, m.start(), m.end()))
    return out[::-1]


def _same(a: Amount, b: Amount) -> bool:
    return bool(a.values & b.values) and (a.unit is None or b.unit is None or a.unit == b.unit)


def unsupported_numbers(
    claim: str, quotes: Iterable[str], facts: Iterable[Decimal]
) -> set[Decimal]:
    """Numbers of the claim that no quote and no fact states with the same scale and unit:
    "$145 million" is not supported by a fact of 145 billion (AUD-49)."""
    known = [a for q in quotes for a in amounts(q)]
    exact = {abs(f) for f in facts}
    return {
        a.number
        for a in amounts(claim)
        if not (a.values & exact) and not any(_same(a, k) for k in known)
    }


def states_value(text: str, value: Decimal) -> bool:
    """The text states this value: with its scale word, or as a bare table figure that may be
    in millions or billions."""
    return any(
        abs(value) in a.values or (not a.scaled and a.number in scaled_forms([value]))
        for a in amounts(text)
    )


_UP = r"(?:raised|raises|raising|increased|increases|lifted|boosted|hiked)"
_DOWN = r"(?:lowered|lowers|lowering|reduced|reduces|cut|cuts|decreased|trimmed)"
_OUTLOOK = r"(?:guidance|outlook|forecast|range|low end|high end)"
_BETWEEN = (  # only words that name the guidance itself: not "increased costs in the outlook"
    r"(?:(?:the|its|our|their|full[- ]year|annual|fiscal|quarterly|low|high|lower|upper|end|of|"
    r"20\d\d|capital|expenditures?|capex|spending|revenue|expenses?|total|operating|income|"
    r"margin|gross|tax|rate|eps|earnings)\s+){0,7}"
)


def _moved(claim: str, verbs: str) -> bool:
    return bool(
        re.search(
            rf"\b{verbs}\s+{_BETWEEN}{_OUTLOOK}\b"
            rf"|\b{_OUTLOOK}\s+(?:was|were|is|has been|have been)\s+{verbs}\b",
            claim,
            re.IGNORECASE,
        )
    )


def wrong_direction(
    claim: str,
    kind: str,
    prev: tuple[Decimal, Decimal] | None = None,
    new: tuple[Decimal, Decimal] | None = None,
) -> bool:
    """The claim says the guidance moved the other way than the code found (`changes.classify`
    kind), or states the move with its two values swapped. Causes ("increased costs") are not
    read as a direction; a claim that names no direction passes."""
    up, down = _moved(claim, _UP), _moved(claim, _DOWN)
    if (kind.startswith("raised") and down and not up) or (
        kind.startswith("lowered") and up and not down
    ):
        return True
    if prev is None or new is None:
        return False
    old_only = {abs(v) for v in prev} - {abs(v) for v in new}
    new_only = {abs(v) for v in new} - {abs(v) for v in prev}
    text = normalize(claim)
    for m in re.finditer(r"\bfrom\b[^.;]{0,120}", text, re.IGNORECASE):
        seen = [a.values for a in amounts(m.group(0))]
        first_new = next((i for i, v in enumerate(seen) if v & new_only), None)
        first_old = next((i for i, v in enumerate(seen) if v & old_only), None)
        if first_new is not None and first_old is not None and first_new < first_old:
            return True
    return False

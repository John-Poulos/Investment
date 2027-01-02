"""Stored Form 4 rows as M07 reads them (rules 1, 3 and 7 of M07_OWNERSHIP.md).

- Kinds (rule 1, R22): `buy` = open-market P on a non-derivative line; `sale` = S on a
  non-derivative line; `issuer_buy` = P bought from the issuer (offering, private placement,
  "from the issuer") or code A with a price and a contract footnote (offer letter,
  purchase agreement; Tan) — shown, not scored, not in net flow; everything else (A, D, F,
  M, G, J, K, C, X, W, U, derivative P/S) is `other`: listed "not in total".
- Plan status of a sale (rule 3, D-SEC-10): a row footnote says 10b5-1 → `plan`; the form
  checkbox is set but the row is not identified → `plan_na`; otherwise non-plan.
- Security (D-M07-22, audit fix AUD-27): only common equity is read as an insider trade; a
  P, S or priced A on preferred stock, notes, warrants, ... is `other_security`, and one whose
  title says neither is `unclassified_security`. Both are shown, never scored or summed.
- Form 4/A (rule 7, D-M07-15, D-M07-24): a 4/A row replaces the earlier row of the same owner,
  transaction date, code and shares (`insider_txn.replaced_by`); rows left over then pair in
  order with the earlier rows of the same owner, date and code when the counts are equal, or
  take the only one ("matched on code"); last, a row matches on owner, date and shares alone
  (a corrected code). Otherwise the 4/A row stands alone and the pass logs it. The 4/A row
  keeps the original's filing day, so the day's signal is corrected in place and no second
  alert fires.
- A 4/A that lists no trade cancels the original (D-M07-26, owner 16k) only when the share
  balance proves it: it names the original's filing date and period, and every line it holds
  is back at the balance before the original's trades (`find_cancellations`). Otherwise both
  stand and the pass logs the case.
- The same trade on two related holders' forms (a fund and its partner) is counted once and
  both filers are named (D-M07-23, audit fix AUD-26; `mark_same_trades`).
- Purchases in an underwritten or registered offering stay `issuer_buy`
  (`purchase_from_issuer`), never open-market buys (D-M07-16).
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

from engine.sec.identity import normalize_cik
from engine.sec.insiders import BASIS_FORM_ONLY

_ISSUER_P = re.compile(
    r"\b(from the (issuer|company|registrant)|directly from|private placement|registered direct|"
    r"subscription agreement|securities purchase agreement|public offering|"
    r"underwritten offering|registered offering|in (the|an?|its) offering)\b",
    re.IGNORECASE,
)
_CONTRACT_A = re.compile(
    r"\b(offer letter|employment agreement|letter agreement|purchase agreement|subscription "
    r"agreement|required to purchase|agreed to purchase|purchased? from the (issuer|company)|"
    r"private placement)\b",
    re.IGNORECASE,
)

# Security titles (D-M07-22). A pill right beside common stock ("Common Stock and associated
# preferred stock purchase rights") is still common stock, so it is dropped first.
_PILL = re.compile(
    r"[(,]?\s*(?:and|with|including|together with)\s+(?:the\s+)?(?:associated|related|attached|"
    r"accompanying)\b.*?\brights?\b\)?",
    re.IGNORECASE,
)
_OTHER_SECURITY = re.compile(
    r"\b(preferred|preference|warrants?|notes?|debentures?|bonds?|rights?)\b",
    re.IGNORECASE,
)
_COMMON = re.compile(
    r"\bcommon(?![a-z])|\bordinary shares?\b|\bcapital stock\b|\bclass [a-z] (?:stock|shares?)\b|"
    r"\bamerican deposit[ao]ry (?:shares?|receipts?)\b|\bADSs?\b|\bADRs?\b|"
    r"\b(?:subordinate|multiple) voting shares?\b|"
    r"\bshares? of beneficial interest\b",
    re.IGNORECASE,
)
# A title that opens with the common share is common whatever it mentions later ("Common Stock
# (subject to repurchase rights)"), unless a warrant, right or note follows directly.
_LEADS_COMMON = re.compile(
    r"^\W*(?:class [a-z] )?(?:(?:non-?)?voting )?(?:common (?:stock|shares?)|ordinary shares?)\b"
    r"(?!\W*(?:(?:and|purchase|pre-?funded)\W+)*(?:warrants?|rights?|options?|notes?)\b)",
    re.IGNORECASE,
)


def security_kind(title: str | None) -> str:
    """common | other | unclassified, from the Form 4 security title (D-M07-22)."""
    t = _PILL.sub(" ", title or "")
    if _LEADS_COMMON.search(t):
        return "common"
    if _OTHER_SECURITY.search(t):
        return "other"
    return "common" if _COMMON.search(t) else "unclassified"


@dataclass
class Row:
    accession: str
    line: int
    filed: str  # the form's filing date
    doc_type: str  # 4 or 4/A
    owner_cik: str | None
    owner_name: str | None
    role: str | None
    table_kind: str | None
    title: str | None
    txn_date: str | None
    code: str | None
    acquired_disposed: str | None
    shares: float | None
    price: float | None
    shares_after: float | None
    direct_indirect: str | None
    nature: str | None
    footnotes: dict[str, str]
    is_10b5_1: int | None
    plan_basis: str | None
    replaced_by: str | None
    parser_version: str
    day: str = ""  # filing day the row counts on (a 4/A row: the original's)
    restates: str | None = None  # accession of the row this 4/A row replaced
    match: str | None = None  # how this 4/A row was matched: "shares" | "code" (D-M07-15)
    cancelled: bool = False  # by a 4/A without trades (D-M07-26); `replaced_by` names it
    same_as: Row | None = None  # the counted row of a related holder's form (D-M07-23)

    @property
    def usd(self) -> float | None:
        if self.shares is None or self.price is None:
            return None
        return float(self.shares) * float(self.price)

    @property
    def kind(self) -> str:
        return row_kind(self)

    @property
    def plan(self) -> str | None:
        """plan | plan_na | non_plan for a sale; None otherwise."""
        if self.kind != "sale":
            return None
        if self.is_10b5_1 == 1:
            return "plan"
        if self.is_10b5_1 is None and self.plan_basis == BASIS_FORM_ONLY:
            return "plan_na"
        return "non_plan"

    @property
    def effective(self) -> bool:
        return self.replaced_by is None


def row_kind(r: Row) -> str:
    kind = _trade_kind(r)
    if kind == "other":
        return kind
    sec = security_kind(r.title)
    return kind if sec == "common" else f"{sec}_security"


def _trade_kind(r: Row) -> str:
    notes = " ".join(r.footnotes.values())
    if r.table_kind == "non_derivative" and r.code == "P":
        return "issuer_buy" if _ISSUER_P.search(notes) else "buy"
    if r.table_kind == "non_derivative" and r.code == "S":
        return "sale"
    if r.code == "A" and r.price and float(r.price) > 0 and _CONTRACT_A.search(notes):
        return "issuer_buy"
    return "other"


@dataclass
class HoldingLine:
    accession: str
    line: int
    table_kind: str
    title: str | None
    shares: float | None
    direct_indirect: str | None
    nature: str | None


@dataclass
class Issuer:
    """Every stored Form 4 row and holding line of one issuer, with 4/A links applied."""

    cik: str
    rows: list[Row] = field(default_factory=list)
    holdings: dict[str, list[HoldingLine]] = field(default_factory=dict)

    def by_accession(self) -> dict[str, list[Row]]:
        out: dict[str, list[Row]] = {}
        for r in self.rows:
            out.setdefault(r.accession, []).append(r)
        return out

    def effective(self) -> list[Row]:
        return [r for r in self.rows if r.effective]


def load(engine: sqlite3.Connection, cik: str) -> Issuer:
    norm = normalize_cik(cik) or cik
    out = Issuer(norm)
    for r in engine.execute(
        "SELECT t.*, d.filed, d.doc_type, d.parser_version FROM insider_txn t JOIN form4_doc d "
        "ON d.accession = t.accession WHERE t.issuer_cik = ? ORDER BY d.filed, t.accession, t.line",
        (norm,),
    ):
        out.rows.append(
            Row(
                accession=r["accession"],
                line=r["line"],
                filed=r["filed"] or "",
                doc_type=r["doc_type"],
                owner_cik=r["owner_cik"],
                owner_name=r["owner_name"],
                role=r["role"],
                table_kind=r["table_kind"],
                title=r["security_title"],
                txn_date=r["txn_date"],
                code=r["code"],
                acquired_disposed=r["acquired_disposed"],
                shares=_f(r["shares"]),
                price=_f(r["price"]),
                shares_after=_f(r["shares_after"]),
                direct_indirect=r["direct_indirect"],
                nature=r["nature_of_ownership"],
                footnotes=json.loads(r["footnotes"]) if r["footnotes"] else {},
                is_10b5_1=r["is_10b5_1"],
                plan_basis=r["plan_basis"],
                replaced_by=r["replaced_by"],
                parser_version=r["parser_version"],
                day=r["filed"] or "",
            )  # fmt: skip
        )
    for h in engine.execute(
        "SELECT h.* FROM form4_holding h JOIN form4_doc d ON d.accession = h.accession "
        "WHERE d.issuer_cik = ? ORDER BY h.accession, h.line",
        (norm,),
    ):
        out.holdings.setdefault(h["accession"], []).append(
            HoldingLine(
                h["accession"],
                h["line"],
                h["table_kind"],
                h["title"],
                _f(h["shares"]),
                h["direct_indirect"],
                h["nature"],
            )  # fmt: skip
        )
    _attribute(out)
    _mark_cancelled(out)
    mark_same_trades(out.rows)
    return out


def _f(v: object) -> float | None:
    return None if v is None else float(v)  # type: ignore[arg-type]


def _attribute(issuer: Issuer) -> None:
    """Days for 4/A rows: the matching of `link_amendments`, applied where the stored link
    agrees (rows are in filing order, so a chain of amendments keeps the first original's
    day)."""
    pairs = match_amendments(
        [
            (r.accession, r.line, r.owner_cik, r.txn_date, r.shares, r.code, r.doc_type)
            for r in issuer.rows
        ]  # fmt: skip
    ).links
    at = {(r.accession, r.line): r for r in issuer.rows}
    for a_acc, a_line, o_acc, o_line, how in pairs:
        n, o = at[(a_acc, a_line)], at[(o_acc, o_line)]
        if o.replaced_by == a_acc:
            n.restates, n.day, n.match = o.accession, o.day, how


def _mark_cancelled(issuer: Issuer) -> None:
    """A row replaced by a 4/A that has no rows of its own was cancelled, not corrected."""
    with_rows = {r.accession for r in issuer.rows}
    for r in issuer.rows:
        r.cancelled = r.replaced_by is not None and r.replaced_by not in with_rows


def _same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) < 0.5


def _same_trade(group_a: list[Row], group_b: list[Row]) -> bool:
    """Two owners' equal rows are one trade only with evidence of shared ownership: different
    forms, the same plan status, an indirect holding on at least one side, and the same
    shares owned after, two or more equal rows, or a share count that is not a round lot."""
    a, b = group_a[0], group_b[0]
    if a.accession == b.accession or a.plan != b.plan:
        return False
    if "I" not in {r.direct_indirect for r in group_a + group_b}:
        return False  # two insiders each trading their own shares
    after = {r.shares_after for r in group_a if r.shares_after is not None}
    return (
        any(r.shares_after in after for r in group_b)
        or min(len(group_a), len(group_b)) >= 2
        or bool((a.shares or 0) % 100)
    )


def mark_same_trades(rows: list[Row]) -> None:
    """D-M07-23: one trade reported on two related holders' Form 4s (same date, code, title,
    shares and price; different owner and accession) is counted once: `same_as` points to
    the counted row. Rows pair one to one, so an owner's own repeated fills are never
    collapsed. Only open-market P and S rows with a price; grants are left alone."""
    groups: dict[tuple, dict[str, list[Row]]] = {}
    for r in rows:
        if r.effective and r.kind in ("buy", "sale") and r.owner_cik and r.shares and r.price:
            key = (r.txn_date, r.code, (r.title or "").strip().lower(), r.shares, r.price)
            groups.setdefault(key, {}).setdefault(r.owner_cik, []).append(r)
    # rows equal between two owners across the forms' whole trade list: evidence of two or more
    pairs: dict[tuple[str, str, str | None], list[tuple[list[Row], list[Row]]]] = {}
    for key, owners in groups.items():
        first, *rest = owners.values()
        for i, b in enumerate(rest):
            for a in [first, *rest[:i]]:
                pairs.setdefault((a[0].owner_cik, b[0].owner_cik, key[0]), []).append((a, b))
    for matched in pairs.values():
        all_a = [r for a, _ in matched for r in a]
        all_b = [r for _, b in matched for r in b]
        if not _same_trade(all_a, all_b):
            continue
        for a, b in matched:
            for keep, dup in zip(a, b, strict=False):
                if dup.same_as is None and keep.same_as is not dup:
                    dup.same_as = keep.same_as or keep


@dataclass
class AmendMatch:
    # (4/A accession, line, original accession, line, "shares" | "code")
    links: list[tuple[str, int, str, int, str]] = field(default_factory=list)
    # (4/A accession, line, earlier unreplaced rows of the same owner, date and code)
    unmatched: list[tuple[str, int, int]] = field(default_factory=list)


def match_amendments(rows: list[tuple]) -> AmendMatch:
    """Rule 7, D-M07-15 and D-M07-24 on rows (accession, line, owner CIK, txn date, shares,
    code, doc type) in filing order. Per 4/A, against the earlier rows not yet replaced:
    (1) same owner, date, shares and code, most recently filed first; (2) same owner, date and
    code: paired in order when both sides have as many rows left, else the only candidate;
    (3) same owner, date and shares (the 4/A corrects the code)."""
    out = AmendMatch()
    replaced: set[tuple[str, int]] = set()
    for acc in dict.fromkeys(r[0] for r in rows if r[6] == "4/A"):
        first = next(i for i, r in enumerate(rows) if r[0] == acc)
        earlier = [r for r in rows[:first] if r[0] != acc]
        left = [r for r in rows if r[0] == acc and r[2] is not None]

        def free(a: tuple, *, earlier: list[tuple] = earlier) -> list[tuple]:
            return [o for o in earlier if (o[0], o[1]) not in replaced and o[2:4] == a[2:4]]

        def link(a: tuple, o: tuple, how: str) -> None:
            replaced.add((o[0], o[1]))
            out.links.append((a[0], a[1], o[0], o[1], how))

        def by_shares(todo: list[tuple], same_code: bool) -> list[tuple]:
            rest = []
            for a in todo:
                hit = [o for o in free(a) if _same(o[4], a[4]) and (o[5] == a[5] or not same_code)]
                if hit:
                    # the newest filing's rows, in the form's own order
                    link(a, next(o for o in hit if o[0] == hit[-1][0]), "shares")
                else:
                    rest.append(a)
            return rest

        left = by_shares(left, same_code=True)
        rest = []
        for key in dict.fromkeys(a[2:4] + a[5:6] for a in left):
            mine = [a for a in left if a[2:4] + a[5:6] == key]
            cands = [o for o in free(mine[0]) if o[5] == mine[0][5]]
            n = len(mine) if len(cands) == len(mine) else 1 if len(cands) == 1 else 0
            for a, o in zip(mine[:n], cands[:n], strict=True):
                link(a, o, "code")
            rest += mine[n:]
        for a in by_shares(sorted(rest, key=lambda a: a[1]), same_code=False):
            out.unmatched.append((a[0], a[1], sum(o[5] == a[5] for o in free(a))))
    return out


def _line_key(title: str | None, di: str | None, nature: str | None) -> tuple[str, str, str]:
    def norm(v: str | None) -> str:
        return " ".join((v or "").split()).lower()

    return norm(title), di or "", norm(nature)


def _before_trades(lines: list[sqlite3.Row]) -> dict[tuple, float] | None:
    """Shares held per line before the form's trades. None = the form's own "owned after"
    figures do not follow from its trades, so nothing can be proven from them."""
    start: dict[tuple, float] = {}
    held: dict[tuple, float] = {}
    for r in lines:
        sh, after = _f(r["shares"]), _f(r["shares_after"])
        sign = {"A": 1, "D": -1}.get(r["acquired_disposed"])
        if r["table_kind"] != "non_derivative" or sh is None or after is None or sign is None:
            return None
        key = _line_key(r["security_title"], r["direct_indirect"], r["nature_of_ownership"])
        if key not in held:
            start[key] = held[key] = after - sign * sh
        held[key] += sign * sh
        if not _same(held[key], after):
            return None
    return start


@dataclass
class Cancellations:
    found: list[tuple[str, str]] = field(default_factory=list)  # (4/A, cancelled original)
    unproven: list[tuple[str, str, str]] = field(default_factory=list)  # (4/A, original, why)


def find_cancellations(
    engine: sqlite3.Connection, cik: str, replaced: set[tuple[str, int]]
) -> Cancellations:
    """D-M07-26: per 4/A without a trade row, the form it cancels. Candidates: earlier forms of
    the same owner and period with trades, none of them already `replaced`."""
    out = Cancellations()
    docs = engine.execute(
        "SELECT accession, doc_type, period_of_report, filed, original_filed, transactions, "
        "owners FROM form4_doc WHERE issuer_cik = ? ORDER BY filed, accession",
        (cik,),
    ).fetchall()

    def owners(d: sqlite3.Row) -> set[str]:
        return {o["cik"] for o in json.loads(d["owners"]) if o.get("cik")}

    done: set[str] = set()
    for i, a in enumerate(docs):
        if a["doc_type"] != "4/A" or a["transactions"] or not a["period_of_report"]:
            continue
        cands = {}
        for o in docs[:i]:
            if not o["transactions"] or o["accession"] in done:
                continue
            if not owners(a) or owners(o) != owners(a):
                continue
            if o["period_of_report"] != a["period_of_report"]:
                continue
            lines = engine.execute(
                "SELECT * FROM insider_txn WHERE accession = ? ORDER BY line", (o["accession"],)
            ).fetchall()
            if not any((r["accession"], r["line"]) in replaced for r in lines):
                cands[o["accession"]] = (o, lines)
        if not cands:
            continue  # nothing stored that could count twice
        named = [acc for acc, (o, _) in cands.items() if o["filed"] == a["original_filed"]]
        if len(named) != 1:
            why = (f"it names an original filed {a['original_filed'] or 'on no stated date'}, "
                   f"{len(named)} stored form(s) match")  # fmt: skip
            out.unproven.append((a["accession"], ", ".join(cands), why))
            continue
        orig = named[0]
        before = _before_trades(cands[orig][1])
        held: dict[tuple, list[float | None]] = {}
        for h in engine.execute(
            "SELECT * FROM form4_holding WHERE accession = ? AND table_kind = 'non_derivative'",
            (a["accession"],),
        ):
            key = _line_key(h["title"], h["direct_indirect"], h["nature"])
            held.setdefault(key, []).append(_f(h["shares"]))
        if before is None:
            why = "the original's own balances do not give the shares held before its trades"
        elif all(len(held.get(k, [])) == 1 and _same(held[k][0], v) for k, v in before.items()):
            done.add(orig)
            out.found.append((a["accession"], orig))
            continue
        else:
            why = "its share balance is not the one before the original's trades"
        out.unproven.append((a["accession"], orig, why))
    return out


@dataclass
class LinkResult:
    links: int = 0
    by_code: int = 0  # links made by the D-M07-15 fallback
    log: list[str] = field(default_factory=list)  # 4/A rows kept apart (both count)
    cancelled: list[str] = field(default_factory=list)  # originals cancelled (D-M07-26)


def link_amendments(engine: sqlite3.Connection, cik: str) -> LinkResult:
    """Set `insider_txn.replaced_by` for the issuer from scratch (rule 7, D-M07-15; see
    `match_amendments`). Caller owns the transaction."""
    norm = normalize_cik(cik) or cik
    engine.execute("UPDATE insider_txn SET replaced_by = NULL WHERE issuer_cik = ?", (norm,))
    rows = engine.execute(
        "SELECT t.accession, t.line, t.owner_cik, t.owner_name, t.txn_date, t.shares, t.code, "
        "d.doc_type FROM insider_txn t JOIN form4_doc d ON d.accession = t.accession WHERE "
        "t.issuer_cik = ? ORDER BY d.filed, t.accession, t.line",
        (norm,),
    ).fetchall()
    m = match_amendments(
        [
            (
                r["accession"],
                r["line"],
                r["owner_cik"],
                r["txn_date"],
                _f(r["shares"]),
                r["code"],
                r["doc_type"],
            )
            for r in rows
        ]  # fmt: skip
    )
    engine.executemany(
        "UPDATE insider_txn SET replaced_by = ? WHERE accession = ? AND line = ?",
        [(a_acc, o_acc, o_line) for a_acc, _, o_acc, o_line, _ in m.links],
    )
    gone = find_cancellations(engine, norm, {(x[2], x[3]) for x in m.links})
    engine.executemany("UPDATE insider_txn SET replaced_by = ? WHERE accession = ?", gone.found)
    at = {(r["accession"], r["line"]): r for r in rows}
    res = LinkResult(len(m.links), sum(1 for x in m.links if x[4] == "code"))
    res.cancelled = [
        f"Form 4 {orig} cancelled by Form 4/A {acc}: the 4/A lists no trade and its share "
        "balance is the one before the original's trades (D-M07-26)"
        for acc, orig in gone.found
    ]
    res.log += [
        f"Form 4/A {acc} lists no trade; {orig} still counted: {why} (D-M07-26)"
        for acc, orig, why in gone.unproven
    ]
    for acc, line, n in m.unmatched:
        r = at[(acc, line)]
        res.log.append(
            f"Form 4/A {acc} line {line} ({r['owner_name'] or r['owner_cik']}, {r['txn_date']}, "
            f"{r['code']} {r['shares']} sh): no earlier row of the same owner, date and shares; "
            + ("none of the same owner, date and code: stands alone (both count)" if n == 0
               else f"{n} of the same owner, date and code: ambiguous, kept apart (both count)")
        )  # fmt: skip
    return res

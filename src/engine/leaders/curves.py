"""M03 Part 1: the curve map and the curve series (D-M03-1, -2, -4; D-M03-9, -10).

**Curve map** (`config/m03_curves.toml`, owner-edited, the app never writes it; D-M03-2,
D-M03-9): one `[[curve]]` per curve — `ticker` and/or `cik` (10 digits, wins), `member` (a
segment or product member, or "company" for whole-company revenue), `label` (lowercase, goes
into the signal name `curve_stage.<label>`, D-M03-8), optional `category` (default: the
`theme`), `theme` (an M02 theme key), `type` (owner override A / B / n_a, D-M03-5), `axis`
("segment" or "product" when a member name is on both), `acquisition_years` (["FY2024"]:
marked, not staged) and `note`. A member matches by its local name, case and prefix ignored,
without a trailing "Member" or "Segment" (`AmazonWebServices` matches
`amzn:AmazonWebServicesSegmentMember`). An unknown field, a bad label or type, or a
duplicate label rejects the whole file; the refresh and the tab then map no curve and show
the error.

**Series** (rule 2, D-M04-42, D-M03-10): fiscal-year revenue of a member from `fact_dim`
(10-K-type instances, revenue tags, annual periods, the member alone on its axis), or the
company's revenue from `fact` (`fy_points`). Walking the annual filings newest first, a
filing whose member set differs from the next newer one ends the series (a break: the series
restarts, never merged) unless M04's `renames()` pairs every changed member (Boeing's BDS
rename, values agreeing within 1%). Within the kept filings the latest filing wins per fiscal
year, the first-filed value is kept for hover. Shell periods are left out on the document's
period end, as `facts_as_of` does for `fact` (entity_link `spac_shell`). Only the newest run
of consecutive fiscal years is kept. Intersegment revenue (`ConsolidationItemsAxis` =
an intersegment member beside the curve's member) gives external revenue = total −
|intersegment| (rule 3); without it the external split is unknown.

Nothing here writes; 0 requests.
"""

from __future__ import annotations

import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from engine.financials import units
from engine.financials.capex import fiscal_label, fy_points
from engine.financials.filings import shell_before
from engine.financials.units_view import ANNUAL_FORMS, _annual, _only_role, renames
from engine.sec.identity import normalize_cik
from engine.sec.instance_dim import local, rows

CURVES_FILE = Path("config/m03_curves.toml")
COMPANY = "company"
TYPES = ("A", "B", "n_a")
AXES = {"segment": "StatementBusinessSegmentsAxis", "product": "ProductOrServiceAxis"}
AXIS_TITLE = {
    "segment": "Segments",
    "product": "Revenue by product or service",
    "company": "Company revenue",
}
LABEL = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
FY = re.compile(r"^FY\d{4}$")
FIELDS = {"ticker", "cik", "member", "label", "category", "theme", "type", "axis",
          "acquisition_years", "note"}  # fmt: skip
UNCATEGORISED = "uncategorised"
RECAST_TOL = 0.005  # relative: a value another filing reports differently by more is a recast


class CurveFileError(ValueError):
    """The curve file breaks a rule (unknown field, bad label, type or axis, duplicate label)."""


@dataclass(frozen=True)
class CurveEntry:
    member: str
    label: str
    ticker: str | None = None
    cik: str | None = None
    category: str = UNCATEGORISED
    theme: str | None = None
    type: str | None = None
    axis: str | None = None
    acquisition_years: tuple[str, ...] = ()
    note: str = ""

    @property
    def is_company(self) -> bool:
        return self.member.lower() == COMPANY

    @property
    def who(self) -> str:
        return self.ticker or self.cik or "?"

    def matches(self, cik: str | None, ticker: str | None) -> bool:
        norm = normalize_cik(cik) if cik else None
        if self.cik is not None:
            return self.cik == norm
        return ticker is not None and self.ticker == ticker.upper()


@dataclass(frozen=True)
class CurveFile:
    path: str
    entries: tuple[CurveEntry, ...]
    error: str = ""

    def for_company(self, cik: str | None, ticker: str | None = None) -> list[CurveEntry]:
        return [e for e in self.entries if e.matches(cik, ticker)]


def parse(data: dict, path: str = str(CURVES_FILE)) -> CurveFile:
    """Validate the parsed TOML; raises CurveFileError on the first broken entry."""
    items = data.get("curve", [])
    if not isinstance(items, list):
        raise CurveFileError("[[curve]] entries expected")
    out: list[CurveEntry] = []
    seen: set[str] = set()
    for i, r in enumerate(items, 1):
        if not isinstance(r, dict):
            raise CurveFileError(f"entry {i}: not a table")
        where = f"entry {i} ({r.get('label') or r.get('ticker') or r.get('cik')})"
        unknown = set(r) - FIELDS
        if unknown:
            raise CurveFileError(f"{where}: unknown field(s) {', '.join(sorted(unknown))}")
        cik = r.get("cik")
        if cik is not None and (not isinstance(cik, str) or not re.fullmatch(r"\d{10}", cik)):
            raise CurveFileError(f"{where}: cik must be 10 digits as text")
        ticker = r.get("ticker")
        if cik is None and not ticker:
            raise CurveFileError(f"{where}: needs a cik or a ticker")
        member = str(r.get("member") or "").strip()
        if not member:
            raise CurveFileError(
                f'{where}: needs a member (a segment or product member, or "company")'
            )
        label = str(r.get("label") or "")
        if not LABEL.match(label):
            raise CurveFileError(f"{where}: label must be lowercase letters, digits and _ "
                                 "(starting with a letter, at most 40), e.g. aws")  # fmt: skip
        if label in seen:
            raise CurveFileError(f"{where}: label {label!r} used twice (one signal name each)")
        seen.add(label)
        typ = r.get("type")
        if typ is not None and typ not in TYPES:
            raise CurveFileError(f"{where}: type must be one of {', '.join(TYPES)}")
        axis = r.get("axis")
        if axis is not None and axis not in AXES:
            raise CurveFileError(f"{where}: axis must be segment or product")
        acq = r.get("acquisition_years", [])
        if not isinstance(acq, list) or not all(isinstance(a, str) and FY.match(a) for a in acq):
            raise CurveFileError(f'{where}: acquisition_years must be a list like ["FY2024"]')
        theme = str(r["theme"]).strip() if r.get("theme") else None
        category = str(r.get("category") or "").strip() or theme or UNCATEGORISED
        out.append(CurveEntry(member, label, str(ticker).upper() if ticker else None, cik,
                              category, theme, typ, axis, tuple(acq),
                              str(r.get("note") or "").strip()))  # fmt: skip
    return CurveFile(path, tuple(out))


def load(path: Path = CURVES_FILE) -> CurveFile:
    """A missing file maps no curve; a broken one raises."""
    if not path.exists():
        return CurveFile(str(path), ())
    with path.open("rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as e:
            raise CurveFileError(f"{path}: not valid TOML: {e}") from e
    return parse(data, str(path))


def load_safe(path: Path = CURVES_FILE) -> CurveFile:
    """For the refresh and the app: a broken file maps no curve and carries the error."""
    try:
        return load(path)
    except CurveFileError as e:
        return CurveFile(str(path), (), str(e))


def member_key(name: str) -> str:
    """`amzn:AmazonWebServicesSegmentMember`, `AmazonWebServices` → `amazonwebservices`."""
    x = re.sub(r"[^a-z0-9]", "", local(name).lower())
    for suffix in ("reportablesegment", "operatingsegment", "segment"):
        if x.endswith(suffix) and len(x) > len(suffix):
            return x[: -len(suffix)]
    return x


# --- Series ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Point:
    label: str  # FY2025
    end: str
    value: float
    accession: str
    filed: str
    first_value: float
    first_accession: str
    first_filed: str
    concept: str

    @property
    def recast(self) -> bool:
        return abs(self.value - self.first_value) > RECAST_TOL * max(abs(self.value), 1.0)


@dataclass
class Series:
    source: str  # segment | product | company
    member: str  # qualified member, or "company"
    name: str  # display name
    points: list[Point]  # consecutive fiscal years, oldest first
    intersegment: dict[str, Point] = field(default_factory=dict)  # label → |intersegment|
    renamed_from: list[str] = field(default_factory=list)
    new_segment: bool = False
    restart: str = ""  # the break that restarted the series, "" when none
    notes: list[str] = field(default_factory=list)

    @property
    def latest(self) -> Point | None:
        return self.points[-1] if self.points else None

    def value(self, label: str) -> float | None:
        p = next((p for p in self.points if p.label == label), None)
        return p.value if p else None

    def external(self) -> list[Point]:
        """External revenue (total − |intersegment|) for the newest consecutive years whose
        intersegment revenue is disclosed; [] when the latest year has none (rule 3)."""
        out: list[Point] = []
        for p in reversed(self.points):
            i = self.intersegment.get(p.label)
            if i is None:
                break
            out.append(
                Point(
                    p.label,
                    p.end,
                    p.value - abs(i.value),
                    p.accession,
                    p.filed,
                    p.first_value - abs(i.first_value),
                    p.first_accession,
                    p.first_filed,
                    f"{p.concept} − intersegment",
                )  # fmt: skip
            )
        return list(reversed(out))


@dataclass
class AxisTable:
    role: str  # segment | product
    title: str
    latest: str  # newest annual accession with revenue on this axis
    series: list[Series]
    notes: list[str]
    members_all: list[str]  # every member any stored annual filing reported (before breaks too)


def _doc_ends(engine: sqlite3.Connection, cik: str) -> dict[str, str]:
    """accession → the period its document reports on (filing.report_date, else the newest
    period end among its dimensional rows), for the shell boundary."""
    out = {
        r[0]: r[1]
        for r in engine.execute(
            "SELECT f.accession, f.report_date FROM filing f JOIN filing_cik c ON "
            "c.accession = f.accession WHERE c.cik = ? AND f.report_date IS NOT NULL",
            (cik,),
        )
    }
    for acc, end in engine.execute(
        "SELECT accession, max(period_end) FROM fact_dim WHERE cik = ? GROUP BY accession", (cik,)
    ):
        out.setdefault(acc, end)
    return out


def _intersegment(dims: str, axis_local: str) -> bool:
    """The member alone on its axis plus an intersegment member on ConsolidationItemsAxis."""
    seen_inter = False
    for p in dims.split(";"):
        axis, member = p.split("=", 1)
        a = axis.split(":")[-1]
        if a == axis_local:
            continue
        if a == "ConsolidationItemsAxis" and "intersegment" in member.lower():
            seen_inter = True
            continue
        return False
    return seen_inter


def _priority(r: sqlite3.Row) -> tuple[int, int]:
    tag = r["concept"].split(":")[-1]
    rank = units.REVENUE_TAGS.index(tag) if tag in units.REVENUE_TAGS else 99
    return rank, 1 if "ConsolidationItemsAxis" in r["dims"] else 0


def _by_filing(rs: list[sqlite3.Row]) -> dict[str, dict[str, dict[str, sqlite3.Row]]]:
    """accession → member → fiscal label → the row of the best revenue concept."""
    out: dict[str, dict[str, dict[str, sqlite3.Row]]] = {}
    for r in rs:
        slot = out.setdefault(r["accession"], {}).setdefault(r["member"], {})
        lab = fiscal_label(r["period_end"])
        if lab not in slot or _priority(r) < _priority(slot[lab]):
            slot[lab] = r
    return out


def _consecutive(points: list[Point]) -> list[Point]:
    """The newest run of consecutive fiscal years (a gap restarts the series)."""
    pts = sorted(points, key=lambda p: p.end)
    run: list[Point] = []
    for p in reversed(pts):
        if run and int(run[-1].label[2:]) - int(p.label[2:]) != 1:
            break
        run.append(p)
    return list(reversed(run))


def _point(label: str, hits: list[tuple[str, str, sqlite3.Row]]) -> Point:
    hits = sorted(hits, key=lambda h: (h[0], h[1]))
    first, last = hits[0][2], hits[-1][2]
    return Point(label, last["period_end"], float(last["value"]), last["accession"],
                 last["filed"], float(first["value"]), first["accession"], first["filed"],
                 last["concept"])  # fmt: skip


def axis_table(engine: sqlite3.Connection, cik: str, role: str) -> AxisTable | None:
    """Every member on one axis as a series (rule 2), with the break / rename notes."""
    axis_local = AXES[role]
    norm = normalize_cik(cik) or cik
    rs = [
        r
        for r in rows(engine, norm, role=role)
        if r["concept"].split(":")[-1] in units.REVENUE_TAGS
        and r["unit"] == "USD"
        and _annual(r)
        and r["form"] in ANNUAL_FORMS
    ]
    boundary = shell_before(engine, norm)
    shell_note = ""
    if boundary:
        ends = _doc_ends(engine, norm)
        kept = [r for r in rs if ends.get(r["accession"], r["period_end"]) >= boundary]
        if len(kept) < len(rs):
            shell_note = (f"{len(rs) - len(kept)} value(s) from shell-period documents (before "
                          f"{boundary}) left out (entity_link spac_shell)")  # fmt: skip
        rs = kept
    total = [r for r in rs if _only_role(r["dims"], axis_local)]
    inter = [r for r in rs if _intersegment(r["dims"], axis_local)]
    if not total:
        return None
    by = _by_filing(total)
    filed = {r["accession"]: r["filed"] for r in total}
    accs = sorted(by, key=lambda a: (filed[a], a))
    members_all = sorted({m for a in accs for m in by[a]}, key=local)
    latest = accs[-1]
    epoch = [latest]
    mapping: dict[str, str] = {}  # older member name → current member name
    notes: list[str] = []
    restart = ""
    pre_break: set[str] = set()
    for acc in reversed(accs[:-1]):
        newer = epoch[-1]
        old_set, new_set = set(by[acc]), set(by[newer])
        if old_set != new_set:
            gone, new = old_set - new_set, new_set - old_set
            ren = renames(
                [r for r in total if r["accession"] == acc],
                [r for r in total if r["accession"] == newer],
                gone,
                new,
            )
            if set(ren) != gone or set(ren.values()) != new:
                g = ", ".join(sorted(local(m) for m in gone)) or "none"
                n = ", ".join(sorted(local(m) for m in new)) or "none"
                restart = (f"break: the set of {role}s changed from {acc} to {newer} (no longer "
                           f"reported: {g}; new: {n}); series restart at {newer}, never merged "
                           "(D-M04-42)")  # fmt: skip
                notes.append(restart[0].upper() + restart[1:] + ".")
                pre_break = old_set
                break
            for o, n in ren.items():
                mapping[o] = mapping.get(n, n)
            notes.append("Renamed member: " + ", ".join(
                f"{local(o)} → {local(n)}" for o, n in sorted(ren.items())
            ) + " (overlapping years agree within 1%); series continued.")  # fmt: skip
        epoch.append(acc)
    current = sorted(by[latest], key=local)
    series: list[Series] = []
    for m in current:
        hits: dict[str, list[tuple[str, str, sqlite3.Row]]] = {}
        renamed_from: set[str] = set()
        for acc in epoch:
            for raw, years in by[acc].items():
                if mapping.get(raw, raw) != m:
                    continue
                if raw != m:
                    renamed_from.add(local(raw))
                for lab, r in years.items():
                    hits.setdefault(lab, []).append((r["filed"], acc, r))
        pts = _consecutive([_point(lab, h) for lab, h in hits.items()])
        ihits: dict[str, list[tuple[str, str, sqlite3.Row]]] = {}
        for r in inter:
            if r["accession"] in epoch and mapping.get(r["member"], r["member"]) == m:
                ihits.setdefault(fiscal_label(r["period_end"]), []).append(
                    (r["filed"], r["accession"], r)
                )
        s = Series(role, m, local(m), pts, {lab: _point(lab, h) for lab, h in ihits.items()},
                   sorted(renamed_from), restart=restart)  # fmt: skip
        s.new_segment = bool(restart) and len(epoch) == 1 and m not in pre_break
        if shell_note:
            s.notes.append(shell_note)
        series.append(s)
    n_recast = sum(1 for s in series for p in s.points if p.recast)
    if n_recast:
        notes.append(f"{n_recast} value(s) were reported differently by another filing "
                     "(recast: the latest filing wins; first-filed value on hover).")  # fmt: skip
    if shell_note:
        notes.append(shell_note[0].upper() + shell_note[1:] + ".")
    return AxisTable(role, AXIS_TITLE[role], latest, series, notes, [local(m) for m in members_all])


def axis_tables(engine: sqlite3.Connection, cik: str) -> list[AxisTable]:
    """Segments, then product or service revenue: every disclosed member (D32, D-M03-2)."""
    return [t for role in AXES if (t := axis_table(engine, cik, role)) is not None]


def company_series(engine: sqlite3.Connection, cik: str, as_of: str) -> Series:
    """Whole-company revenue from `fact` (`fy_points`; shell periods out, latest filing wins,
    first-filed kept)."""
    norm = normalize_cik(cik) or cik
    pts = [
        Point(
            fiscal_label(p.end),
            p.end,
            p.value,
            p.accession,
            p.filed,
            p.first_value,
            p.first_accession,
            p.first_filed,
            "revenue",
        )  # fmt: skip
        for p in fy_points(engine, norm, "revenue", as_of).values()
        if p.start is not None
    ]
    by_label: dict[str, Point] = {}
    for p in sorted(pts, key=lambda p: (p.end, p.filed)):
        by_label[p.label] = p  # 52/53-week ends a day apart: one point per fiscal label
    s = Series(COMPANY, COMPANY, "company revenue", _consecutive(list(by_label.values())))
    boundary = shell_before(engine, norm)
    if boundary:
        s.notes.append(f"shell periods (documents before {boundary}) left out "
                       "(entity_link spac_shell)")  # fmt: skip
    return s


@dataclass(frozen=True)
class Found:
    series: Series | None
    missing: str = ""  # why there is no series
    role: str = ""


def find(
    tables: list[AxisTable], entry: CurveEntry, company: Series, *, has_dims: bool, tier: str = ""
) -> Found:
    """The mapped curve's series: the company's revenue, or the member on its axis."""
    if entry.is_company:
        if not company.points:
            why = "no company revenue stored (fiscal years)"
            if company.notes:  # INFQ: every stored year is the shell's
                why = f"no company revenue after the shell boundary ({company.notes[0]})"
            return Found(None, why, COMPANY)
        return Found(company, role=COMPANY)
    if tier == "tracked":
        return Found(None, "not disclosed as a fact: tracked names enter as whole-company "
                     "curves only (no instance reads, D-M03-1, D-M04-80); map member "
                     '"company" or promote the name')  # fmt: skip
    if not has_dims:
        return Found(None, "not disclosed as a fact: no dimensional facts stored for this "
                     "company (core and promoted names only, D-M03-1)")  # fmt: skip
    key = member_key(entry.member)
    hits = [
        (t, s)
        for t in tables
        if entry.axis is None or t.role == entry.axis
        for s in t.series
        if member_key(s.member) == key
    ]
    if not hits:
        older = [m for t in tables for m in t.members_all if member_key(m) == key]
        stored = ", ".join(s.name for t in tables for s in t.series) or "none"
        if older:
            return Found(None, f"member {entry.member} not in the newest annual filing's set "
                         f"(a break or a dropped member); current members: {stored}")  # fmt: skip
        return Found(None, f"not disclosed as a fact: member {entry.member} not among the "
                     f"stored members ({stored})")  # fmt: skip
    t, s = hits[0]  # segment axis first (AXES order)
    if not s.points:
        return Found(None, "no annual values for the member", t.role)
    return Found(s, role=t.role)

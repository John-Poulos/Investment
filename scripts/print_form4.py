"""Print stored Form 4s side by side, every field and footnote. Owner runs it; 0 requests, both
databases are opened read-only.

    uv run python scripts/print_form4.py ACCESSION [ACCESSION ...] [--data ...]

Reads each form's XML from the HTTP cache, so it also shows a 4/A that lists no trade. Fields equal
in every form are printed once; the others with one line per form. Writes logs/form4_<time>.txt.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from engine.sec.insiders import cached_xml, raw_xml_name
from engine.store.http import SqliteCache

ROOT = Path(__file__).resolve().parent.parent


def fields(raw: bytes) -> dict[str, str]:
    """Every value and attribute of the XML by its path; repeated elements are numbered."""
    out: dict[str, str] = {}

    def walk(el: ET.Element, path: str) -> None:
        text = " ".join((el.text or "").split())
        if text:
            out[path] = text
        for k, v in el.attrib.items():
            out[f"{path}@{k}"] = v
        names = [c.tag for c in el]
        seen: dict[str, int] = {}
        for c in el:
            seen[c.tag] = seen.get(c.tag, 0) + 1
            n = f"[{seen[c.tag]}]" if names.count(c.tag) > 1 or "Transaction" in c.tag else ""
            walk(c, f"{path}/{c.tag}{n}" if path else c.tag + n)

    walk(ET.fromstring(raw), "")
    return out


def compare(forms: dict[str, dict[str, str]]) -> list[str]:
    paths = list(dict.fromkeys(p for f in forms.values() for p in f))
    lines = []
    for p in paths:
        got = [f.get(p) for f in forms.values()]
        if len(got) > 1 and len(set(got)) == 1:
            lines.append(f"= {p}: {got[0]}")
            continue
        lines.append(f"  {p}")
        lines += [f"      {acc}: {v if v is not None else '—'}"
                  for acc, v in zip(forms, got, strict=True)]  # fmt: skip
    return lines


def read_only(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("accessions", nargs="+")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="the data folder")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for name in ("engine.db", "corpus.db"):
        if not (args.data / name).exists():
            print(f"FAILED: no database at {args.data / name}")
            return 1
    engine, corpus = read_only(args.data / "engine.db"), read_only(args.data / "corpus.db")
    lines = ["stored Form 4s, field by field · '=' same in every form · 0 requests", ""]
    forms: dict[str, dict[str, str]] = {}
    try:
        for acc in args.accessions:
            d = engine.execute(
                "SELECT d.issuer_cik, d.doc_type, d.filed, d.filename, d.transactions, "
                "f.primary_doc FROM form4_doc d LEFT JOIN filing f ON f.accession = d.accession "
                "WHERE d.accession = ?",
                (acc,),
            ).fetchone()
            if d is None:
                lines.append(f"{acc}: not stored as a parsed Form 4")
                continue
            lines.append(f"{acc}: form {d['doc_type']}, filed {d['filed']}, "
                         f"{d['transactions']} trade row(s) parsed")  # fmt: skip
            names = (d["filename"], raw_xml_name(d["primary_doc"]))
            hit = cached_xml(SqliteCache(corpus), d["issuer_cik"], acc, names, datetime.now(UTC))
            if hit is None:
                lines.append("  its XML is not in the cache")
                continue
            forms[acc] = fields(hit[1])
    finally:
        engine.close()
        corpus.close()
    lines += ["", *compare(forms)]
    logs = args.data.resolve().parent / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / f"form4_{datetime.now():%Y%m%d-%H%M%S}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    print(f"Log written to: {path}")
    return 0 if forms else 1


if __name__ == "__main__":
    sys.exit(main())

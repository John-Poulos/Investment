"""The refresh report, written step by step (D-SEC-35).

The steps after the SEC part return their report text. `RunLog` appends each text, notes an
outcome per step, and rewrites the log file and the `refresh_run` row at once, so a run that
dies still shows how far it came. The final status is set after the last step.

Outcomes: `error` = the step, or one company in it, hit an internal error (its lines say
"error — "); `incomplete` = a source failed or a budget stopped it; else `ok`. Only an
`error` turns an ok run into `partial`: one feed that is down is normal.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

from engine.refresh import RunReport, finish_run, format_report, store_progress

_ERROR = re.compile(r"\berror — |^seasonal mining failed: ")
_INCOMPLETE = re.compile(r"^\s+(?:\S+: (?:failed|throttled|budget)\b|failed: |stopped early: )")


def outcome(text: str) -> tuple[str, str]:
    """(outcome, first line that decided it)."""
    lines = text.splitlines()
    for name, rx in (("error", _ERROR), ("incomplete", _INCOMPLETE)):
        hit = next((x.strip() for x in lines if rx.search(x)), None)
        if hit:
            return name, hit
    return "ok", ""


def title(text: str) -> str:
    first = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return re.split(r": | \(|:$", first, maxsplit=1)[0]


class RunLog:
    """Collects step texts; `log += text` records one step."""

    def __init__(self, engine: sqlite3.Connection, report: RunReport, path: Path) -> None:
        self.engine, self.report, self.path = engine, report, path
        self.parts: list[str] = []
        self.unwritten = ""  # why the log file is behind, if the last write failed
        self._write()

    def __iadd__(self, text: str) -> RunLog:
        if text.strip():
            self.parts.append(text)
            what, line = outcome(text)
            step = {"step": title(text), "outcome": what}
            self.report.steps.append(step | ({"line": line} if line else {}))
            store_progress(self.engine, self.report)
            self._write()
        return self

    def crashed(self, exc: Exception) -> None:
        """A step raised: the steps after it did not run."""
        if self.engine.in_transaction:
            self.engine.execute("ROLLBACK")
        after = self.report.steps[-1]["step"] if self.report.steps else "the SEC part"
        self += f"\nRefresh steps: error — {type(exc).__name__}: {exc}; stopped after {after}\n"
        self.report.status = "failed"
        self.report.error = f"stopped after {after}: {type(exc).__name__}: {exc}"

    def finish(self, now: datetime) -> None:
        if self.report.status == "ok" and any(s["outcome"] == "error" for s in self.report.steps):
            self.report.status = "partial"
        finish_run(self.engine, self.report, now)
        self._write()

    def text(self) -> str:
        return format_report(self.report) + "".join(self.parts) + self.summary()

    def summary(self) -> str:
        steps = self.report.steps
        if not steps:
            return ""
        bad = [s for s in steps if s["outcome"] != "ok"]
        out = ["", f"Steps after the SEC part: {len(steps)}, {len(steps) - len(bad)} ok"]
        out += [f"  {s['step']}: {s['outcome']} — {s['line']}" for s in bad]
        return "\n".join(out) + "\n"

    def _write(self) -> None:
        """A log file that is locked or cannot be written must not stop the steps or the
        backup: the row in `refresh_run` is stored anyway and the next step writes again."""
        try:
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(self.text(), encoding="utf-8")
            self.unwritten = ""
        except OSError as e:
            self.unwritten = f"{type(e).__name__}: {e}"

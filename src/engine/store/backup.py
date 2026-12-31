"""Daily backup of engine.db (D-STO-41): the owner's decisions and the estimate history cannot
be downloaded again. corpus.db is not backed up: it can be rebuilt from SEC.

`backup_engine` copies the open database with SQLite's online backup, so it is consistent
while the app is running, to `engine-YYYYMMDD.db.partial`, checks the copy, and only then
renames it to `engine-YYYYMMDD.db` (one per local day; a later run the same day replaces it).
Rotation runs only after a good copy and deletes only files whose whole name matches that
pattern. A failure is returned with its reason; it never raises.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from engine.store.db import current_version

KEEP_DAYS = 7
MARGIN = 100 * 1024 * 1024  # free space to leave after the copy
_BACKUP_RE = re.compile(r"engine-(\d{8})\.db")
_PARTIAL_RE = re.compile(r"engine-\d{8}\.db\.partial(-journal|-wal|-shm)?")


@dataclass
class BackupResult:
    ok: bool
    path: Path | None = None
    size: int = 0
    detail: str = ""
    removed: list[str] = field(default_factory=list)
    kept: int = 0

    def lines(self) -> list[str]:
        if not self.ok:
            return [f"Backup of engine.db: error — {self.detail}"]
        out = [f"Backup of engine.db: {self.path} ({self.size / 1e6:,.1f} MB, checked); "
               f"{self.kept} daily copies kept"]  # fmt: skip
        if self.removed:
            out.append(f"  removed: {', '.join(self.removed)}")
        return out


def settings(config: Path, default: Path) -> tuple[Path, int, str]:
    """(folder, copies to keep, note) from `[backup]` in watchlist.toml. A bad value falls
    back to the default and says so; it never stops the refresh."""
    try:
        with config.open("rb") as fh:
            raw = tomllib.load(fh).get("backup", {})
        folder, keep = raw.get("folder") or str(default), raw.get("keep_days", KEEP_DAYS)
        if not isinstance(folder, str) or type(keep) is not int or keep < 1:
            raise ValueError("folder must be text and keep_days a whole number of at least 1")
    except (OSError, ValueError, AttributeError) as e:
        return default, KEEP_DAYS, f"[backup] settings not used: {e}"
    return Path(folder), keep, ""


def _dated(folder: Path) -> list[Path]:
    """This module's own finished copies, newest first."""
    found = [p for p in folder.iterdir() if _BACKUP_RE.fullmatch(p.name) and p.is_file()]
    return sorted(found, key=lambda p: p.name, reverse=True)


def _check(path: Path, version: int) -> None:
    conn = sqlite3.connect(path, autocommit=True)
    try:
        # the copy inherits WAL mode; one plain file is easier to move and restore
        conn.execute("PRAGMA journal_mode=DELETE")
        found = [r[0] for r in conn.execute("PRAGMA quick_check(5)")]
        if found != ["ok"]:
            raise RuntimeError(f"the copy failed quick_check: {'; '.join(map(str, found))}")
        if current_version(conn) != version:
            raise RuntimeError("the copy has another schema version than the database")
    finally:
        conn.close()


def backup_engine(
    engine: sqlite3.Connection, folder: Path, day: date, keep: int = KEEP_DAYS
) -> BackupResult:
    """Copy engine.db to `folder`. The caller holds the refresh lock."""
    final = folder / f"engine-{day:%Y%m%d}.db"
    partial = folder / f"{final.name}.partial"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for p in folder.iterdir():  # leftovers of a copy cut off by a shutdown
            if _PARTIAL_RE.fullmatch(p.name) and p.is_file():
                p.unlink()
        pages, size = (engine.execute(f"PRAGMA {p}").fetchone()[0]
                       for p in ("page_count", "page_size"))  # fmt: skip
        need, free = pages * size + MARGIN, shutil.disk_usage(folder).free
        if free < need:
            room = f"{free / 1e6:,.0f} MB free, {need / 1e6:,.0f} MB needed"
            return BackupResult(False, detail=f"not enough free space in {folder}: {room}")
        target = sqlite3.connect(partial, autocommit=True)
        try:
            engine.backup(target)
        finally:
            target.close()
        _check(partial, current_version(engine))
        partial.replace(final)
    except Exception as e:  # reported; the refresh goes on
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        return BackupResult(False, detail=f"{type(e).__name__}: {e}")
    out = BackupResult(True, final, final.stat().st_size, "ok")
    try:
        copies = _dated(folder)
        for old in copies[keep:]:
            if old != final:
                old.unlink()
                out.removed.append(old.name)
        out.kept = len(copies) - len(out.removed)
    except OSError as e:
        out.removed.append(f"(rotation stopped: {e})")
    return out

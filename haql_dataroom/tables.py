"""Table loading and dataroom discovery.

Reads any of the dataroom's CSV exports into the same :class:`~haql_qc.loader.Row`
shape the foundation package uses, so the foundation QC rules run unchanged
over the production file and the dataroom rules can point at any other file
with the same traceability (``source_row`` is a real line number).

Discovery is role-based: given a directory, the tool looks for a file per role
by filename hint, and falls back to letting the user name the files explicitly.
Nothing outside the dataroom directory is read.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from haql_qc.loader import (
    MAX_CELL_BYTES,
    MAX_ROWS,
    LoadError,
    Row,
    is_null,
    normalise_date,
    parse_number,
)

from .columnmap import SPECS, ColumnMap, map_columns
from .domain.las import LasError, LasHeader, find_las_files, parse_las

FILENAME_HINTS: dict[str, tuple[str, ...]] = {
    "production": ("production", "prod", "monthlyprod", "sales"),
    "wells": ("well", "wellmaster", "wellheader", "master"),
    "rrc": ("rrc", "regulatory", "statedata", "railroad", "leaseprod"),
    "revenue": ("revenue", "owner", "royalty", "statement", "disbursement"),
    "tax": ("tax", "severance", "taxable"),
    "reserve": ("reserve", "eur", "pdp", "booking"),
}


@dataclass
class Table:
    """A loaded CSV: rows plus the role-to-column map decided from its header."""

    name: str
    path: Path | None
    columns: list[str]
    rows: list[Row]
    map: ColumnMap
    truncated: bool = False

    def col(self, role: str) -> str | None:
        return self.map.col(role)

    def num(self, row: Row, role: str) -> float | None:
        column = self.map.col(role)
        return row.num(column) if column else None

    def text(self, row: Row, role: str) -> str | None:
        column = self.map.col(role)
        return row.text(column) if column else None

    def keys(self, role: str) -> set[str]:
        """Distinct non-empty values of a role's column, normalised as text."""
        column = self.map.col(role)
        if not column:
            return set()
        out: set[str] = set()
        for r in self.rows:
            v = r.text(column)
            if v is not None and str(v).strip():
                out.add(str(v).strip())
        return out

    @staticmethod
    def empty(name: str) -> Table:
        return Table(name=name, path=None, columns=[], rows=[], map=ColumnMap())


TEXT_ROLES = frozenset({
    "well_id", "api", "date", "operator", "status", "well_name", "county",
    "district", "field", "spud_date", "completion_date", "owner", "category",
    "lease_no",
})
"""Mapped roles whose values are never numbers. Skipping the numeric parser on
these columns removes the double exception a month/API/name string would raise
on every row, which is the bulk of the read cost on a production-heavy file."""


def _clip_cell(text: str) -> str:
    """Truncate an oversized cell to the byte ceiling.

    Only called for cells long enough that the UTF-8 encode is worth doing; the
    hot path stays in the caller as a plain length check.
    """
    if len(text.encode("utf-8", "replace")) > MAX_CELL_BYTES:
        return text[:MAX_CELL_BYTES]
    return text


@lru_cache(maxsize=1 << 14)
def _norm_date(text: str) -> str | None:
    """Memoised :func:`haql_qc.loader.normalise_date`.

    A monthly production file reuses a handful of date strings across tens of
    thousands of rows and the foundation parser is not cheap.
    """
    return normalise_date(text)


def _fast_number(cell: str) -> float | None:
    """Cheap pre-parse of a cell the caller already knows looks numeric.

    Handles a plain float and comma thousands separators; anything else (unit
    suffixes, stray spaces) is re-parsed with the foundation parser in a second
    pass, so the expensive path only runs on the handful of genuinely formatted
    values rather than on every text cell.
    """
    try:
        parsed = float(cell)
    except ValueError:
        if "," not in cell:
            return None
        try:
            parsed = float(cell.replace(",", ""))
        except ValueError:
            return None
    return parsed if parsed == parsed else None


def load_table(path: Path | str, name: str) -> Table:
    """Load one dataroom CSV into a :class:`Table`.

    Every column is run through the foundation numeric parser; the parsed value
    is kept only when the cell was numeric, and the raw string is always kept so
    findings can echo what the seller actually wrote. Rows past
    :data:`~haql_qc.loader.MAX_ROWS` are dropped and the table is flagged
    ``truncated`` rather than silently finishing early.
    """
    p = Path(path)
    if not p.is_file():
        raise LoadError(f"not a regular file: {p}")
    spec = SPECS.get(name, {})
    rows: list[Row] = []
    truncated = False

    with open(p, newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise LoadError(f"empty file, no header: {p}") from None
        columns = [c.strip() for c in header]
        cmap = map_columns(columns, spec) if spec else ColumnMap(columns=list(columns))
        well_col = cmap.col("well_id")
        date_col = cmap.col("date")
        text_columns = {cmap.col(r) for r in TEXT_ROLES if cmap.col(r)}
        well_idx = columns.index(well_col) if well_col in columns else -1
        date_idx = columns.index(date_col) if date_col in columns else -1

        col_nonempty: dict[str, int] = {c: 0 for c in columns}
        col_parsed: dict[str, int] = {c: 0 for c in columns}

        for line, cells_in in enumerate(reader, start=2):
            if len(rows) >= MAX_ROWS:
                truncated = True
                break
            cleaned: dict[str, str] = {}
            values: dict[str, float | None] = {}
            for k, v in zip(columns, cells_in):
                if type(v) is not str:
                    v = "" if v is None else str(v)
                elif len(v) > 262_144:
                    v = _clip_cell(v)
                cleaned[k] = v
                if not v or k in text_columns:
                    continue
                first = v[0]
                if first.isdigit() or first in "+-.":
                    col_nonempty[k] += 1
                    fast = _fast_number(v)
                    if fast is not None:
                        values[k] = fast
                        col_parsed[k] += 1
                elif not is_null(v):
                    col_nonempty[k] += 1
            well = ((cleaned.get(well_col or "") or "").strip() or None
                    if well_idx >= 0 else None)
            date = (_norm_date(cleaned.get(date_col or "", ""))
                    if date_idx >= 0 else None)
            rows.append(
                Row(line=line, raw=cleaned, well_id=well, date=date, values=values)
            )

    # Columns that parse as numbers are re-scanned for formatted-but-numeric
    # cells a plain float() could not read (unit suffixes, stray spaces); text
    # columns are left with ``None`` values, which is what the foundation's
    # numeric profiling expects. A column is numeric when most of its non-empty
    # cells parsed, or when too few samples exist to prove otherwise.
    numeric_columns: set[str] = set()
    for col in columns:
        nonempty = col_nonempty.get(col, 0)
        if nonempty == 0:
            continue
        if nonempty < 5 or col_parsed.get(col, 0) / nonempty >= 0.8:
            numeric_columns.add(col)
    for r in rows:
        for col in numeric_columns:
            if col in r.values and r.values[col] is not None:
                continue
            cell = r.raw.get(col)
            if not cell or is_null(cell):
                continue
            parsed = parse_number(cell)
            if parsed is not None:
                r.values[col] = parsed
            else:
                r.invalid_numeric.add(col)

    return Table(
        name=name,
        path=p,
        columns=columns,
        rows=rows,
        map=cmap,
        truncated=truncated,
    )


@dataclass
class Dataroom:
    """The discovered files of one dataroom plus its logs and config."""

    root: Path
    tables: dict[str, Table] = field(default_factory=dict)
    logs: list[LasHeader] = field(default_factory=list)
    log_errors: list[tuple[str, str]] = field(default_factory=list)
    config: dict = field(default_factory=dict)

    def table(self, name: str) -> Table:
        return self.tables.get(name) or Table.empty(name)

    def has(self, name: str) -> bool:
        t = self.tables.get(name)
        return bool(t and t.rows)


def _match_role(filename: str) -> str | None:
    fold = filename.lower()
    if fold.endswith(".las"):
        return None
    best: tuple[int, str] | None = None
    for role, hints in FILENAME_HINTS.items():
        for i, hint in enumerate(hints):
            if hint in fold:
                score = len(hint) - i
                if best is None or score > best[0]:
                    best = (score, role)
    return best[1] if best else None


def discover_dataroom(
    root: Path | str,
    overrides: dict[str, str] | None = None,
    max_logs: int = 5000,
) -> Dataroom:
    """Find and load the dataroom's files under ``root``.

    ``overrides`` maps a role to an explicit path, bypassing filename guessing
    for any file the seller named unhelpfully. Logs are parsed header-only; a
    corrupt log is recorded in ``log_errors`` and does not abort the run.
    """
    base = Path(root)
    if not base.exists():
        raise LoadError(f"dataroom not found: {base}")

    dr = Dataroom(root=base)
    overrides = overrides or {}

    chosen: dict[str, Path] = {}
    if base.is_dir():
        for entry in sorted(base.iterdir()):
            if not entry.is_file() or entry.suffix.lower() == ".las":
                continue
            role = _match_role(entry.name)
            if role and role not in chosen:
                chosen[role] = entry
    for role, ov in overrides.items():
        chosen[role] = Path(ov)

    for role, path in chosen.items():
        dr.tables[role] = load_table(path, role)

    if base.is_dir():
        for las_path in find_las_files(base, max_files=max_logs):
            try:
                dr.logs.append(parse_las(las_path))
            except LasError as exc:
                dr.log_errors.append((las_path.name, str(exc)))

    if base.is_dir():
        for candidate in ("dataroom.json", "config.json"):
            cpath = base / candidate
            if cpath.is_file():
                try:
                    dr.config = json.loads(
                        cpath.read_text(encoding="utf-8", errors="replace")
                    )
                except (ValueError, OSError):
                    dr.config = {}
                break

    return dr

"""Dataroom cross-check rule engine.

Two layers run over a dataroom:

1. **Foundation layer** — :func:`haql_qc.rules.run_all` over the production
   file (structural, numeric, unit and ceiling checks). A row whose oil volume
   does not parse is not fit to be compared against the RRC report.
2. **Dataroom layer** — the rules below. Each one reconciles *two* sources
   inside the seller's package: production against the well master, internal
   volumes against the RRC-reported lease volumes, the severed-tax line against
   production, the revenue statement against the interests, and the LAS header
   against the well identity.

A rule NEVER edits data; it reports. Every finding carries the 1-indexed source
line of the file it came from, so any number in the report can be found by hand.

Rule IDs are permanent and never renumbered: audit logs citing them are already
in other people's hands.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

from haql_qc.schema import Issue, Severity

from .domain.api import api_shape_problem, parse_api
from .domain.decline import fit_exponential, project_remaining
from .domain.interests import check_interests
from .tables import Dataroom, Table

DEFAULT_OIL_TOLERANCE = 0.05
DEFAULT_GAS_TOLERANCE = 0.05
DEFAULT_TAX_TOLERANCE = 0.05
ABANDONED_STATUS_TOKENS = (
    "plug",
    "abandon",
    "orphan",
    "shut in",
    "shutin",
    "inactive",
    "dry hole",
    "dryhole",
)
"""Status substrings that mean a well should not be booking fresh production.

These are matched as substrings so ``Plugged`` and ``Abandoned`` are caught,
not only the exact words.
"""

ABANDONED_STATUS_WORDS = ("ta", "pta")
"""Short status codes matched as whole words only: ``TA`` is temporarily
abandoned, but the letters ``ta`` also sit inside ordinary words."""

DECLINE_OPTIMISM_FACTOR = 1.5
"""A claimed EUR above this multiple of the fitted-basis projection is flagged."""

ECON_FRACTION = 0.05
"""Abort rate as a fraction of the fitted initial rate, for the projection."""


@dataclass
class DataroomConfig:
    """Tolerances and optional economics pulled from the deal config."""

    oil_tolerance: float = DEFAULT_OIL_TOLERANCE
    gas_tolerance: float = DEFAULT_GAS_TOLERANCE
    tax_tolerance: float = DEFAULT_TAX_TOLERANCE
    decline_optimism_factor: float = DECLINE_OPTIMISM_FACTOR
    oil_price: float | None = None
    gas_price: float | None = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict | None) -> DataroomConfig:
        data = data or {}
        return cls(
            oil_tolerance=float(data.get("oil_tolerance", DEFAULT_OIL_TOLERANCE)),
            gas_tolerance=float(data.get("gas_tolerance", DEFAULT_GAS_TOLERANCE)),
            tax_tolerance=float(data.get("tax_tolerance", DEFAULT_TAX_TOLERANCE)),
            decline_optimism_factor=float(
                data.get("decline_optimism_factor", DECLINE_OPTIMISM_FACTOR)
            ),
            oil_price=data.get("oil_price"),
            gas_price=data.get("gas_price"),
            raw=dict(data),
        )


@dataclass
class View:
    """Precomputed indexes over a :class:`Dataroom`, built once per run."""

    dr: Dataroom
    config: DataroomConfig
    well_index: dict[str, list] = field(default_factory=dict)
    well_rows: list = field(default_factory=list)
    well_api: dict[str, str] = field(default_factory=dict)
    prod_index: dict[str, list] = field(default_factory=dict)
    prod_by_well: dict[str, list] = field(default_factory=dict)

    def table(self, name: str) -> Table:
        return self.dr.table(name)


@lru_cache(maxsize=1 << 14)
def _norm(value: object) -> str:
    return str(value).strip().upper()


@lru_cache(maxsize=1 << 14)
def _month(iso: str | None) -> str | None:
    if not iso or len(iso) < 7:
        return None
    return iso[:7]


_KEYS_SENTINEL = "_haql_dr_keys"


def _row_keys(table: Table, row) -> set[str]:
    """Every well identity a row can be matched on: API-prefix and text id.

    The keys are pure in ``(table, row)`` and every rule asks for them, so the
    result is memoised *on the row's own dict* (one tuple entry, not a new dict
    per row) rather than recomputed. Re-deriving the identifiers a dozen times
    each is what made a several-hundred-thousand-row dataroom crawl.
    """
    bucket = row.clean.get(_KEYS_SENTINEL)
    if bucket is not None and bucket[0] is table:
        return bucket[1]

    keys: set[str] = set()
    api_col = table.col("api")
    if api_col:
        parsed = parse_api(row.text(api_col))
        if parsed is not None:
            keys.add("API:" + parsed.well_key)
    for role in ("well_id", "well_name"):
        col = table.col(role)
        if col:
            raw = row.text(col)
            if raw and str(raw).strip():
                keys.add("ID:" + _norm(raw))
    row.clean[_KEYS_SENTINEL] = (table, keys)
    return keys


def _primary_key(table: Table, row) -> str | None:
    keys = _row_keys(table, row)
    if not keys:
        return None
    for k in sorted(keys):
        if k.startswith("API:"):
            return k
    return sorted(keys)[0]


def _display(row) -> str:
    return str(row.well_id) if row.well_id else f"line {row.line}"


def build_view(dr: Dataroom, config: DataroomConfig) -> View:
    """Build the well and production indexes the rules share."""
    view = View(dr=dr, config=config)
    wells = dr.table("wells")
    view.well_rows = list(wells.rows)
    for r in wells.rows:
        for k in _row_keys(wells, r):
            view.well_index.setdefault(k, []).append(r)
            view.well_api.setdefault(k, str(r.well_id or ""))

    prod = dr.table("production")
    for r in prod.rows:
        keys = _row_keys(prod, r)
        for k in keys:
            view.prod_index.setdefault(k, []).append(r)
        pk = _primary_key(prod, r)
        if pk:
            view.prod_by_well.setdefault(pk, []).append(r)
    return view


DR_RULES: dict[str, Callable[[View], list[Issue]]] = {}
DR_RULE_META: dict[str, dict] = {}


def dr_rule(rule_id: str, *, description: str, default_severity: Severity,
            requires: tuple[str, ...] = ()):
    def wrap(fn: Callable[[View], list[Issue]]) -> Callable[[View], list[Issue]]:
        DR_RULES[rule_id] = fn
        DR_RULE_META[rule_id] = {
            "description": description,
            "default_severity": default_severity.value,
            "requires": list(requires),
        }
        return fn

    return wrap


def _issue(rule_id: str, severity: Severity, message: str, *, well_id=None,
           date=None, source_row=0, column=None, observed=None, expected=None,
           suggestion=None, context=None) -> Issue:
    return Issue(
        rule_id=rule_id,
        well_id=well_id,
        date=date,
        severity=severity,
        message=message,
        source_row=source_row,
        column=column,
        observed=observed,
        expected=expected,
        suggestion=suggestion,
        context=context or {},
    )


@dr_rule(
    "DR001_ORPHAN_PRODUCTION",
    description="production well is absent from the well master",
    default_severity=Severity.HIGH,
    requires=("production", "wells"),
)
def dr001_orphan_production(view: View) -> list[Issue]:
    prod = view.table("production")
    out: list[Issue] = []
    for r in prod.rows:
        keys = _row_keys(prod, r)
        if not keys:
            continue
        if not any(k in view.well_index for k in keys):
            out.append(_issue(
                "DR001_ORPHAN_PRODUCTION", Severity.HIGH,
                f"production well {_display(r)!r} has no record in the well master",
                well_id=r.well_id, date=r.date, source_row=r.line,
                expected="every producing well appears in the well master",
                suggestion="confirm the well identifier, or add the missing "
                           "well to the seller's well master",
            ))
    return out


@dr_rule(
    "DR002_BARREN_WELL",
    description="well master well has no production history in the dataroom",
    default_severity=Severity.MEDIUM,
    requires=("production", "wells"),
)
def dr002_barren_well(view: View) -> list[Issue]:
    wells = view.table("wells")
    out: list[Issue] = []
    for r in wells.rows:
        keys = _row_keys(wells, r)
        if not keys:
            continue
        if not any(k in view.prod_index for k in keys):
            status = ""
            col = wells.col("status")
            if col:
                status = (r.text(col) or "").strip()
            out.append(_issue(
                "DR002_BARREN_WELL", Severity.MEDIUM,
                f"well {_display(r)!r} has no production record "
                f"(status {status or 'n/a'})",
                well_id=r.well_id, source_row=r.line,
                expected="a well in the master has a production history or a "
                         "non-producing status",
                suggestion="confirm whether the well is uneconomic, not yet "
                           "online, or missing history from the export",
                context={"status": status},
            ))
    return out


@dr_rule(
    "DR003_RRC_VARIANCE",
    description="internal production disagrees with the RRC-reported lease volume",
    default_severity=Severity.HIGH,
    requires=("production", "rrc"),
)
def dr003_rrc_variance(view: View) -> list[Issue]:
    prod = view.table("production")
    rrc = view.table("rrc")
    out: list[Issue] = []
    if not prod.col("lease_no") or not rrc.col("lease_no"):
        return out

    def agg(table: Table, role: str) -> dict[tuple[str, str], float]:
        acc: dict[tuple[str, str], float] = defaultdict(float)
        lease_col = table.col("lease_no")
        value_col = table.col(role)
        if not lease_col or not value_col:
            return acc
        for r in table.rows:
            lease = r.text(lease_col)
            month = _month(r.date)
            value = r.num(value_col)
            if lease and month and value is not None:
                acc[(_norm(lease), month)] += value
        return acc

    for resource, tolerance in (
        ("oil", view.config.oil_tolerance),
        ("gas", view.config.gas_tolerance),
    ):
        left = agg(prod, resource)
        right = agg(rrc, resource)
        for key, internal in left.items():
            reported = right.get(key)
            if reported is None:
                continue
            base = max(abs(internal), abs(reported), 1.0)
            diff = abs(internal - reported) / base
            if diff > tolerance:
                lease, month = key
                out.append(_issue(
                    "DR003_RRC_VARIANCE", Severity.HIGH,
                    f"{resource} for lease {lease} in {month} differs from the "
                    f"RRC report by {diff:.1%} "
                    f"(internal {internal:,.1f} vs RRC {reported:,.1f})",
                    well_id=lease, date=f"{month}-01",
                    observed=round(internal, 3),
                    expected=f"within {tolerance:.0%} of RRC {reported:,.1f}",
                    suggestion="reconcile the internal sales volumes against "
                               "the RRC production report before relying on "
                               "the decline",
                    context={"resource": resource, "resource_units": resource},
                ))
    return out


@dr_rule(
    "DR004_INTEREST_IDENTITY",
    description="WI / NRI / royalty line violates the revenue-interest identity",
    default_severity=Severity.HIGH,
    requires=("wells",),
)
def dr004_interest_identity(view: View) -> list[Issue]:
    out: list[Issue] = []
    for name in ("wells", "revenue"):
        table = view.table(name)
        if not table.rows or not table.col("wi"):
            continue
        # Only tables that carry at least one of the companion columns are in
        # scope; a lone WI column cannot be tested against anything.
        if not (table.col("nri") or table.col("royalty")):
            continue
        for r in table.rows:
            wi = table.text(r, "wi")
            nri = table.text(r, "nri")
            royalty = table.text(r, "royalty")
            if wi is None and nri is None and royalty is None:
                continue
            if wi is None and nri is None:
                continue
            check = check_interests(wi, nri, royalty)
            if check.ok:
                continue
            out.append(_issue(
                "DR004_INTEREST_IDENTITY", Severity.HIGH,
                f"{name} interest line violates the WI/NRI identity: "
                + "; ".join(check.problems),
                well_id=r.well_id, date=r.date, source_row=r.line,
                column=table.col("nri"),
                observed={"wi": check.wi, "nri": check.nri,
                          "royalty": check.royalty},
                expected="NRI = WI x (1 - royalty), 0 < NRI <= WI <= 1",
                suggestion="re-check the division orders; a wrong NRI changes "
                           "the value of the deal directly",
                context={"table": name},
            ))
    return out


@dr_rule(
    "DR005_MALFORMED_API",
    description="well identifier is not a well-formed Texas API number",
    default_severity=Severity.MEDIUM,
)
def dr005_malformed_api(view: View) -> list[Issue]:
    out: list[Issue] = []
    for name in ("wells", "production"):
        table = view.table(name)
        col = table.col("api")
        if not table.rows or not col:
            continue
        for r in table.rows:
            raw = r.text(col)
            if raw is None or not str(raw).strip():
                continue
            problem = api_shape_problem(raw)
            if problem is None:
                continue
            out.append(_issue(
                "DR005_MALFORMED_API", Severity.MEDIUM,
                f"{name} API number {str(raw).strip()!r} is malformed: {problem}",
                well_id=r.well_id, date=r.date, source_row=r.line, column=col,
                observed=str(raw).strip(),
                expected="SS-CCC-WWWWW with SS=42, CCC=001-507",
                suggestion="repair the API number; it is the key the RRC and "
                           "the logs are filed under",
                context={"table": name},
            ))
    return out


@dr_rule(
    "DR006_DUPLICATE_WELL",
    description="the same well appears twice in the master with conflicting data",
    default_severity=Severity.HIGH,
    requires=("wells",),
)
def dr006_duplicate_well(view: View) -> list[Issue]:
    wells = view.table("wells")
    out: list[Issue] = []
    by_key: dict[str, list] = defaultdict(list)
    for r in wells.rows:
        key = _primary_key(wells, r)
        if key:
            by_key[key].append(r)
    for key, rows in by_key.items():
        if len(rows) < 2:
            continue
        # Compare the attributes the deal depends on.
        for role in ("operator", "status", "county", "completion_date"):
            col = wells.col(role)
            if not col:
                continue
            values = {(r.text(col) or "").strip() for r in rows}
            values.discard("")
            if len(values) > 1:
                out.append(_issue(
                    "DR006_DUPLICATE_WELL", Severity.HIGH,
                    f"well {key.split(':', 1)[-1]} appears {len(rows)} times "
                    f"in the well master with conflicting {role}: "
                    + ", ".join(sorted(values)),
                    well_id=rows[0].well_id, source_row=rows[0].line,
                    column=col, observed=sorted(values),
                    expected=f"one {role} per well",
                    suggestion="de-duplicate the well master; conflicting "
                               "attributes mean one row is stale",
                    context={"well_key": key, "lines": [r.line for r in rows]},
                ))
    return out


@dr_rule(
    "DR007_PRODUCTION_WHILE_ABANDONED",
    description="a plugged or inactive well still reports production",
    default_severity=Severity.HIGH,
    requires=("production", "wells"),
)
def dr007_production_while_abandoned(view: View) -> list[Issue]:
    wells = view.table("wells")
    prod = view.table("production")
    out: list[Issue] = []
    status_col = wells.col("status")
    if not status_col:
        return out
    status_of: dict[str, str] = {}
    for r in wells.rows:
        status = (r.text(status_col) or "").strip()
        folded = status.lower()
        inactive = any(tok in folded for tok in ABANDONED_STATUS_TOKENS) or any(
            re.search(rf"\b{re.escape(tok)}\b", folded)
            for tok in ABANDONED_STATUS_WORDS
        )
        if inactive:
            for k in _row_keys(wells, r):
                status_of[k] = status
    for r in prod.rows:
        keys = _row_keys(prod, r)
        hit = next((k for k in keys if k in status_of), None)
        if hit is None:
            continue
        volume = sum(
            v for v in (prod.num(r, role) for role in ("oil", "gas", "water"))
            if v is not None
        )
        if volume > 0:
            out.append(_issue(
                "DR007_PRODUCTION_WHILE_ABANDONED", Severity.HIGH,
                f"well {_display(r)!r} reports {volume:,.1f} of volume in "
                f"{r.date or 'an undated month'} while the master status is "
                f"{status_of[hit]!r}",
                well_id=r.well_id, date=r.date, source_row=r.line,
                observed=volume,
                expected="no production for a plugged/inactive well",
                suggestion="reconcile the well status against the production "
                           "history; either the status or the volumes are wrong",
                context={"status": status_of[hit]},
            ))
    return out


@dr_rule(
    "DR008_SHUTIN_CONTRADICTION",
    description="days-on and reported volume contradict each other",
    default_severity=Severity.MEDIUM,
    requires=("production",),
)
def dr008_shutin_contradiction(view: View) -> list[Issue]:
    prod = view.table("production")
    out: list[Issue] = []
    if not prod.col("days_on"):
        return out
    for r in prod.rows:
        days = prod.num(r, "days_on")
        if days is None:
            continue
        volume = sum(
            v for v in (prod.num(r, role) for role in ("oil", "gas", "water"))
            if v is not None
        )
        if days == 0 and volume > 0:
            out.append(_issue(
                "DR008_SHUTIN_CONTRADICTION", Severity.MEDIUM,
                f"0 producing days but {volume:,.1f} of volume reported",
                well_id=r.well_id, date=r.date, source_row=r.line,
                column=prod.col("days_on"), observed=days,
                expected="zero volume when there are no producing days",
                suggestion="check the days-on/volume pairing in the export",
            ))
        elif days is not None and (days < 0 or days > 31):
            out.append(_issue(
                "DR008_SHUTIN_CONTRADICTION", Severity.MEDIUM,
                f"{days:g} producing days is not in 0-31",
                well_id=r.well_id, date=r.date, source_row=r.line,
                column=prod.col("days_on"), observed=days,
                expected="0 <= days_on <= 31",
                suggestion="clamp or repair the producing-days field",
            ))
    return out


@dr_rule(
    "DR009_PRODUCING_BEFORE_DRILL",
    description="production is dated before the well was completed",
    default_severity=Severity.HIGH,
    requires=("production", "wells"),
)
def dr009_producing_before_drill(view: View) -> list[Issue]:
    wells = view.table("wells")
    prod = view.table("production")
    out: list[Issue] = []
    date_col = next(
        (wells.col(r) for r in ("completion_date", "spud_date") if wells.col(r)),
        None,
    )
    if date_col is None:
        return out
    start_of: dict[str, str] = {}
    for r in wells.rows:
        first = (r.text(date_col) or "").strip()[:10]
        if not first:
            continue
        for k in _row_keys(wells, r):
            prior = start_of.get(k)
            if prior is None or first < prior:
                start_of[k] = first
    for r in prod.rows:
        if not r.date:
            continue
        for k in _row_keys(prod, r):
            start = start_of.get(k)
            if start and r.date[:10] < start:
                out.append(_issue(
                    "DR009_PRODUCING_BEFORE_DRILL", Severity.HIGH,
                    f"production dated {r.date} predates the well's "
                    f"{date_col} of {start}",
                    well_id=r.well_id, date=r.date, source_row=r.line,
                    column=date_col, observed=r.date, expected=f">= {first}",
                    suggestion="confirm the completion date or the production "
                               "dates; a well cannot produce before it exists",
                    context={"well_start": first},
                ))
                break
    return out


@dr_rule(
    "DR010_LAS_UNMATCHED",
    description="LAS log header identity is absent from the well master",
    default_severity=Severity.MEDIUM,
    requires=("wells",),
)
def dr010_las_unmatched(view: View) -> list[Issue]:
    out: list[Issue] = []
    if not view.dr.logs:
        return out
    for i, header in enumerate(view.dr.logs, start=1):
        keys: set[str] = set()
        parsed = parse_api(header.identifier) or parse_api(header.api)
        if parsed is not None:
            keys.add("API:" + parsed.well_key)
        if header.well_name:
            keys.add("ID:" + _norm(header.well_name))
        if not keys:
            out.append(_issue(
                "DR010_LAS_UNMATCHED", Severity.MEDIUM,
                f"LAS {header.path.name} carries no usable well identity",
                source_row=i,
                observed={"uwi": header.uwi, "api": header.api,
                          "well": header.well_name},
                expected="a UWI/API or well name in the ~W section",
                suggestion="the log cannot be tied to a well; request a "
                           "re-export with the header populated",
                context={"file": header.path.name},
            ))
            continue
        if not any(k in view.well_index for k in keys):
            identity = header.identifier or header.well_name
            out.append(_issue(
                "DR010_LAS_UNMATCHED", Severity.MEDIUM,
                f"LAS {header.path.name} ties to {identity!r}, "
                "which is not in the well master",
                observed=identity,
                expected="every log's UWI/API resolves to a master well",
                suggestion="confirm whether the log belongs to a well that "
                           "was left out of the package",
                context={"file": header.path.name},
            ))
    return out


@dr_rule(
    "DR011_LAS_HEADER_CONFLICT",
    description="two LAS headers claim one well but disagree on its properties",
    default_severity=Severity.MEDIUM,
    requires=("wells",),
)
def dr011_las_header_conflict(view: View) -> list[Issue]:
    out: list[Issue] = []
    if len(view.dr.logs) < 2:
        return out
    by_key: dict[str, list] = defaultdict(list)
    for header in view.dr.logs:
        parsed = parse_api(header.identifier) or parse_api(header.api)
        if parsed is None:
            continue
        by_key["API:" + parsed.well_key].append(header)
    for key, headers in by_key.items():
        if len(headers) < 2:
            continue
        for attr, label in (("field_name", "field"), ("county", "county")):
            values = {getattr(h, attr).strip() for h in headers}
            values.discard("")
            if len(values) > 1:
                out.append(_issue(
                    "DR011_LAS_HEADER_CONFLICT", Severity.MEDIUM,
                    f"logs for well {key.split(':', 1)[-1]} disagree on {label}: "
                    + ", ".join(sorted(values)),
                    observed=sorted(values),
                    expected=f"one {label} across all logs for the well",
                    suggestion="one of the logs is filed against the wrong "
                               "well; verify the headers",
                    context={"files": [h.path.name for h in headers]},
                ))
    return out


@dr_rule(
    "DR012_REVENUE_UNMATCHED",
    description="revenue statement references a lease or well not in the package",
    default_severity=Severity.MEDIUM,
    requires=("revenue", "wells"),
)
def dr012_revenue_unmatched(view: View) -> list[Issue]:
    rev = view.table("revenue")
    wells = view.table("wells")
    out: list[Issue] = []
    if not rev.rows:
        return out
    master_leases = {_norm(x) for x in wells.keys("lease_no")}
    for r in rev.rows:
        keys = _row_keys(rev, r)
        lease = rev.text(r, "lease_no")
        if keys and any(k in view.well_index for k in keys):
            continue
        if lease and _norm(lease) in master_leases:
            continue
        if not keys and not lease:
            continue
        out.append(_issue(
            "DR012_REVENUE_UNMATCHED", Severity.MEDIUM,
            f"revenue line for {lease or _display(r)!r} matches no well or "
            "lease in the master",
            well_id=r.well_id, date=r.date, source_row=r.line,
            observed={"lease": lease, "well": r.well_id},
            expected="every paying interest resolves to a master well/lease",
            suggestion="confirm the lease number; orphan revenue often means "
                       "an unrecorded interest or a stale export",
        ))
    return out


@dr_rule(
    "DR013_SEVERANCE_BACKCHECK",
    description="severed-taxable volume disagrees with produced volume",
    default_severity=Severity.HIGH,
    requires=("production", "tax"),
)
def dr013_severance_backcheck(view: View) -> list[Issue]:
    prod = view.table("production")
    tax = view.table("tax")
    out: list[Issue] = []

    wanted = [(res, role)
              for res, role in (("oil", "taxable_oil"), ("gas", "taxable_gas"))
              if tax.col(role)]
    if not wanted:
        return out
    resource_roles = {res: res for res, _ in wanted}

    def prod_by_key() -> dict[str, dict[tuple[str, str], float]]:
        accs: dict[str, dict[tuple[str, str], float]] = {
            res: defaultdict(float) for res in resource_roles
        }
        cols = {res: prod.col(res) for res in resource_roles}
        for r in prod.rows:
            month = _month(r.date)
            if month is None:
                continue
            keys = _row_keys(prod, r)
            if not keys:
                continue
            for res, col in cols.items():
                if not col:
                    continue
                value = r.num(col)
                if value is None:
                    continue
                acc = accs[res]
                for k in keys:
                    acc[(k, month)] += value
        return accs

    produced_all = prod_by_key()
    for resource, role in wanted:
        produced = produced_all[resource]
        taxable_col = tax.col(role)
        if not taxable_col:
            continue
        for r in tax.rows:
            month = _month(r.date)
            taxable = r.num(taxable_col)
            if month is None or taxable is None:
                continue
            key = next((k for k in _row_keys(tax, r) if (k, month) in produced),
                       None)
            if key is None:
                continue
            internal = produced[(key, month)]
            base = max(abs(internal), abs(taxable), 1.0)
            diff = abs(internal - taxable) / base
            if diff > view.config.tax_tolerance:
                out.append(_issue(
                    "DR013_SEVERANCE_BACKCHECK", Severity.HIGH,
                    f"taxable {resource} {taxable:,.1f} differs from produced "
                    f"{internal:,.1f} by {diff:.1%} for {month}",
                    well_id=r.well_id, date=r.date, source_row=r.line,
                    column=taxable_col, observed=taxable,
                    expected=f"taxable {resource} within "
                             f"{view.config.tax_tolerance:.0%} of production",
                    suggestion="severance tax is filed on production; a gap "
                               "implies unsevered or unreported volumes",
                    context={"resource": resource, "produced": internal},
                ))
    return out


@dr_rule(
    "DR014_DECLINE_UNSUPPORTED",
    description="a claimed remaining volume is not supported by the history",
    default_severity=Severity.MEDIUM,
    requires=("production", "reserve"),
)
def dr014_decline_unsupported(view: View) -> list[Issue]:
    prod = view.table("production")
    reserve = view.table("reserve")
    out: list[Issue] = []
    if not prod.rows or not reserve.rows or not reserve.col("eur"):
        return out

    series: dict[str, list[tuple[str, float]]] = defaultdict(list)
    oil_col = prod.col("oil")
    for r in prod.rows:
        if r.date is None or not oil_col:
            continue
        value = r.num(oil_col)
        if value is None:
            continue
        for k in _row_keys(prod, r):
            series[k].append((r.date, value))

    for r in reserve.rows:
        eur = reserve.num(r, "eur")
        if eur is None or eur <= 0:
            continue
        keys = _row_keys(reserve, r)
        if not keys:
            continue
        # A well may be keyed by API in the production file and by name in the
        # reserve summary; union every shared key, de-duplicated by (date, rate)
        # so a row matched under two keys is not double-counted.
        points = sorted({
            point
            for k in keys
            for point in series.get(k, [])
        })
        if len(points) < 4:
            continue
        cumulative = sum(v for _, v in points)
        fit = fit_exponential([v for _, v in points])
        if fit is None:
            continue
        projection = project_remaining(fit, max(fit.qi * ECON_FRACTION, 1e-9))
        if projection is None:
            out.append(_issue(
                "DR014_DECLINE_UNSUPPORTED", Severity.MEDIUM,
                f"claimed EUR {eur:,.0f} is quoted for a well whose history "
                "is not declining",
                well_id=r.well_id, source_row=r.line,
                observed=eur, expected="a declining history",
                suggestion="a flat or rising history cannot support a positive "
                           "remaining volume; re-check the reserve claim",
            ))
            continue
        remaining, months = projection
        supported = (cumulative + remaining) * view.config.decline_optimism_factor
        if eur > supported:
            out.append(_issue(
                "DR014_DECLINE_UNSUPPORTED", Severity.MEDIUM,
                f"claimed EUR {eur:,.0f} exceeds the history-supported basis "
                f"{supported:,.0f} (cumulative {cumulative:,.0f} + remaining "
                f"{remaining:,.0f})",
                well_id=r.well_id, source_row=r.line, observed=eur,
                expected=f"<= {supported:,.0f} at "
                         f"{view.config.decline_optimism_factor:g}x the fitted basis",
                suggestion="a claimed EUR this far above the well's own decline "
                           "warrants a look at the type curve assumptions",
                context={"annual_decline": round(fit.annual_effective, 4),
                         "r_squared": round(fit.r_squared, 3),
                         "remaining_months": months},
            ))
    return out


@dr_rule(
    "DR015_REVENUE_VALUE",
    description="revenue statement is internally inconsistent",
    default_severity=Severity.LOW,
    requires=("revenue",),
)
def dr015_revenue_value(view: View) -> list[Issue]:
    rev = view.table("revenue")
    out: list[Issue] = []
    if not rev.rows or not rev.col("net_value"):
        return out
    for r in rev.rows:
        net = rev.num(r, "net_value")
        gross = rev.num(r, "gross_value")
        oil = rev.num(r, "oil")
        gas = rev.num(r, "gas")
        if net is not None and gross is not None and net > gross + 1e-6:
            out.append(_issue(
                "DR015_REVENUE_VALUE", Severity.LOW,
                f"net value {net:,.2f} exceeds gross value {gross:,.2f}",
                well_id=r.well_id, date=r.date, source_row=r.line,
                observed={"net": net, "gross": gross},
                expected="net value <= gross value",
                suggestion="net cannot exceed gross after deductions",
            ))
        volume = sum(v for v in (oil, gas) if v is not None)
        if net is not None and net > 0 and volume == 0:
            out.append(_issue(
                "DR015_REVENUE_VALUE", Severity.LOW,
                "revenue is paid on zero reported volume",
                well_id=r.well_id, date=r.date, source_row=r.line,
                observed=net, expected="revenue implies a volume",
                suggestion="confirm the volume columns are populated",
            ))
    return out


def run_dataroom_rules(view: View) -> list[Issue]:
    """Run every dataroom rule, recording a visible skip when inputs are absent.

    A rule whose required tables are missing does not run, but it is never
    silently omitted: an ``INFO`` finding names the rule and the missing input,
    so an empty report cannot be mistaken for a clean dataroom.
    """
    out: list[Issue] = []
    for rule_id, fn in DR_RULES.items():
        meta = DR_RULE_META[rule_id]
        missing = [t for t in meta["requires"] if not view.table(t).rows]
        if missing:
            out.append(_issue(
                "DR000_REQUIRED_INPUT_MISSING", Severity.INFO,
                f"{rule_id} not run: dataroom is missing "
                + ", ".join(missing),
                expected="the required file(s) present in the dataroom",
                suggestion="add the missing export to the dataroom for this "
                           "check to run",
                context={"rule": rule_id, "missing": missing},
            ))
            continue
        out.extend(fn(view))
    return out

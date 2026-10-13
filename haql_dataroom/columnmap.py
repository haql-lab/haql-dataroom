"""Header-to-role mapping for the files inside a dataroom.

A dataroom is not one schema. The production export, the well master, the RRC
lease report, the revenue statement and the severance-tax line each come out of
a different system with different column names, and the seller renames columns
between deals. Rather than demand a fixed layout, each file's header is scored
against a per-table vocabulary: exact synonyms win, then prefix/substring hints,
and no column is ever claimed by two roles.

Mapping is best-effort and conservative. A role that is not found is simply
absent, and every rule that needed it records a *skip*, so a silent missing
column cannot masquerade as a clean bill of health.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalise(name: str) -> str:
    """Fold a header to a bare lowercase token.

    ``Net Revenue Int.`` becomes ``netrevenint``.
    """
    return _NON_ALNUM.sub("", name.lower())


@dataclass(frozen=True)
class RoleSpec:
    """How to recognise one canonical role in a file header."""

    exact: frozenset[str]
    contains: tuple[str, ...] = ()


@dataclass
class ColumnMap:
    """Chosen column per role for one file, plus unmapped columns."""

    roles: dict[str, str] = field(default_factory=dict)
    columns: list[str] = field(default_factory=list)

    def col(self, role: str) -> str | None:
        return self.roles.get(role)

    def has(self, role: str) -> bool:
        return role in self.roles

    def missing(self, *roles: str) -> list[str]:
        return [r for r in roles if r not in self.roles]


#: Vocabulary per table. ``exact`` are folded-string matches; ``contains`` are
#: folded substrings, tried in order, used only when no exact role match exists.
PRODUCTION_SPEC: dict[str, RoleSpec] = {
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "wellno", "wellname", "api", "apino",
                   "uwi"}),
        ("well", "api", "uwi"),
    ),
    "date": RoleSpec(
        frozenset({"date", "prodate", "producingdate", "month", "period",
                   "prodmonth"}),
        ("date", "month", "period"),
    ),
    "oil": RoleSpec(
        frozenset({"oil", "oilbbl", "oilprod", "oilvolume", "oilbopd",
                   "oilrate"}),
        ("oil",),
    ),
    "gas": RoleSpec(
        frozenset({"gas", "gasmcf", "gasprod", "gasvolume", "gasrate"}),
        ("gas",),
    ),
    "water": RoleSpec(
        frozenset({"water", "waterbbl", "waterprod", "watervolume"}),
        ("water",),
    ),
    "days_on": RoleSpec(
        frozenset({"dayson", "days", "prodday", "productiondays", "dayon"}),
        ("dayson", "prodday", "dayon"),
    ),
    "api": RoleSpec(frozenset({"api", "apino", "apinumber"}), ("api",)),
    "lease_no": RoleSpec(
        frozenset({"lease", "leaseno", "leasenumber", "leasedistrict"}),
        ("lease",),
    ),
    "operator": RoleSpec(
        frozenset({"operator", "opername", "opr"}), ("operator",)),
}

WELLS_SPEC: dict[str, RoleSpec] = {
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "wellno", "wellname", "uwi"}), ("well",)),
    "api": RoleSpec(frozenset({"api", "apino", "apinumber"}), ("api",)),
    "lease_no": RoleSpec(
        frozenset({"lease", "leaseno", "leasenumber"}), ("lease",)),
    "operator": RoleSpec(
        frozenset({"operator", "opername", "opr"}), ("operator",)),
    "county": RoleSpec(
        frozenset({"county", "cnty", "parish"}), ("county", "cnty")),
    "district": RoleSpec(
        frozenset({"district", "dist", "rrcdistrict"}), ("district", "dist")),
    "status": RoleSpec(
        frozenset({"status", "wellstatus", "wellstate", "prodstatus"}),
        ("status",),
    ),
    "spud_date": RoleSpec(frozenset({"spud", "spuddate"}), ("spud",)),
    "completion_date": RoleSpec(
        frozenset({"completion", "completedate", "completiondate",
                   "firstprod", "firstproddate"}),
        ("completion", "firstprod"),
    ),
    "field": RoleSpec(frozenset({"field", "fieldname", "fld"}), ("field",)),
    "well_name": RoleSpec(
        frozenset({"wellname", "well"}), ("wellname",)),
    "wi": RoleSpec(
        frozenset({"wi", "workinginterest", "wirev"}), ("working",)),
    "nri": RoleSpec(
        frozenset({"nri", "netrevenueinterest"}), ("netrevenue",)),
    "royalty": RoleSpec(
        frozenset({"royalty", "royaltyinterest", "ri", "royaltyburden"}),
        ("royalty",),
    ),
}

RRC_SPEC: dict[str, RoleSpec] = {
    "lease_no": RoleSpec(
        frozenset({"lease", "leaseno", "leasenumber", "leasedistrict",
                   "districlease"}),
        ("lease",),
    ),
    "date": RoleSpec(
        frozenset({"date", "prodate", "month", "period"}),
        ("date", "month", "period"),
    ),
    "oil": RoleSpec(
        frozenset({"oil", "oilbbl", "oilprod", "oilvolume"}), ("oil",)),
    "gas": RoleSpec(
        frozenset({"gas", "gasmcf", "gasprod", "gasvolume"}), ("gas",)),
    "water": RoleSpec(
        frozenset({"water", "waterbbl", "waterprod"}), ("water",)),
    "operator": RoleSpec(
        frozenset({"operator", "opername", "opr"}), ("operator",)),
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "api", "apino", "uwi"}),
        ("well", "api", "uwi"),
    ),
}

REVENUE_SPEC: dict[str, RoleSpec] = {
    "lease_no": RoleSpec(
        frozenset({"lease", "leaseno", "leasenumber"}), ("lease",)),
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "api", "apino", "uwi"}),
        ("well", "api", "uwi"),
    ),
    "owner": RoleSpec(
        frozenset({"owner", "ownername", "payee", "interestowner"}),
        ("owner", "payee"),
    ),
    "date": RoleSpec(
        frozenset({"date", "month", "period", "paidate"}),
        ("date", "month", "period"),
    ),
    "gross_value": RoleSpec(
        frozenset({"grossvalue", "gross", "grossrevenue", "grossamount"}),
        ("gross",),
    ),
    "net_value": RoleSpec(
        frozenset({"netvalue", "net", "netrevenue", "netamount"}), ("net",)),
    "wi": RoleSpec(
        frozenset({"wi", "workinginterest"}), ("working",)),
    "nri": RoleSpec(
        frozenset({"nri", "netrevenueinterest"}), ("netrevenue",)),
    "royalty": RoleSpec(
        frozenset({"royalty", "ri", "royaltyinterest"}), ("royalty",)),
    "taxes": RoleSpec(
        frozenset({"taxes", "tax", "severancetax", "deductions"}), ("tax",)),
    "oil": RoleSpec(
        frozenset({"oil", "oilbbl", "oilvolume"}), ("oil",)),
    "gas": RoleSpec(
        frozenset({"gas", "gasmcf", "gasvolume"}), ("gas",)),
}

TAX_SPEC: dict[str, RoleSpec] = {
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "api", "apino", "uwi"}),
        ("well", "api", "uwi"),
    ),
    "lease_no": RoleSpec(
        frozenset({"lease", "leaseno", "leasenumber"}), ("lease",)),
    "date": RoleSpec(
        frozenset({"date", "month", "period", "prodate"}),
        ("date", "month", "period"),
    ),
    "taxable_oil": RoleSpec(
        frozenset({"taxableoil", "oil", "oilbbl", "taxoil"}),
        ("taxableoil", "oil"),
    ),
    "taxable_gas": RoleSpec(
        frozenset({"taxablegas", "gas", "gasmcf", "taxgas"}),
        ("taxablegas", "gas"),
    ),
    "oil_rate": RoleSpec(
        frozenset({"oilrate", "oilratepct", "oilseverancerate",
                   "oilratepercent"}),
        ("oilrate",),
    ),
    "gas_rate": RoleSpec(
        frozenset({"gasrate", "gasratepct", "gasseverancerate"}),
        ("gasrate",),
    ),
    "tax_amount": RoleSpec(
        frozenset({"taxamount", "tax", "taxdue", "severancetaxamount"}),
        ("taxamount", "taxdue"),
    ),
}

RESERVE_SPEC: dict[str, RoleSpec] = {
    "well_id": RoleSpec(
        frozenset({"well", "wellid", "wellname", "api", "uwi"}),
        ("well", "api", "uwi"),
    ),
    "category": RoleSpec(
        frozenset({"category", "reservecategory", "rescat", "classification"}),
        ("category", "class"),
    ),
    "eur": RoleSpec(
        frozenset({"eur", "eurmbo", "eurmmbo", "estimatedultimate",
                   "ultimate"}),
        ("eur", "ultimate"),
    ),
    "pdp": RoleSpec(
        frozenset({"pdp", "remreserves", "remaining", "netreserves"}),
        ("pdp", "remaining", "reserve"),
    ),
    "oil": RoleSpec(
        frozenset({"oil", "oilbbl", "oilmbo"}), ("oil",)),
    "gas": RoleSpec(
        frozenset({"gas", "gasmcf", "gasmmcf"}), ("gas",)),
}

SPECS: dict[str, dict[str, RoleSpec]] = {
    "production": PRODUCTION_SPEC,
    "wells": WELLS_SPEC,
    "rrc": RRC_SPEC,
    "revenue": REVENUE_SPEC,
    "tax": TAX_SPEC,
    "reserve": RESERVE_SPEC,
}

_ROLE_ORDER = [
    "well_id",
    "api",
    "lease_no",
    "date",
    "oil",
    "gas",
    "water",
    "days_on",
    "operator",
    "county",
    "district",
    "status",
    "spud_date",
    "completion_date",
    "field",
    "well_name",
    "wi",
    "nri",
    "royalty",
    "gross_value",
    "net_value",
    "taxes",
    "owner",
    "taxable_oil",
    "taxable_gas",
    "oil_rate",
    "gas_rate",
    "tax_amount",
    "reserve_category",
    "eur",
    "pdp",
]
_ROLE_RANK = {r: i for i, r in enumerate(_ROLE_ORDER)}


def map_columns(columns: list[str], spec: dict[str, RoleSpec]) -> ColumnMap:
    """Assign at most one column per role, exactly, then by substring.

    Two passes: first every role is offered the columns that match it exactly,
    so a true synonym is never lost to a substring hint; then the remaining
    roles look for substring matches. A column is consumed by the first role
    that takes it, in :data:`_ROLE_ORDER`, which keeps ``OIL`` from also being
    read as ``taxable_oil``.
    """
    folded = {c: normalise(c) for c in columns}
    result = ColumnMap(columns=list(columns))
    taken: set[str] = set()

    def assign(role: str, column: str) -> None:
        result.roles[role] = column
        taken.add(column)

    for role, rs in spec.items():
        if role in result.roles:
            continue
        for col, fold in folded.items():
            if col in taken:
                continue
            if fold in rs.exact:
                assign(role, col)
                break

    for role in _ROLE_ORDER:
        if role in result.roles or role not in spec:
            continue
        rs = spec[role]
        for col, fold in folded.items():
            if col in taken:
                continue
            if any(token in fold for token in rs.contains):
                assign(role, col)
                break

    return result

"""Well-log LAS header reader (LAS 2.0, tolerant of LAS 3.0 spellings).

Acquisition datarooms carry well logs as LAS files, and the *header* — not the
curve data — is the part that has to agree with the well master: the UWI, the
API number, the field, the county, the surface location, the logged interval.
A scrubber that can read those fields can catch the seller's log for well A
filed under well B, or a header county that contradicts the revenue lease.

Only the header is read. The ``~A`` (ASCII data) section is where a LAS gets
large, and none of it is needed to reconcile a header, so the reader stops the
moment it sees the data marker. Size and line ceilings bound the work on a
corrupt or hostile file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_LAS_BYTES = 64 * 1024 * 1024
"""Refuse to read a log above this size; large ones are curve data, not headers."""

MAX_LAS_LINES = 200_000
"""A malformed file with no ``~A`` marker must not spin forever."""

_HEADER_LINE = re.compile(
    r"^\s*(?P<mnem>[^\s.]+)\s*\.(?P<unit>[^\s.]*)\s+(?P<value>.*)$"
)
_SECTION = re.compile(r"^\s*~(?P<name>[A-Za-z]+)")

_SECTION_ALIASES = {
    "V": "version",
    "VERSION": "version",
    "W": "well",
    "WELL": "well",
    "C": "curve",
    "CURVE": "curve",
    "P": "parameter",
    "PARAMETER": "parameter",
    "O": "other",
    "OTHER": "other",
    "A": "data",
    "ASCII": "data",
}

#: Header mnemonics worth pulling out, mapped to the short name used in finding
#: messages. Values are fetched case-insensitively from the ``~W`` section.
WELL_FIELDS = {
    "UWI": "uwi",
    "API": "api",
    "WELL": "well_name",
    "FLD": "field",
    "FIELD": "field",
    "CNTY": "county",
    "COUNTY": "county",
    "STAT": "state",
    "STATE": "state",
    "SRVC": "service_company",
    "COMP": "service_company",
    "DATE": "log_date",
    "LATI": "latitude",
    "LONG": "longitude",
    "LOC": "location",
    "STRT": "start_depth",
    "STOP": "stop_depth",
    "STEP": "step",
}


@dataclass(frozen=True)
class HeaderItem:
    mnemonic: str
    unit: str
    value: str
    description: str


@dataclass
class LasHeader:
    """The reconciled header fields of one LAS file."""

    path: Path
    version: str = ""
    well_name: str = ""
    uwi: str = ""
    api: str = ""
    field_name: str = ""
    county: str = ""
    state: str = ""
    service_company: str = ""
    log_date: str = ""
    latitude: str = ""
    longitude: str = ""
    location: str = ""
    start_depth: float | None = None
    stop_depth: float | None = None
    step: float | None = None
    depth_unit: str = ""
    curve_mnemonics: list[str] = field(default_factory=list)
    items: list[HeaderItem] = field(default_factory=list)

    @property
    def identifier(self) -> str:
        """Best available well identifier from the header: UWI, then API."""
        return self.uwi or self.api

    @property
    def has_well_identity(self) -> bool:
        return bool(self.uwi or self.api or self.well_name)


class LasError(ValueError):
    """Raised for a file that is not a usable LAS header."""


def _parse_number(text: str) -> float | None:
    try:
        return float(text.replace(",", "").strip())
    except (ValueError, AttributeError):
        return None


def parse_las_text(text: str, path: Path | None = None) -> LasHeader:
    """Parse LAS header text into a :class:`LasHeader`.

    Separated from :func:`parse_las` so tests can exercise the parser without a
    filesystem. Any line that is neither a section marker nor a well-formed
    header line is skipped in silence; only a missing version/well section makes
    the file unusable.
    """
    header = LasHeader(path=path or Path("<text>"))
    section = ""
    well_values: dict[str, str] = {}
    saw_any_section = False

    for lineno, raw_line in enumerate(text.splitlines()):
        if lineno >= MAX_LAS_LINES:
            break
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue
        marker = _SECTION.match(line)
        if marker:
            saw_any_section = True
            name = _SECTION_ALIASES.get(marker.group("name").upper(), "")
            section = name
            if name == "data":
                break
            continue
        if section not in ("well", "version", "curve"):
            continue
        m = _HEADER_LINE.match(line)
        if not m:
            continue
        mnemonic = m.group("mnem").upper()
        unit = m.group("unit").strip()
        value_field, _, description = m.group("value").partition(":")
        value = value_field.strip()
        header.items.append(
            HeaderItem(mnemonic, unit, value, description.strip())
        )
        if section == "version" and mnemonic == "VERS":
            header.version = value
        elif section == "well":
            well_values[mnemonic] = value
            if unit and mnemonic in ("STRT", "STOP", "STEP") and not header.depth_unit:
                header.depth_unit = unit
        elif section == "curve":
            header.curve_mnemonics.append(mnemonic)

    if not saw_any_section:
        raise LasError("no LAS section marker (~V/~W/~C/~A) found")

    header.well_name = well_values.get("WELL", "")
    header.uwi = well_values.get("UWI", "")
    header.api = well_values.get("API", "")
    header.field_name = well_values.get("FLD", well_values.get("FIELD", ""))
    header.county = well_values.get("CNTY", well_values.get("COUNTY", ""))
    header.state = well_values.get("STAT", well_values.get("STATE", ""))
    header.service_company = well_values.get(
        "SRVC", well_values.get("COMP", "")
    )
    header.log_date = well_values.get("DATE", "")
    header.latitude = well_values.get("LATI", "")
    header.longitude = well_values.get("LONG", "")
    header.location = well_values.get("LOC", "")
    header.start_depth = _parse_number(well_values.get("STRT", ""))
    header.stop_depth = _parse_number(well_values.get("STOP", ""))
    header.step = _parse_number(well_values.get("STEP", ""))
    return header


def parse_las(path: Path | str) -> LasHeader:
    """Read a LAS file from disk and parse its header.

    Reads at most :data:`MAX_LAS_BYTES`; a larger file raises :class:`LasError`
    rather than being loaded. Text is decoded as UTF-8 with replacement so a
    latin-1 degree sign or a stray byte cannot abort the whole scrub.
    """
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise LasError(f"cannot stat {p}: {exc}") from exc
    if size > MAX_LAS_BYTES:
        raise LasError(
            f"{p.name} is {size} bytes, above the {MAX_LAS_BYTES} byte header limit"
        )
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise LasError(f"cannot read {p}: {exc}") from exc
    return parse_las_text(text, path=p)


def find_las_files(root: Path | str, max_files: int = 5000) -> list[Path]:
    """Collect ``*.las`` files under ``root``, bounded and in sorted order.

    Sorted so two runs over the same dataroom visit logs in the same order and
    emit findings in a stable sequence. Symlinks are not followed out of the
    tree; the walk stays inside ``root``.
    """
    base = Path(root)
    if base.is_file():
        return [base] if base.suffix.lower() == ".las" else []
    found: list[Path] = []
    for path in sorted(base.rglob("*")):
        if len(found) >= max_files:
            break
        if path.is_file() and path.suffix.lower() == ".las":
            found.append(path)
    return found

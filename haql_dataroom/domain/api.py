"""American Petroleum Institute (API) well-number structure.

The API number is the only identifier that survives every acquisition: it is
printed on the RRC paperwork, stamped on the wellhead, and written into the
LAS header of every log. A dataroom that quotes the same well under three
different API spellings is a dataroom that will not reconcile, so the tool
parses the number into its parts and reconciles on the canonical form.

Structure (API RP 45 / API-14)::

    SS-CCC-WWWWW[-WB-CC]

* ``SS``    two digits — the state code; ``42`` is Texas.
* ``CCC``   three digits — the county code, ``001``-``507`` in Texas.
* ``WWWWW`` five digits — the well (or lease) sequence number.
* ``WB``    two optional digits — the wellbore / sidetrack sequence.
* ``CC``    two optional digits — the completion sequence.

API-10 (ten digits) is the base form. API-12 adds the wellbore pair, API-14
adds the completion pair. All three are accepted; the *10-digit prefix* is the
well's identity, and two completions of one well share it.
"""

from __future__ import annotations

import re
from functools import lru_cache

TEXAS_STATE_CODE = "42"
TEXAS_COUNTY_MIN = 1
TEXAS_COUNTY_MAX = 507

_NON_DIGIT = re.compile(r"\D")
_API_CHARS = re.compile(r"[0-9\-\s./]+")


class ApiNumber:
    """A parsed API number, decomposed into its segments.

    A ``__slots__`` class rather than a dataclass: the rule engine calls this on
    every row of every table, and a frozen-dataclass ``__init__`` costs several
    times more per construction.
    """

    __slots__ = ("raw", "digits", "state", "county", "well", "wellbore",
                 "completion")

    def __init__(self, raw: str, digits: str, state: str, county: str,
                 well: str, wellbore: str | None,
                 completion: str | None) -> None:
        self.raw = raw
        self.digits = digits
        self.state = state
        self.county = county
        self.well = well
        self.wellbore = wellbore
        self.completion = completion

    @property
    def well_key(self) -> str:
        """The 10-digit identity shared by every completion of a well."""
        return self.digits[:10]

    @property
    def is_texas(self) -> bool:
        return self.state == TEXAS_STATE_CODE

    @property
    def canonical(self) -> str:
        """Hyphenated ``SS-CCC-WWWWW`` (plus suffix segments when present)."""
        parts = [self.state, self.county, self.well]
        if self.wellbore is not None:
            parts.append(self.wellbore)
            if self.completion is not None:
                parts.append(self.completion)
        return "-".join(parts)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"ApiNumber({self.canonical!r})"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.canonical


def _looks_like_api(text: str) -> bool:
    """A value is API-shaped only if it is mostly digits and separators.

    Guards against a column of lease *names* being run through API parsing:
    ``"Smith Ranch"`` must not silently become a county code.
    """
    return bool(text) and _API_CHARS.fullmatch(text) is not None


def parse_api(value: object) -> ApiNumber | None:
    """Parse a value into an :class:`ApiNumber`, or ``None`` when it is not one.

    Returns ``None`` — never raises — because this is called on dataroom cells
    that may be blank, prose, or a different identifier altogether. A ``None``
    result means "not an API number", and the caller decides whether that is a
    finding.

    Results are memoised on the stripped text: a well's API string is repeated
    on every monthly row, and the decompression of the same string thousands of
    times is pure waste. The returned object is treated as read-only.
    """
    if value is None:
        return None
    return _parse_api_text(str(value).strip())


@lru_cache(maxsize=1 << 17)
def _parse_api_text(text: str) -> ApiNumber | None:
    if not _looks_like_api(text):
        return None
    digits = _NON_DIGIT.sub("", text)
    if len(digits) not in (10, 12, 14):
        return None
    state, county, well = digits[0:2], digits[2:5], digits[5:10]
    county_int = int(county)
    if not (TEXAS_COUNTY_MIN <= county_int <= TEXAS_COUNTY_MAX):
        return None
    wellbore = digits[10:12] if len(digits) >= 12 else None
    completion = digits[12:14] if len(digits) >= 14 else None
    return ApiNumber(
        raw=text,
        digits=digits,
        state=state,
        county=county,
        well=well,
        wellbore=wellbore,
        completion=completion,
    )


def api_shape_problem(value: object) -> str | None:
    """Explain why a non-empty value is not a well-formed Texas API number.

    Returns ``None`` when the value parses. Used by the malformed-API rule so a
    finding can name the exact defect rather than just "bad API".
    """
    if value is None or str(value).strip() == "":
        return "empty"
    return _api_shape_problem(str(value).strip())


@lru_cache(maxsize=1 << 14)
def _api_shape_problem(text: str) -> str | None:
    if not _looks_like_api(text):
        return "contains characters that cannot appear in an API number"
    digits = _NON_DIGIT.sub("", text)
    if len(digits) not in (10, 12, 14):
        return f"{len(digits)} digits; expected 10, 12 or 14"
    if digits[0:2] != TEXAS_STATE_CODE:
        return f"state code {digits[0:2]!r} is not Texas (42)"
    county_int = int(digits[2:5])
    if not (TEXAS_COUNTY_MIN <= county_int <= TEXAS_COUNTY_MAX):
        return f"county code {digits[2:5]!r} is outside Texas 001-507"
    return None

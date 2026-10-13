"""Working-interest / net-revenue-interest arithmetic.

Every A&D deal turns on the relationship::

    NRI = WI × (1 − royalty burden)

A working interest (WI) is the share of costs and of the gross production; a
net revenue interest (NRI) is the share of *revenue* after the landowner's
royalty is carved out. The royalty burden is the difference, expressed against
the WI::

    burden = WI − NRI = WI × royalty

These identities are exact, so an interest line that violates them is wrong no
matter how the dataroom labels it. The checks below assert only the identities;
they make no claim about whether the *values* are commercially attractive.
"""

from __future__ import annotations

from dataclasses import dataclass, field

FLOAT_TOLERANCE = 5e-4
"""Absolute slack on a fraction. Half a basis point absorbs the rounding in a
typical 1/16 royalty (0.0625) quoted to four places, without hiding a genuine
miscomputed decimal point."""


@dataclass(frozen=True)
class InterestCheck:
    """The outcome of testing one WI/NRI/royalty line."""

    wi: float | None
    nri: float | None
    royalty: float | None
    burden: float | None
    implied_nri: float | None
    """NRI computed from WI and royalty, for comparison against the stated NRI."""

    ok: bool
    problems: list[str] = field(default_factory=list)


def _as_fraction(value: object) -> float | None:
    """Coerce a percentage or decimal string to a fraction in [0, 1.5].

    Datarooms mix ``0.25``, ``25``, ``25%`` and ``1/4``. A value above 1.5 is
    either a percentage written as ``2500`` (a typo) or not a fraction at all;
    both are reported as-is rather than rescaled, so a 25× error stays visible.
    """
    if value is None:
        return None
    text = str(value).strip().rstrip("%").strip()
    if text == "":
        return None
    if "/" in text:
        num, _, den = text.partition("/")
        try:
            n, d = float(num.strip()), float(den.strip())
        except ValueError:
            return None
        if d == 0:
            return None
        return n / d
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return None
    return number


def normalise_fraction(value: object) -> float | None:
    """Public helper: percent/decimal/fraction to a decimal fraction.

    ``25`` and ``25%`` become ``0.25``; ``0.25`` stays ``0.25``. Values already
    in ``(0, 1.5]`` are assumed decimal.
    """
    f = _as_fraction(value)
    if f is None:
        return None
    if f > 1.5:
        return f / 100.0
    return f


def check_interests(
    wi_value: object,
    nri_value: object,
    royalty_value: object = None,
) -> InterestCheck:
    """Test one interest line against the WI/NRI/royalty identities.

    ``royalty_value`` may be absent, in which case the burden is inferred from
    ``WI − NRI`` and checked only for being non-negative and smaller than the
    WI. Every problem is returned as a short human sentence; the caller decides
    the severity.
    """
    wi = normalise_fraction(wi_value)
    nri = normalise_fraction(nri_value)
    royalty = normalise_fraction(royalty_value) if royalty_value is not None else None
    problems: list[str] = []

    if wi is None:
        problems.append("working interest is missing or unparseable")
    elif wi <= 0 or wi > 1.0 + FLOAT_TOLERANCE:
        problems.append(f"working interest {wi:g} is not in (0, 1]")

    if nri is None:
        problems.append("net revenue interest is missing or unparseable")
    elif nri <= 0:
        problems.append(f"net revenue interest {nri:g} is not positive")

    if royalty is not None and (royalty < 0 or royalty >= 1.0):
        problems.append(f"royalty burden {royalty:g} is not in [0, 1)")

    implied_nri = None
    if wi is not None and royalty is not None:
        implied_nri = wi * (1.0 - royalty)
        if nri is not None and abs(implied_nri - nri) > FLOAT_TOLERANCE:
            problems.append(
                f"stated NRI {nri:.5f} disagrees with WI x (1 - royalty) "
                f"= {implied_nri:.5f}"
            )
    elif wi is not None and nri is not None:
        gap = wi - nri
        if gap < -FLOAT_TOLERANCE:
            problems.append(
                f"NRI {nri:.5f} exceeds WI {wi:.5f}; revenue interest cannot "
                "exceed working interest"
            )
        elif gap > wi + FLOAT_TOLERANCE:
            problems.append("royalty burden exceeds the working interest")

    if wi is not None and nri is not None and nri > wi + FLOAT_TOLERANCE:
        msg = "NRI exceeds WI"
        if not any("exceed" in p for p in problems):
            problems.append(msg)

    burden: float | None = None
    if wi is not None and nri is not None:
        burden = wi - nri
    elif wi is not None and royalty is not None:
        burden = wi * royalty

    return InterestCheck(
        wi=wi,
        nri=nri,
        royalty=royalty,
        burden=burden,
        implied_nri=implied_nri,
        ok=not problems,
        problems=problems,
    )

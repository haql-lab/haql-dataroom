"""Decline-curve sanity for acquisition production history.

A dataroom that is being sold on "PDP reserves" has a production history and,
somewhere, a number for what is left. The cheapest independent check is to fit
the well's own history and ask whether the claimed remaining volume is even the
right order of magnitude.

This module fits the standard *exponential* decline, ``q(t) = qi · e^(−di·t)``,
which is the least-parameters model available: two unknowns, so a short history
cannot overfit. It is deliberately not a hyperbolic or type-curve fit — those
need an assumed b-factor and belong to a reserves auditor, not a data scrub.
The job here is to catch a history that cannot support the claim at all (a well
in obvious incline quoted at 200 MBO remaining, say), not to produce a booking
number.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_POINTS = 4
"""Below four positive rates a two-parameter fit has no degrees of freedom."""


@dataclass(frozen=True)
class DeclineFit:
    """The result of fitting ``q(t) = qi · e^(−di·t)`` to a monthly series."""

    points: int
    qi: float
    """Instantaneous rate at ``t=0`` of the fit, in the series' own unit/month."""

    di_monthly: float
    """Continuous monthly decline rate. Positive means declining."""

    r_squared: float
    """Goodness of fit on the log-linearised points; 1.0 is perfect."""

    @property
    def annual_effective(self) -> float:
        """Effective annual decline, ``1 − e^(−12·di)``."""
        return 1.0 - math.exp(-12.0 * self.di_monthly)

    @property
    def declining(self) -> bool:
        return self.di_monthly > 0


def fit_exponential(rates: list[float]) -> DeclineFit | None:
    """Least-squares exponential fit over a monthly rate series.

    ``rates`` are in production order (oldest first) and in units per month.
    Non-positive values are dropped: a log-linear fit cannot use them, and a
    zero month is a shut-in, not a data point about decline. Returns ``None``
    when there are too few usable points or the series is degenerate.
    """
    pairs = [(t, float(q)) for t, q in enumerate(rates) if q is not None and q > 0]
    if len(pairs) < MIN_POINTS:
        return None

    n = len(pairs)
    sum_t = sum(t for t, _ in pairs)
    sum_y = sum(math.log(q) for _, q in pairs)
    mean_t = sum_t / n
    mean_y = sum_y / n
    sxx = sum((t - mean_t) ** 2 for t, _ in pairs)
    if sxx == 0:
        return None
    sxy = sum((t - mean_t) * (math.log(q) - mean_y) for t, q in pairs)
    slope = sxy / sxx
    intercept = mean_y - slope * mean_t

    ss_tot = sum((math.log(q) - mean_y) ** 2 for _, q in pairs)
    ss_res = sum(
        (math.log(q) - (intercept + slope * t)) ** 2 for t, q in pairs
    )
    r_squared = 1.0 if ss_tot == 0 else max(0.0, 1.0 - ss_res / ss_tot)

    return DeclineFit(
        points=n,
        qi=math.exp(intercept),
        di_monthly=-slope,
        r_squared=r_squared,
    )


def project_remaining(
    fit: DeclineFit,
    economic_limit: float,
) -> tuple[float, int] | None:
    """Remaining volume and producing months from ``fit`` down to an abort rate.

    ``economic_limit`` is the rate (same unit as ``fit.qi``) below which the
    well is assumed uneconomic. The integral of the exponential is exact::

        Np = (qi − q_econ) / di

    Returns ``(remaining_volume, months_to_limit)`` or ``None`` when the well is
    not declining (an increasing or flat fit has no finite remaining volume
    under this model) or the abort rate is already above the current rate.
    """
    if fit.di_monthly <= 0:
        return None
    if fit.qi <= economic_limit:
        return None
    remaining = (fit.qi - economic_limit) / fit.di_monthly
    months = math.log(fit.qi / economic_limit) / fit.di_monthly
    return remaining, int(math.ceil(months))

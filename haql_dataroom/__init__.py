"""haql-dataroom: A&D dataroom QC for oil and gas acquisitions.

Deterministic, offline cross-checks across the seller's dataroom exports: the
production history, the well master, RRC-reported lease volumes, revenue
statements, severance-tax lines, and the headers of the LAS well logs. Every
finding is traceable to a source row; nothing is corrected silently.
"""

from ._version import RULESET_VERSION, __version__

__all__ = ["__version__", "RULESET_VERSION"]

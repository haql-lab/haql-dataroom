"""Single source of truth for haql-dataroom version numbers.

Mirrors the haql-rrc convention: ``__version__`` is the distribution and
``RULESET_VERSION`` is the meaning of the findings. haql-dataroom carries its
own dataroom-layer ruleset version so an acquisition-QC finding stays
interpretable after the rules move on; the embedded haql-qc foundation rules
keep the base package's own ruleset version, quoted side by side in every
report.
"""

__version__ = "0.1.0"

RULESET_VERSION = "1.0.0"

TOOL = "haql-dataroom"

"""Domain knowledge for dataroom QC.

Each module here encodes a specific piece of petroleum-industry domain rules
rather than generic CSV hygiene: API-number structure, working/net revenue
interest arithmetic, decline-curve sanity, and the LAS 2.0 well-log header
format. Those are the parts a generic file-diff cannot reproduce.
"""

from .api import ApiNumber, parse_api
from .decline import DeclineFit, fit_exponential, project_remaining
from .interests import InterestCheck, check_interests

__all__ = [
    "ApiNumber",
    "parse_api",
    "DeclineFit",
    "fit_exponential",
    "project_remaining",
    "InterestCheck",
    "check_interests",
]

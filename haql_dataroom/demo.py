"""Synthetic dataroom specimen for the demo and for tests.

Writes a small but realistic acquisition package — production, well master,
RRC lease report, revenue statements, severance-tax lines, reserve summary and
two LAS headers — with a handful of deliberate, documented defects. The clean
rows are internally consistent, so any finding in the demo is one the tool was
meant to raise and not noise from mismatched test scaffolding.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

PRODUCTION_COLUMNS = [
    "WELL_ID", "API_NO", "LEASE_NO", "PROD_DATE", "OIL_BBL", "GAS_MCF",
    "WATER_BBL", "DAYS_ON",
]
WELLS_COLUMNS = [
    "WELL_ID", "API_NO", "LEASE_NO", "OPERATOR", "COUNTY", "DISTRICT",
    "WELL_STATUS", "SPUD_DATE", "COMPLETION_DATE", "FIELD", "WI", "NRI",
    "ROYALTY",
]
RRC_COLUMNS = ["LEASE_NO", "PROD_DATE", "OIL_BBL", "GAS_MCF", "WATER_BBL", "OPERATOR"]
REVENUE_COLUMNS = [
    "LEASE_NO", "OWNER", "PROD_DATE", "OIL_BBL", "GAS_MCF", "GROSS_VALUE",
    "NET_VALUE", "WI", "NRI", "ROYALTY", "TAXES",
]
TAX_COLUMNS = ["WELL_ID", "API_NO", "PROD_DATE", "TAXABLE_OIL", "TAXABLE_GAS"]
RESERVE_COLUMNS = ["WELL_ID", "CATEGORY", "EUR_MBO", "PDP"]


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _las(uwi: str, well: str, county: str, field: str, start: float,
         stop: float) -> str:
    return (
        "~VERSION INFORMATION\n"
        "VERS.                  2.0 : CWLS LOG ASCII STANDARD - VERSION 2.0\n"
        "WRAP.                   NO : ONE LINE PER DEPTH STEP\n"
        "~WELL INFORMATION\n"
        f"STRT.F                 {start:.1f} : START DEPTH\n"
        f"STOP.F                 {stop:.1f} : STOP DEPTH\n"
        "STEP.F                  0.5 : STEP\n"
        f"UWI .                  {uwi} : UNIQUE WELL ID\n"
        f"WELL.                  {well} : WELL NAME\n"
        f"FLD .                  {field} : FIELD\n"
        f"CNTY.                  {county} : COUNTY\n"
        "STAT.                  TEXAS : STATE\n"
        "DATE.                  2019-04-01 : LOG DATE\n"
        "~CURVE INFORMATION\n"
        "DEPT.F                  0.0 : DEPTH\n"
        "GR  .GAPI               0.0 : GAMMA RAY\n"
        "~A  DEPTH     GR\n"
        f"{start:.1f}  55.0\n"
    )


def write_demo(directory: str | Path = "dataroom_demo") -> Path:
    """Create the specimen package under ``directory`` and return the path."""
    root = Path(directory)
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    months = ["2023-01-01", "2023-02-01", "2023-03-01", "2023-04-01",
              "2023-05-01", "2023-06-01"]

    wells = [
        # Two good wells on lease L-100.
        {"WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
         "OPERATOR": "Permian Resources", "COUNTY": "ANDREWS",
         "DISTRICT": "08", "WELL_STATUS": "Producing",
         "SPUD_DATE": "2019-01-10", "COMPLETION_DATE": "2019-03-15",
         "FIELD": "ANDECTOR", "WI": "0.25", "NRI": "0.1875", "ROYALTY": "0.25"},
        {"WELL_ID": "W2", "API_NO": "42-165-00913", "LEASE_NO": "L-100",
         "OPERATOR": "Permian Resources", "COUNTY": "ANDREWS",
         "DISTRICT": "08", "WELL_STATUS": "Producing",
         "SPUD_DATE": "2019-04-02", "COMPLETION_DATE": "2019-06-01",
         "FIELD": "ANDECTOR", "WI": "0.25",
         # DEFECT DR004: NRI exceeds WI and contradicts (1 - royalty).
         "NRI": "0.30", "ROYALTY": "0.25"},
        # DEFECT DR005: county code 999 is outside Texas 001-507.
        {"WELL_ID": "W4", "API_NO": "42-999-00001", "LEASE_NO": "L-200",
         "OPERATOR": "Permian Resources", "COUNTY": "MIDLAND",
         "DISTRICT": "08", "WELL_STATUS": "Producing",
         "SPUD_DATE": "2020-02-01", "COMPLETION_DATE": "2020-05-01",
         "FIELD": "SPRABERRY", "WI": "0.5", "NRI": "0.375", "ROYALTY": "0.25"},
        # DEFECT DR007: plugged, yet still has production rows below.
        {"WELL_ID": "W5", "API_NO": "42-165-00955", "LEASE_NO": "L-300",
         "OPERATOR": "Permian Resources", "COUNTY": "ANDREWS",
         "DISTRICT": "08", "WELL_STATUS": "Plugged & Abandoned",
         "SPUD_DATE": "2015-01-01", "COMPLETION_DATE": "2015-04-01",
         "FIELD": "ANDECTOR", "WI": "0.5", "NRI": "0.375", "ROYALTY": "0.25"},
        # DEFECT DR002: W3 in master but no production anywhere.
        {"WELL_ID": "W3", "API_NO": "42-165-00914", "LEASE_NO": "L-100",
         "OPERATOR": "Permian Resources", "COUNTY": "ANDREWS",
         "DISTRICT": "08", "WELL_STATUS": "Shut In",
         "SPUD_DATE": "2019-05-01", "COMPLETION_DATE": "2019-09-01",
         "FIELD": "ANDECTOR", "WI": "0.25", "NRI": "0.1875", "ROYALTY": "0.25"},
        # DEFECT DR006: W1 repeated with a conflicting status/operator.
        {"WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
         "OPERATOR": "Permian Resources LLC", "COUNTY": "ANDREWS",
         "DISTRICT": "08", "WELL_STATUS": "Inactive",
         "SPUD_DATE": "2019-01-10", "COMPLETION_DATE": "2019-03-15",
         "FIELD": "ANDECTOR", "WI": "0.25", "NRI": "0.1875", "ROYALTY": "0.25"},
    ]

    production: list[dict] = []
    base_oil = {"W1": 3000.0, "W2": 2200.0, "W5": 900.0, "W9": 1500.0}
    for well, woi in base_oil.items():
        for i, month in enumerate(months):
            decline = 1.0 - 0.04 * i
            oil = round(woi * decline, 1)
            production.append({
                "WELL_ID": well,
                "API_NO": {
                    "W1": "42-165-00912", "W2": "42-165-00913",
                    "W5": "42-165-00955",
                    # DEFECT DR001: W9 is not in the well master.
                    "W9": "42-165-00999",
                }.get(well, ""),
                "LEASE_NO": {"W1": "L-100", "W2": "L-100", "W5": "L-300",
                             "W9": "L-900"}.get(well, ""),
                "PROD_DATE": month,
                "OIL_BBL": oil,
                "GAS_MCF": round(oil * 1.2, 1),
                "WATER_BBL": round(oil * 0.3, 1),
                "DAYS_ON": 30,
            })
    # DEFECT DR008: zero producing days but a positive volume.
    production.append({
        "WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
        "PROD_DATE": "2023-07-01", "OIL_BBL": 250.0, "GAS_MCF": 300.0,
        "WATER_BBL": 10.0, "DAYS_ON": 0,
    })
    # DEFECT DR009: production dated before W2's 2019 completion? no — before
    # its completion we instead inject a clearly-predated row for W1.
    production.append({
        "WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
        "PROD_DATE": "2018-12-01", "OIL_BBL": 100.0, "GAS_MCF": 120.0,
        "WATER_BBL": 5.0, "DAYS_ON": 30,
    })

    # RRC lease report: L-100 under-reported by ~20% (DEFECT DR003).
    rrc: list[dict] = []
    for i, month in enumerate(months):
        decline = 1.0 - 0.04 * i
        rrc.append({"LEASE_NO": "L-100", "PROD_DATE": month,
                    "OIL_BBL": round((3000.0 + 2200.0) * decline * 0.8, 1),
                    "GAS_MCF": round((3000.0 + 2200.0) * decline * 1.2 * 0.8, 1),
                    "WATER_BBL": 0.0, "OPERATOR": "Permian Resources"})
        rrc.append({"LEASE_NO": "L-300", "PROD_DATE": month,
                    "OIL_BBL": round(900.0 * decline, 1),
                    "GAS_MCF": round(900.0 * decline * 1.2, 1),
                    "WATER_BBL": 0.0, "OPERATOR": "Permian Resources"})

    revenue = [
        {"LEASE_NO": "L-100", "OWNER": "Smith Minerals", "PROD_DATE": "2023-01-01",
         "OIL_BBL": 5200.0, "GAS_MCF": 6240.0, "GROSS_VALUE": "390000.00",
         "NET_VALUE": "73125.00", "WI": "0.25", "NRI": "0.1875",
         "ROYALTY": "0.25", "TAXES": "17550.00"},
        # DEFECT DR015: net greater than gross.
        {"LEASE_NO": "L-100", "OWNER": "Smith Minerals", "PROD_DATE": "2023-02-01",
         "OIL_BBL": 4992.0, "GAS_MCF": 5990.4, "GROSS_VALUE": "360000.00",
         "NET_VALUE": "400000.00", "WI": "0.25", "NRI": "0.1875",
         "ROYALTY": "0.25", "TAXES": "16200.00"},
        # DEFECT DR012: revenue from a lease that is not in the package.
        {"LEASE_NO": "L-777", "OWNER": "Ghost Royalty Co", "PROD_DATE": "2023-01-01",
         "OIL_BBL": 100.0, "GAS_MCF": 120.0, "GROSS_VALUE": "7500.00",
         "NET_VALUE": "6000.00", "WI": "1.0", "NRI": "0.80",
         "ROYALTY": "0.20", "TAXES": "360.00"},
    ]

    # Severance tax: L-100/W1 taxable oil runs ~15% under production (DR013).
    tax: list[dict] = []
    for i, month in enumerate(months):
        decline = 1.0 - 0.04 * i
        tax.append({"WELL_ID": "W1", "API_NO": "42-165-00912",
                    "PROD_DATE": month, "TAXABLE_OIL": round(3000 * decline * 0.85, 1),
                    "TAXABLE_GAS": round(3000 * decline * 1.2, 1)})

    reserve = [
        # DEFECT DR014: an implausibly large remaining-oil claim for W1.
        {"WELL_ID": "W1", "CATEGORY": "PDP", "EUR_MBO": "500000", "PDP": "500000"},
        {"WELL_ID": "W2", "CATEGORY": "PDP", "EUR_MBO": "40000", "PDP": "40000"},
    ]

    _write_csv(root / "production.csv", PRODUCTION_COLUMNS, production)
    _write_csv(root / "wells.csv", WELLS_COLUMNS, wells)
    _write_csv(root / "rrc.csv", RRC_COLUMNS, rrc)
    _write_csv(root / "revenue.csv", REVENUE_COLUMNS, revenue)
    _write_csv(root / "tax.csv", TAX_COLUMNS, tax)
    _write_csv(root / "reserve.csv", RESERVE_COLUMNS, reserve)

    (logs / "W1.las").write_text(
        _las("42-165-00912", "W1", "ANDREWS", "ANDECTOR", 1000.0, 2500.0),
        encoding="utf-8",
    )
    # DEFECT DR010: header UWI is not in the well master.
    (logs / "unknown.las").write_text(
        _las("42-165-09999", "UNKNOWN-1", "MIDLAND", "SPRABERRY", 800.0, 2200.0),
        encoding="utf-8",
    )
    # DEFECT DR011: a second header for W1 that names a different county.
    (logs / "W1-reprocess.las").write_text(
        _las("42-165-00912", "W1", "MIDLAND", "ANDECTOR", 900.0, 2400.0),
        encoding="utf-8",
    )

    config = {
        "deal": "Synthetic specimen — not a real asset",
        "oil_tolerance": 0.05,
        "gas_tolerance": 0.05,
        "tax_tolerance": 0.05,
        "decline_optimism_factor": 1.5,
    }
    (root / "dataroom.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    return root

"""Benchmark gate for haql-dataroom.

Small, single-process, stdlib-only: generate a production-heavy dataroom, run
the full cross-check pipeline, assert it stays inside the documented budget.

* 20,000 production rows plus a matching RRC report, tax file and well master —
  a realistic mid-size package — must finish in a few seconds.
* 500,000 rows — a stress tier — must stay bounded.

The loader is streaming and every cross-check is a single pass over in-memory
indexes keyed by well identity, so memory tracks distinct wells and months, not
raw rows.
"""

from __future__ import annotations

import csv
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haql_dataroom.cli import main as cli_main

BUDGETS = {
    "20k rows": (20_000, 20.0),
    "500k rows": (500_000, 600.0),
}

MONTHS_PER_WELL = 24


def _write_csv(path: Path, header, rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _write_dataroom(root: Path, rows: int) -> None:
    root.mkdir(parents=True, exist_ok=True)
    wells = max(5, (rows + MONTHS_PER_WELL - 1) // MONTHS_PER_WELL)
    well_w = max(4, len(str(wells - 1)))
    prod, rrc, tax, well_rows = [], [], [], []
    lease_of = {}
    for i in range(wells):
        wid = f"W{i:0{well_w}d}"
        api = f"42-165-{i:05d}"
        lease = f"L-{i // 8:05d}"
        lease_of[wid] = lease
        well_rows.append([wid, api, lease, "Op", "ANDREWS", "08",
                          "Producing", "2015-01-01", "2015-03-01", "F",
                          "1.0", "0.75", "0.25"])
    per_month: dict[tuple[str, str], float] = {}
    for i in range(rows):
        w_idx = i // MONTHS_PER_WELL
        m_idx = i % MONTHS_PER_WELL
        wid = f"W{w_idx:0{well_w}d}"
        api = f"42-165-{w_idx:05d}"
        lease = lease_of[wid]
        year = 2023 + m_idx // 12
        month = m_idx % 12 + 1
        date = f"{year:04d}-{month:02d}-01"
        oil = float((w_idx * 37 + m_idx * 11) % 4000 + 100)
        gas = oil * 1.2
        prod.append([wid, api, lease, date, oil, gas, oil * 0.2, 30])
        key = (lease, date)
        per_month[key] = per_month.get(key, 0.0) + oil
        tax.append([wid, api, date, oil, gas])
    for (lease, date), oil in per_month.items():
        rrc.append([lease, date, oil, oil * 1.2, 0.0, "Op"])

    _write_csv(root / "wells.csv",
               ["WELL_ID", "API_NO", "LEASE_NO", "OPERATOR", "COUNTY",
                "DISTRICT", "WELL_STATUS", "SPUD_DATE", "COMPLETION_DATE",
                "FIELD", "WI", "NRI", "ROYALTY"], well_rows)
    _write_csv(root / "production.csv",
               ["WELL_ID", "API_NO", "LEASE_NO", "PROD_DATE", "OIL_BBL",
                "GAS_MCF", "WATER_BBL", "DAYS_ON"], prod)
    _write_csv(root / "rrc.csv",
               ["LEASE_NO", "PROD_DATE", "OIL_BBL", "GAS_MCF", "WATER_BBL",
                "OPERATOR"], rrc)
    _write_csv(root / "tax.csv",
               ["WELL_ID", "API_NO", "PROD_DATE", "TAXABLE_OIL",
                "TAXABLE_GAS"], tax)


def benchmark(only: str | None = None) -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for label, (rows, budget) in BUDGETS.items():
            if only and label != only:
                continue
            root = Path(tmp) / f"dr_{rows}"
            gen_start = time.perf_counter()
            _write_dataroom(root, rows)
            gen_time = time.perf_counter() - gen_start

            start = time.perf_counter()
            code = cli_main([
                str(root), "--non-interactive", "--no-html",
                "--report", str(Path(tmp) / f"audit_{rows}.json"),
            ])
            elapsed = time.perf_counter() - start

            status = "ok" if code == 0 and elapsed < budget else "FAIL"
            if status == "FAIL":
                failures += 1
            print(f"{label:<10} rows={rows:>9,} elapsed={elapsed:6.2f}s "
                  f"budget={budget:.1f}s gen={gen_time:6.2f}s {status}")
    if failures:
        print(f"BENCHMARK FAILED: {failures} budget(s) exceeded")
        return 1
    print("BENCHMARK OK")
    return 0


if __name__ == "__main__":
    only = sys.argv[1] if len(sys.argv) > 1 else None
    raise SystemExit(benchmark(only))

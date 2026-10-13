"""Tests for haql-dataroom.

stdlib ``unittest`` only. The domain modules (API numbers, interest arithmetic,
decline, LAS) are tested directly; the rule engine is exercised through a real
dataroom assembled in a temp directory, so column mapping and cross-source
joins are part of what is under test.

Inventory:
  * api (parsing, canonical form, shape problems)
  * interests (identity holds and is caught when violated)
  * decline (fit, projection, degenerate series)
  * las (header parse, blank-unit lines, section aliases, oversize guard)
  * columnmap (exact beats substring, no double-claiming)
  * tables (dataroom discovery, truncation flag, config load)
  * rules (the demo fires the planted defects; a clean package is silent)
  * htmlreport (self-contained page)
  * cli (end-to-end run, --list-rules, demo, --fail-on exit code)
"""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from haql_dataroom import cli as cli_mod
from haql_dataroom.columnmap import PRODUCTION_SPEC, map_columns
from haql_dataroom.demo import (
    PRODUCTION_COLUMNS,
    RESERVE_COLUMNS,
    REVENUE_COLUMNS,
    RRC_COLUMNS,
    TAX_COLUMNS,
    WELLS_COLUMNS,
    write_demo,
)
from haql_dataroom.domain.api import api_shape_problem, parse_api
from haql_dataroom.domain.decline import fit_exponential, project_remaining
from haql_dataroom.domain.interests import check_interests, normalise_fraction
from haql_dataroom.domain.las import LasError, parse_las, parse_las_text
from haql_dataroom.htmlreport import render_html
from haql_dataroom.rules import (
    DataroomConfig,
    build_view,
    run_dataroom_rules,
)
from haql_dataroom.tables import discover_dataroom


def _write_csv(path: Path, columns, rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


class ApiTests(unittest.TestCase):
    def test_ten_digit_parses(self):
        api = parse_api("42-165-00912")
        assert api is not None
        self.assertEqual(api.county, "165")
        self.assertEqual(api.canonical, "42-165-00912")
        self.assertEqual(api.well_key, "4216500912")
        self.assertTrue(api.is_texas)

    def test_twelve_and_fourteen_digit_share_well_key(self):
        a = parse_api("42-165-00912-01")
        b = parse_api("42-165-00912-01-00")
        assert a is not None and b is not None
        self.assertEqual(a.well_key, b.well_key)

    def test_non_api_text_is_none(self):
        self.assertIsNone(parse_api("Smith Ranch"))
        self.assertIsNone(parse_api(""))

    def test_bad_county_rejected(self):
        self.assertIsNone(parse_api("42-999-00001"))
        self.assertIn("outside Texas", api_shape_problem("42-999-00001") or "")

    def test_other_state_parses_but_is_not_texas(self):
        api = parse_api("43-165-00912")
        assert api is not None
        self.assertFalse(api.is_texas)
        self.assertIn("not Texas", api_shape_problem("43-165-00912") or "")

    def test_wrong_length(self):
        self.assertIsNone(parse_api("42-165-0091"))


class InterestTests(unittest.TestCase):
    def test_identity_holds(self):
        check = check_interests("0.25", "0.1875", "0.25")
        self.assertTrue(check.ok, check.problems)

    def test_percent_normalisation(self):
        self.assertAlmostEqual(normalise_fraction("25%"), 0.25)
        self.assertAlmostEqual(normalise_fraction("25"), 0.25)
        self.assertAlmostEqual(normalise_fraction("1/4"), 0.25)

    def test_nri_above_wi_flagged(self):
        check = check_interests("0.25", "0.30", "0.25")
        self.assertFalse(check.ok)
        self.assertTrue(any("NRI" in p for p in check.problems))

    def test_implied_nri_mismatch_flagged(self):
        check = check_interests("0.25", "0.20", "0.25")
        self.assertFalse(check.ok)

    def test_burden_inferred_without_royalty(self):
        check = check_interests("0.5", "0.375")
        self.assertTrue(check.ok)
        self.assertAlmostEqual(check.burden or 0.0, 0.125)


class DeclineTests(unittest.TestCase):
    def test_exponential_fit_recovers_rate(self):
        # q = 1000 * exp(-0.05 t)
        import math

        rates = [1000.0 * math.exp(-0.05 * t) for t in range(12)]
        fit = fit_exponential(rates)
        assert fit is not None
        self.assertAlmostEqual(fit.di_monthly, 0.05, places=3)
        self.assertGreater(fit.r_squared, 0.99)
        self.assertTrue(fit.declining)

    def test_too_few_points(self):
        self.assertIsNone(fit_exponential([100.0, 90.0, 80.0]))

    def test_projection_none_when_not_declining(self):
        fit = fit_exponential([100.0, 110.0, 120.0, 130.0])
        assert fit is not None
        self.assertIsNone(project_remaining(fit, 10.0))

    def test_projection_positive_when_declining(self):
        import math

        rates = [1000.0 * math.exp(-0.05 * t) for t in range(12)]
        fit = fit_exponential(rates)
        assert fit is not None
        result = project_remaining(fit, 50.0)
        assert result is not None
        remaining, months = result
        self.assertGreater(remaining, 0)
        self.assertGreater(months, 0)


class LasTests(unittest.TestCase):
    LAS = (
        "~VERSION INFORMATION\n"
        "VERS.    2.0 : CWLS\n"
        "~WELL INFORMATION\n"
        "STRT.F   1000.0 : START\n"
        "STOP.F   2500.0 : STOP\n"
        "STEP.F   0.5 : STEP\n"
        "UWI .    42-165-00912 : UNIQUE WELL ID\n"
        "WELL.    LE-1 : WELL NAME\n"
        "FLD .    ANDECTOR : FIELD\n"
        "CNTY.    ANDREWS : COUNTY\n"
        "~CURVE INFORMATION\n"
        "DEPT.F   0.0 : DEPTH\n"
        "GR  .GAPI 0.0 : GAMMA\n"
        "~A  DEPTH GR\n"
        "1000.0 55.0\n"
    )

    def test_header_fields_pulled(self):
        h = parse_las_text(self.LAS)
        self.assertEqual(h.uwi, "42-165-00912")
        self.assertEqual(h.well_name, "LE-1")
        self.assertEqual(h.field_name, "ANDECTOR")
        self.assertEqual(h.county, "ANDREWS")
        self.assertEqual(h.start_depth, 1000.0)
        self.assertEqual(h.depth_unit, "F")
        self.assertEqual(h.curve_mnemonics, ["DEPT", "GR"])

    def test_no_section_marker_raises(self):
        with self.assertRaises(LasError):
            parse_las_text("this is not a LAS file")

    def test_section_alias_las3(self):
        text = self.LAS.replace("~WELL INFORMATION", "~Well").replace(
            "~CURVE INFORMATION", "~Curve"
        )
        h = parse_las_text(text)
        self.assertEqual(h.uwi, "42-165-00912")

    def test_oversize_file_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "big.las"
            p.write_bytes(b"~V\nVERS. 2.0\n" + b"0" * (65 * 1024 * 1024))
            with self.assertRaises(LasError):
                parse_las(p)


class ColumnMapTests(unittest.TestCase):
    def test_exact_beats_substring(self):
        columns = ["OIL_BBL", "NET_VALUE", "TAXABLE_OIL", "PROD_DATE"]
        cmap = map_columns(columns, PRODUCTION_SPEC)
        self.assertEqual(cmap.col("oil"), "OIL_BBL")
        self.assertEqual(cmap.col("date"), "PROD_DATE")

    def test_no_column_claimed_twice(self):
        columns = ["WELL_ID", "API_NO"]
        cmap = map_columns(columns, PRODUCTION_SPEC)
        used = list(cmap.roles.values())
        self.assertEqual(len(used), len(set(used)))


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = write_demo(self.tmp / "dataroom")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _rules(self):
        dr = discover_dataroom(self.root)
        view = build_view(dr, DataroomConfig.from_dict(dr.config))
        issues = run_dataroom_rules(view)
        return {i.rule_id for i in issues}, issues

    def test_demo_fires_planted_defects(self):
        fired, _ = self._rules()
        expected = {
            "DR001_ORPHAN_PRODUCTION",
            "DR002_BARREN_WELL",
            "DR003_RRC_VARIANCE",
            "DR004_INTEREST_IDENTITY",
            "DR005_MALFORMED_API",
            "DR006_DUPLICATE_WELL",
            "DR007_PRODUCTION_WHILE_ABANDONED",
            "DR008_SHUTIN_CONTRADICTION",
            "DR009_PRODUCING_BEFORE_DRILL",
            "DR010_LAS_UNMATCHED",
            "DR011_LAS_HEADER_CONFLICT",
            "DR012_REVENUE_UNMATCHED",
            "DR013_SEVERANCE_BACKCHECK",
            "DR014_DECLINE_UNSUPPORTED",
            "DR015_REVENUE_VALUE",
        }
        self.assertTrue(expected.issubset(fired), expected - fired)

    def test_clean_package_is_silent(self):
        root = self.tmp / "clean"
        root.mkdir()
        _write_csv(root / "wells.csv", WELLS_COLUMNS, [
            {"WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
             "OPERATOR": "Op", "COUNTY": "ANDREWS", "DISTRICT": "08",
             "WELL_STATUS": "Producing", "SPUD_DATE": "2019-01-01",
             "COMPLETION_DATE": "2019-03-01", "FIELD": "F", "WI": "1.0",
             "NRI": "0.75", "ROYALTY": "0.25"},
        ])
        months = ["2023-01-01", "2023-02-01", "2023-03-01", "2023-04-01",
                  "2023-05-01"]
        prod = [
            {"WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
             "PROD_DATE": m, "OIL_BBL": 1000 - 40 * i, "GAS_MCF": 1200,
             "WATER_BBL": 100, "DAYS_ON": 30}
            for i, m in enumerate(months)
        ]
        _write_csv(root / "production.csv", PRODUCTION_COLUMNS, prod)
        _write_csv(root / "rrc.csv", RRC_COLUMNS, [
            {"LEASE_NO": "L-100", "PROD_DATE": m, "OIL_BBL": 1000 - 40 * i,
             "GAS_MCF": 1200, "WATER_BBL": 100, "OPERATOR": "Op"}
            for i, m in enumerate(months)
        ])
        _write_csv(root / "tax.csv", TAX_COLUMNS, [
            {"WELL_ID": "W1", "API_NO": "42-165-00912", "PROD_DATE": m,
             "TAXABLE_OIL": 1000 - 40 * i, "TAXABLE_GAS": 1200}
            for i, m in enumerate(months)
        ])
        _write_csv(root / "revenue.csv", REVENUE_COLUMNS, [
            {"LEASE_NO": "L-100", "OWNER": "Min", "PROD_DATE": months[0],
             "OIL_BBL": 1000, "GAS_MCF": 1200, "GROSS_VALUE": "75000",
             "NET_VALUE": "56250", "WI": "1.0", "NRI": "0.75",
             "ROYALTY": "0.25", "TAXES": "3375"},
        ])
        _write_csv(root / "reserve.csv", RESERVE_COLUMNS, [
            {"WELL_ID": "W1", "CATEGORY": "PDP", "EUR_MBO": "50", "PDP": "50"},
        ])
        fired, _ = self._rules_root(root)
        self.assertEqual(fired, set(), fired)

    def _rules_root(self, root):
        dr = discover_dataroom(root)
        view = build_view(dr, DataroomConfig.from_dict(dr.config))
        issues = run_dataroom_rules(view)
        return {i.rule_id for i in issues}, issues

    def test_missing_input_is_visible_skip(self):
        root = self.tmp / "partial"
        root.mkdir()
        _write_csv(root / "production.csv", PRODUCTION_COLUMNS, [
            {"WELL_ID": "W1", "API_NO": "42-165-00912", "LEASE_NO": "L-100",
             "PROD_DATE": "2023-01-01", "OIL_BBL": 100, "GAS_MCF": 120,
             "WATER_BBL": 10, "DAYS_ON": 30},
        ])
        fired, _ = self._rules_root(root)
        self.assertIn("DR000_REQUIRED_INPUT_MISSING", fired)
        self.assertNotIn("DR001_ORPHAN_PRODUCTION", fired)


class ReportTests(unittest.TestCase):
    def test_html_is_self_contained(self):
        import tempfile as tf

        with tf.TemporaryDirectory() as d:
            root = write_demo(Path(d) / "dataroom")
            dr = discover_dataroom(root)
            view = build_view(dr, DataroomConfig.from_dict(dr.config))
            from haql_qc.schema import AuditReport

            report = AuditReport(
                tool="haql-dataroom", tool_version="0", input_path=str(root),
                input_sha256="0" * 64, run_started="now",
            )
            report.extend(run_dataroom_rules(view))
            html = render_html(report, logs=len(dr.logs))
            self.assertIn("<!doctype html>", html)
            self.assertNotIn("http://", html)
            self.assertNotIn("https://", html)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = write_demo(self.tmp / "dataroom")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_list_rules(self):
        buf = StringIO()
        with redirect_stdout(buf):
            rc = cli_mod.main(["--list-rules"])
        self.assertEqual(rc, 0)
        self.assertIn("DR001_ORPHAN_PRODUCTION", buf.getvalue())

    def test_end_to_end_writes_reports(self):
        report = self.tmp / "audit.json"
        buf = StringIO()
        with redirect_stdout(buf):
            rc = cli_mod.main([
                str(self.root), "--non-interactive", "--no-html",
                "--report", str(report), "--fail-on", "high",
            ])
        self.assertEqual(rc, cli_mod.EXIT_FINDINGS)
        self.assertTrue(report.exists())
        data = json.loads(report.read_text())
        self.assertEqual(data["tool"], "haql-dataroom")
        self.assertGreater(data["summary"]["issue_count"], 0)

    def test_demo_writes_a_dataroom(self):
        import os

        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            buf = StringIO()
            with redirect_stdout(buf):
                rc = cli_mod.main(["demo"])
            self.assertEqual(rc, 0)
            self.assertTrue((self.tmp / "dataroom_demo" / "production.csv").exists())
        finally:
            os.chdir(cwd)

    def test_unknown_rule_rejected(self):
        buf = StringIO()
        with redirect_stdout(buf):
            rc = cli_mod.main([str(self.root), "--rule", "NOPE"])
        self.assertEqual(rc, cli_mod.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()

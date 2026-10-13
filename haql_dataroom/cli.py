"""CLI: haql-dataroom — A&D dataroom QC scrubber.

Accountant / analyst mode — ``haql-dataroom ./dataroom``. Point it at the
folder the seller dropped; it auto-detects the files, cross-checks them, writes
a JSON audit and an HTML red-flag sheet, and opens the sheet.

Engineer mode — ``haql-dataroom -i ./dataroom --non-interactive --fail-on high``.
Explicit flags, batch outputs, no prompts.

Shared surface (single command plus a ``demo`` path): run, ``demo``,
``--list-rules``, ``--list-map``, ``--version``, ``--license-status``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

from haql_qc._version import RULESET_VERSION as QC_RULESET_VERSION
from haql_qc.loader import LoadError
from haql_qc.rules import run_all as qc_run_all
from haql_qc.schema import AuditReport

from . import __version__
from ._version import RULESET_VERSION
from .demo import write_demo
from .htmlreport import write_html
from .rules import (
    DR_RULE_META,
    DR_RULES,
    DataroomConfig,
    build_view,
    run_dataroom_rules,
)
from .tables import FILENAME_HINTS, discover_dataroom

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_NO_LICENSE = 3

_CONSUMER_ROLES = tuple(FILENAME_HINTS)


def _fail(msg: str, code: int = EXIT_USAGE) -> int:
    print(f"haql-dataroom: {msg}", file=sys.stderr)
    return code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _check_license(licensing, explicit=None, *, force_noninteractive: bool = False):
    """First-run activation on a terminal; never blocks an evaluation run."""
    result = licensing.check(explicit)
    if result.valid or force_noninteractive or not sys.stdin.isatty():
        return result.valid, result.reason
    print(
        "haql-dataroom: no valid license found "
        f"({result.reason}).\nPaste your license key "
        "(HAQL1.<payload>.<signature>), or press Enter to continue in free "
        "evaluation mode: ",
        end="",
        flush=True,
    )
    try:
        pasted = input()
    except (EOFError, KeyboardInterrupt):
        pasted = ""
    token = (pasted or "").strip()
    if not token:
        print("(free evaluation mode)", flush=True)
        return False, "no license entered; continuing in evaluation mode"
    verified = licensing.verify_token(token)
    if not verified.valid:
        print(f"haql-dataroom: entered license rejected: {verified.reason}",
              flush=True)
        return False, f"entered license rejected: {verified.reason}"
    saved = licensing.save_license_token(token)
    if saved is not None:
        print(f"License saved to {saved}.", flush=True)
    return True, "license activated for this run"


def _parse_map_flags(raw: list[str] | None) -> dict[str, str]:
    overrides: dict[str, str] = {}
    if not raw:
        return overrides
    for item in raw:
        if "=" not in item:
            raise ValueError(f"malformed --map {item!r}; expected ROLE=PATH")
        role, path = item.split("=", 1)
        role = role.strip()
        if role not in _CONSUMER_ROLES:
            raise ValueError(
                f"unknown --map role {role!r}; roles: {list(_CONSUMER_ROLES)}"
            )
        overrides[role] = path.strip()
    return overrides


def _build_report(args) -> AuditReport:
    input_path = Path(args.input)
    overrides = _parse_map_flags(args.map_columns)
    if input_path.is_file() and "production" not in overrides:
        overrides["production"] = str(input_path)

    dr = discover_dataroom(input_path, overrides=overrides)
    config = DataroomConfig.from_dict(dr.config)
    view = build_view(dr, config)

    production = dr.table("production")
    audit = AuditReport(
        tool="haql-dataroom",
        tool_version=__version__,
        input_path=str(input_path.resolve()),
        input_sha256=_sha256(input_path) if input_path.is_file() else "",
        run_started=_now(),
        ruleset_version=RULESET_VERSION,
    )
    audit.rows_read = len(production.rows)
    audit.wells_seen = len({r.well_id for r in production.rows if r.well_id})
    audit.config["qc_ruleset_version"] = QC_RULESET_VERSION
    audit.config["deal"] = dr.config.get("deal", "")
    audit.config["dataroom_root"] = str(input_path.resolve())
    audit.config["files"] = {
        role: str(t.path) for role, t in dr.tables.items() if t.path is not None
    }
    audit.config["column_map"] = {
        role: dict(t.map.roles) for role, t in dr.tables.items()
    }
    audit.config["logs"] = len(dr.logs)
    audit.config["log_errors"] = [list(e) for e in dr.log_errors]
    if config.raw:
        audit.config["tolerances"] = {
            "oil": config.oil_tolerance,
            "gas": config.gas_tolerance,
            "tax": config.tax_tolerance,
            "decline_optimism_factor": config.decline_optimism_factor,
        }

    try:
        from haql_qc import licensing as qc_lic

        lic = qc_lic.check(args.license_file)
        if lic.license is not None:
            audit.config["license"] = {
                "company": lic.license.company,
                "tier": lic.license.tier,
                "seats": lic.license.seats,
                "expires": lic.license.expires,
                "valid": lic.valid,
            }
    except Exception:  # noqa: BLE001 - licensing must never break a run
        pass

    if production.rows and args.rules is None:
        audit.extend(qc_run_all(production.rows, production.columns))
    audit.extend(run_dataroom_rules(view))
    audit.run_finished = _now()
    return audit


def _inputs_for_html(dr) -> dict[str, tuple[str, str]]:
    return {
        role: (str(t.path), _sha256(t.path))
        for role, t in dr.tables.items()
        if t.path is not None
    }


def _cmd_run(args) -> int:
    input_path = Path(args.input)
    if not input_path.exists():
        return _fail(f"dataroom not found: {input_path}")

    if args.rules:
        unknown = [r for r in args.rules if r not in DR_RULES]
        if unknown:
            return _fail(f"unknown rule(s): {unknown}; rules: {sorted(DR_RULES)}")

    try:
        audit = _build_report(args)
    except LoadError as exc:
        return _fail(f"failed to read dataroom: {exc}")
    except OSError as exc:
        return _fail(f"failed to read dataroom: {exc}")

    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = audit.to_jsonl() if args.format == "jsonl" else audit.to_json()
    out.write_text(payload, encoding="utf-8")

    html_path: Path | None = None
    if not args.no_html:
        dr = discover_dataroom(
            input_path,
            overrides={
                **_parse_map_flags(args.map_columns),
                **({"production": str(input_path)} if input_path.is_file() else {}),
            },
        )
        html_path = out.with_suffix(".html")
        write_html(
            audit,
            html_path,
            inputs=_inputs_for_html(dr),
            column_maps={r: dict(t.map.roles) for r, t in dr.tables.items()},
            logs=len(dr.logs),
            log_errors=dr.log_errors,
        )

    s = audit.summary()
    sev = s["by_severity"]
    print(f"rows={s['rows_read']} wells/leases={s['wells_seen']} "
          f"exceptions={s['issue_count']}")
    print("  critical={critical} high={high} medium={medium} low={low} "
          "info={info}".format(**sev))
    by_rule: dict[str, int] = {}
    for i in audit.issues:
        by_rule[i.rule_id] = by_rule.get(i.rule_id, 0) + 1
    if by_rule:
        print("  by rule:")
        for rid, n in sorted(by_rule.items()):
            print(f"    {rid:<40} {n}")
    if html_path:
        print(f"  red-flag sheet -> {html_path}")
    print(f"  report -> {out}")

    if html_path and args.open:
        try:
            webbrowser.open(html_path.resolve().as_uri())
        except Exception:  # noqa: BLE001
            pass

    if args.fail_on != "never":
        order = ["critical", "high", "medium", "low", "info"]
        for lvl in order[: order.index(args.fail_on) + 1]:
            if sev.get(lvl, 0) > 0:
                return EXIT_FINDINGS
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="haql-dataroom",
        description="A&D dataroom QC scrubber: cross-check a seller's package "
                    "before a deal closes.",
    )
    p.add_argument("path", nargs="?",
                   help="dataroom directory (or a single production CSV)")
    p.add_argument("-i", "--input",
                   help="dataroom directory (engineer mode)")
    p.add_argument("--report", "-r", default="dataroom-audit.json",
                   help="audit JSON output path")
    p.add_argument("--format", choices=["json", "jsonl"], default="json")
    p.add_argument("--no-html", action="store_true",
                   help="skip the HTML red-flag sheet")
    p.add_argument("--open", action="store_true", default=True)
    p.add_argument("--no-open", dest="open", action="store_false")
    p.add_argument("--map", "-M", dest="map_columns", action="append",
                   metavar="ROLE=PATH",
                   help="name a file for a role explicitly, e.g. "
                        "--map production=sales_export.csv (repeatable)")
    p.add_argument("--list-map", action="store_true",
                   help="print the discovered role->file mapping and exit")
    p.add_argument("--rule", "-R", action="append", dest="rules",
                   help="run only this dataroom rule (repeatable)")
    p.add_argument("--fail-on", choices=["critical", "high", "medium", "low",
                                         "info", "never"], default="never")
    p.add_argument("--non-interactive", action="store_true",
                   help="no prompts; implies --no-open")
    p.add_argument("--list-rules", action="store_true")
    p.add_argument("--license-file")
    p.add_argument("--require-license", action="store_true")
    p.add_argument("--license-status", action="store_true")
    p.add_argument("--version", action="version",
                   version=f"%(prog)s {__version__} "
                           f"(dataroom ruleset {RULESET_VERSION})")
    args = p.parse_args(list(sys.argv[1:] if argv is None else argv))

    if args.license_status:
        from haql_qc import licensing

        result = licensing.check(args.license_file)
        print(json.dumps(result.summary(), indent=2, sort_keys=True))
        return 0 if result.valid else EXIT_NO_LICENSE

    if args.list_rules:
        print(f"haql-dataroom {__version__} · dataroom ruleset {RULESET_VERSION}")
        print(f"baseline qc rules (from haql-qc) inherit ruleset "
              f"{QC_RULESET_VERSION}\n")
        for rid in sorted(DR_RULES):
            m = DR_RULE_META[rid]
            print(f"{rid:<40} [{m['default_severity']:<8}] {m['description']}")
        return 0

    if args.non_interactive:
        args.open = False

    if args.require_license:
        from haql_qc import licensing

        valid, _ = _check_license(
            licensing, args.license_file,
            force_noninteractive=args.non_interactive,
        )
        if not valid:
            r = licensing.check(args.license_file)
            return _fail(
                f"license required and not satisfied: {r.reason}. Set "
                f"$HAQL_LICENSE or pass --license-file.",
                code=EXIT_NO_LICENSE,
            )

    if not args.input and not args.path:
        p.print_usage()
        return _fail("a dataroom directory is required (or run 'haql-dataroom demo')")
    if args.input and args.path:
        return _fail("give --input OR a positional path, not both")

    effective = args.input or args.path
    if effective in ("demo", "--demo"):
        root = write_demo("dataroom_demo")
        print(f"wrote synthetic dataroom specimen -> {root}")
        print(f"then: haql-dataroom {root}")
        return 0

    from haql_qc import licensing as _activation

    _check_license(_activation, args.license_file,
                   force_noninteractive=args.non_interactive)

    args.input = effective

    if args.list_map:
        input_path = Path(effective)
        overrides = _parse_map_flags(args.map_columns)
        if input_path.is_file():
            overrides.setdefault("production", str(input_path))
        dr = discover_dataroom(input_path, overrides=overrides)
        for role in _CONSUMER_ROLES:
            t = dr.tables.get(role)
            print(f"  {role:<12} -> {t.path if t and t.path else 'not found'}")
        print(f"  {'logs':<12} -> {len(dr.logs)} LAS header(s)")
        return 0

    return _cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())

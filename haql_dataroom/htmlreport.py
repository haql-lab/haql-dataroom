"""One-page acquisition red-flag sheet.

A single self-contained HTML page a deal team can attach to the diligence memo:
the finding count, the severity split, the per-rule rollup, a "first hit" row
that can be found by hand, the column mapping the tool inferred, and the
fingerprint of every input file that was read. No remote assets — it opens
offline and prints to PDF for the file.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any, Mapping

from haql_qc.schema import AuditReport

_SEVERITY_COLOR = {
    "critical": "#b91c1c",
    "high": "#c2410c",
    "medium": "#b45309",
    "low": "#1e40af",
    "info": "#475569",
}
_SEVERITY_BG = {
    "critical": "#fef2f2",
    "high": "#fff7ed",
    "medium": "#fffbeb",
    "low": "#eff6ff",
    "info": "#f8fafc",
}
_SITE_INDIGO = "#4338ca"


def _esc(value: Any) -> str:
    return escape("" if value is None else str(value))


def _badge(sev: str) -> str:
    color = _SEVERITY_COLOR.get(sev, "#475569")
    bg = _SEVERITY_BG.get(sev, "#f8fafc")
    return (
        f'<span style="color:{color};background:{bg};border:1px solid {color};'
        f'border-radius:9999px;padding:1px 9px;font-size:0.72rem;'
        f'font-weight:600;text-transform:uppercase;">{_esc(sev)}</span>'
    )


def render_html(
    report: AuditReport,
    *,
    inputs: Mapping[str, tuple[str, str]] | None = None,
    column_maps: Mapping[str, Mapping[str, str | None]] | None = None,
    logs: int = 0,
    log_errors: list[tuple[str, str]] | None = None,
) -> str:
    """Build the standalone diligence sheet for a completed run."""
    summary = report.summary()
    sev = summary["by_severity"]
    total = summary["issue_count"]
    deal = (report.config or {}).get("deal") or "datastore QC"

    clean = total == 0
    hero_bg = "#0f172a" if clean else "#111827"
    accent = "#22d3ee" if clean else _SITE_INDIGO
    headline = (
        "No cross-source exceptions found."
        if clean
        else f"{total} exception{'s' if total != 1 else ''} across the dataroom."
    )

    by_rule: dict[str, dict] = {}
    for issue in report.issues:
        bucket = by_rule.setdefault(issue.rule_id, {
            "severity": issue.severity.value,
            "message": issue.message,
            "count": 0,
            "wells": set(),
        })
        bucket["count"] += 1
        if issue.well_id:
            bucket["wells"].add(issue.well_id)

    sections = []
    for level in ("critical", "high", "medium", "low", "info"):
        hits = [(rid, b) for rid, b in sorted(by_rule.items())
                if b["severity"] == level]
        if not hits:
            continue
        rows = "".join(
            f'<tr><td class="rule">{_esc(rid)}</td><td>{_esc(b["message"])}</td>'
            f'<td class="num">{b["count"]}</td>'
            f'<td class="num">{len(b["wells"])}</td></tr>'
            for rid, b in hits
        )
        sections.append(
            f'<section class="block" style="border-top:3px solid '
            f'{_SEVERITY_COLOR[level]};"><h2 style="color:'
            f'{_SEVERITY_COLOR[level]};">{level.title()}</h2>'
            f'<table><thead><tr><th>Rule</th><th>Exception</th><th>Rows</th>'
            f'<th>Wells</th></tr></thead><tbody>{rows}</tbody></table></section>'
        )
    findings = "".join(sections) if sections else (
        '<p style="color:#16a34a;font-weight:600;">'
        'No exceptions to report.</p>'
    )

    first = next((i for i in report.issues if i.source_row), None)
    first_html = ""
    if first is not None:
        msg = _esc(first.message)
        if first.observed is not None:
            msg += f' — observed <code>{_esc(first.observed)}</code>'
        if first.expected:
            msg += f', expected <code>{_esc(first.expected)}</code>'
        if first.suggestion:
            msg += f'. <em>{_esc(first.suggestion)}</em>'
        first_html = (
            f'<section class="block"><h2>First hit, row {first.source_row}</h2>'
            f'<p>{msg}</p></section>'
        )

    inputs_html = ""
    if inputs:
        rows = "".join(
            f'<tr><td class="rule">{_esc(role)}</td><td>{_esc(path)}</td>'
            f'<td class="mono">{_esc(sha[:16])}…</td></tr>'
            for role, (path, sha) in inputs.items()
        )
        inputs_html = (
            f'<section class="block"><h2>Inputs (fingerprinted)</h2>'
            f'<table><thead><tr><th>Role</th><th>File</th><th>SHA-256</th>'
            f'</tr></thead><tbody>{rows}</tbody></table></section>'
        )

    maps_html = ""
    if column_maps:
        chunks = []
        for table_name, mapping in column_maps.items():
            rows = "".join(
                f'<tr><td>{_esc(role)}</td><td>'
                f'{_esc(col) if col else "<em>unmapped</em>"}</td></tr>'
                for role, col in mapping.items()
            )
            chunks.append(
                f'<h3>{_esc(table_name)}</h3>'
                f'<table class="mapping"><tbody>{rows}</tbody></table>'
            )
        maps_html = (
            '<section class="block"><h2>Column mapping</h2>'
            f'{"".join(chunks)}</section>'
        )

    logs_html = ""
    if logs or log_errors:
        errors = ""
        if log_errors:
            errors = "<ul>" + "".join(
                f'<li class="rule">{_esc(name)}: {_esc(reason)}</li>'
                for name, reason in log_errors
            ) + "</ul>"
        logs_html = (
            f'<section class="block"><h2>Well logs</h2>'
            f'<p class="config">{logs} LAS header(s) parsed.'
            + (f" {len(log_errors)} unreadable." if log_errors else "")
            + f"</p>{errors}</section>"
        )

    fingerprint = report.input_sha256
    tool_line = (
        f"{report.tool} {report.tool_version} · dataroom ruleset "
        f"{report.ruleset_version}"
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dataroom red-flag sheet — {_esc(deal)}</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font:15px/1.55 -apple-system,"Segoe UI",Roboto,
        "Helvetica Neue",sans-serif; background:#f8fafc; color:#0f172a; }}
  .hero {{ color:#f8fafc; padding:2.2rem 2.5rem; }}
  .hero .kicker {{ text-transform:uppercase; letter-spacing:0.14em;
        font-size:0.75rem; opacity:0.78; }}
  .hero h1 {{ margin:0.35rem 0 0.6rem; font-size:1.85rem; line-height:1.15;
        border-left:4px solid; padding-left:0.85rem; }}
  .hero .fine {{ color:#cbd5e1; margin:0.2rem 0 0.8rem; }}
  .stat-row {{ display:flex; gap:1.25rem; flex-wrap:wrap; margin-top:1rem; }}
  .stat {{ background:rgba(255,255,255,0.07); border:1px solid
        rgba(255,255,255,0.15); border-radius:12px; padding:0.7rem 1.05rem; }}
  .stat .n {{ font-size:1.55rem; font-weight:800; }}
  .stat .k {{ font-size:0.72rem; text-transform:uppercase;
        letter-spacing:0.08em; color:#cbd5e1; }}
  .wrap {{ max-width:900px; margin:0 auto; padding:0 1.25rem 3rem; }}
  .block {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px;
        padding:1.1rem 1.4rem; margin-top:1.25rem; }}
  .block h2 {{ margin:0 0 0.6rem; font-size:1.05rem; }}
  .block h3 {{ margin:0.8rem 0 0.3rem; font-size:0.9rem; color:#334155; }}
  table {{ width:100%; border-collapse:collapse; }}
  th {{ text-align:left; font-size:0.72rem; text-transform:uppercase;
        letter-spacing:0.07em; color:#64748b; padding:0.25rem 0.5rem;
        border-bottom:1px solid #e2e8f0; }}
  td {{ padding:0.3rem 0.5rem; border-bottom:1px solid #f1f5f9; }}
  td.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  td.rule,.mono {{ font-family:"SFMono-Regular",Menlo,Consolas,monospace;
        font-size:0.82rem; color:{_SITE_INDIGO}; }}
  code {{ background:#f1f5f9; border-radius:4px; padding:0 4px;
        font-family:"SFMono-Regular",Menlo,Consolas,monospace; }}
  .config {{ color:#64748b; font-size:0.82rem; }}
  .foot {{ margin-top:2rem; color:#94a3b8; font-size:0.78rem;
        border-top:1px solid #e2e8f0; padding-top:0.9rem; }}
  @media print {{ .hero {{ background:#0f172a !important; }} }}
</style>
</head>
<body>
<div class="hero" style="background:{hero_bg};">
  <div class="kicker">haql-dataroom · acquisition QC</div>
  <h1 style="border-color:{accent};">{_esc(headline)}</h1>
  <p class="fine">{_esc(deal)} · fingerprint {_esc(fingerprint[:24])}…</p>
  <div class="stat-row">
    <div class="stat"><div class="n">{summary["rows_read"]}</div>
      <div class="k">production rows</div></div>
    <div class="stat"><div class="n">{summary["wells_seen"]}</div>
      <div class="k">wells / leases</div></div>
    <div class="stat"><div class="n" style="color:{accent};">{total}</div>
      <div class="k">exceptions</div></div>
    <div class="stat"><div class="n">{sev["critical"] + sev["high"]}</div>
      <div class="k">high+</div></div>
    <div class="stat"><div class="n">{logs}</div>
      <div class="k">logs parsed</div></div>
  </div>
</div>
<div class="wrap">
  {first_html}
  {findings}
  {inputs_html}
  {maps_html}
  {logs_html}
  <div class="foot">{tool_line} · baseline ruleset
    {_esc(report.config.get("qc_ruleset_version", ""))} · generated
    {_esc(report.run_started)} · haql</div>
</div>
</body>
</html>
"""


def write_html(report: AuditReport, path: Path, **kwargs: Any) -> Path:
    path.write_text(render_html(report, **kwargs), encoding="utf-8")
    return path

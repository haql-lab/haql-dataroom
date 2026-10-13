# haql-dataroom

An A&D dataroom QC scrubber for oil and gas acquisitions: cross-checks the
seller's production, well master, RRC-reported volumes, revenue statements,
severance-tax lines, reserve summary and LAS well-log headers before a deal
closes. Offline, deterministic, every finding traceable to a source row.

```
haql-dataroom demo                     # writes a synthetic package into dataroom_demo/
haql-dataroom dataroom_demo            # review a directory, default file names
haql-dataroom -i dataroom_demo --non-interactive --no-html   # CI / engineer mode
```

Inputs are CSV exports with whatever column names the seller used; the tool
maps headers to canonical roles per table by synonym and recognises the files by
filename hint. Explicit paths override the guess:

```
haql-dataroom -i dir --map production=sales_2024.csv --map wells=wmaster.csv
```

| file            | role                                                              |
|-----------------|-------------------------------------------------------------------|
| `production.csv`| monthly oil/gas/water per well                                    |
| `wells.csv`     | well master: API, lease, status, spud/completion dates, WI/NRI     |
| `rrc.csv`       | RRC-reported lease volumes, to back-check internal production      |
| `revenue.csv`   | owner revenue statements (gross/net value, interests, taxes)       |
| `tax.csv`       | severance-taxable volumes, to back-check production                |
| `reserve.csv`   | booked EUR / PDP summary, to test against the production history   |
| `*.las`         | LAS 2.0 well-log headers (parsed header-only)                      |

Outputs:

| file                   | role                                          |
|------------------------|-----------------------------------------------|
| `dataroom-audit.json`  | machine-checkable audit, one record per finding |
| `dataroom-audit.html`  | self-contained offline red-flag sheet          |

## Purpose

An acquisition dataroom is a stack of exports that were never designed to agree
with each other. haql-dataroom reads them all, holds every well identity the
same way (Texas API prefix and text well id), and reports where the numbers
disagree — before the buyer's engineer spends a week finding it by hand.

The production file is *also* run through the shared `haql-qc` engine, so the
dataroom inherits the foundation's completeness, range, duplicate and
shut-in checks on top of the cross-file rules below.

## Rules

Cross-file rules (each finding carries the rule id, the source row, the observed
and expected values and a suggested next step):

| rule                          | severity | catches                                              |
|-------------------------------|----------|------------------------------------------------------|
| DR001_ORPHAN_PRODUCTION       | high     | production with no well-master record                |
| DR002_BARREN_WELL             | medium   | master well with no production history               |
| DR003_RRC_VARIANCE            | high     | internal vs RRC-reported lease volume gap            |
| DR004_INTEREST_IDENTITY       | high     | WI/NRI/royalty violates the revenue-interest identity|
| DR005_MALFORMED_API           | medium   | identifier is not a well-formed Texas API number     |
| DR006_DUPLICATE_WELL          | high     | a well twice in the master with conflicting data     |
| DR007_PRODUCTION_WHILE_ABANDONED | high  | a plugged/inactive well still reports production     |
| DR008_SHUTIN_CONTRADICTION    | medium   | days-on and reported volume contradict each other    |
| DR009_PRODUCING_BEFORE_DRILL  | high     | production dated before the well was completed       |
| DR010_LAS_UNMATCHED           | medium   | LAS header identity absent from the well master      |
| DR011_LAS_HEADER_CONFLICT     | medium   | two LAS headers claim one well but disagree          |
| DR012_REVENUE_UNMATCHED       | medium   | revenue references a lease/well not in the package   |
| DR013_SEVERANCE_BACKCHECK     | high     | severed-taxable volume disagrees with production     |
| DR014_DECLINE_UNSUPPORTED     | medium   | booked EUR unsupported by the production history     |
| DR015_REVENUE_VALUE           | low      | revenue statement internally inconsistent            |

When a needed input is missing, the rules that depend on it record a
`DR000_REQUIRED_INPUT_MISSING` finding rather than silently passing. A silent
missing column is the one failure mode a QC scrubber must never have.

`--rule DR003` restricts a run to named rules; `--fail-on high` sets the exit
threshold; `--list-rules` prints the catalogue.

## Provenance

The rule set is tuned against Texas Railroad Commission conventions (API
numbering 42-CCC-WWWWW, district/county codes, lease-level reporting, severance
taxability) and against the way A&D engineers actually reconcile a package:
identity first, then production, then value. The mapping vocabulary, the
interest-identity arithmetic and the decline back-test encode domain judgment
that is not recoverable from the data alone.

No software is genuinely "AI-proof". What this tool has is depth a generic
language model cannot reproduce from a prompt: a specific regulatory and
accounting model, a deterministic rule registry with stable ids, and an audit
trail from every finding back to the exact cell. That, plus the license gate, is
the moat — not obfuscation.

## Security posture

Offline by construction: no network calls, no telemetry, no `eval`/`exec`/
`pickle`, no `shell=True`. Only the standard library and the vendored `haql-qc`
foundation are used. LAS and CSV reads are byte-bounded (`MAX_LAS_BYTES`,
`MAX_CELL_BYTES`, `MAX_ROWS`) so a hostile or truncated package cannot exhaust
memory. All output is HTML-escaped through a single helper before it reaches the
red-flag sheet. The license check verifies a signed public-key token; no secret
is embedded in the client.

## Exit codes

`0` ok · `1` findings at/above `--fail-on` · `2` usage · `3` license required and
not satisfied.

## Performance

Streaming loader, single pass per cross-check over in-memory indexes keyed by
well identity, so memory tracks distinct wells and months rather than raw rows.
`tools/benchmark.py` gates a mid-size (20k-row) and a stress (500k-row) package.

## License

Proprietary. Requires a signed HAQL1 license token (see `--license-status`).
Free evaluation tier runs unlicensed; distribution builds should pass
`--require-license`.

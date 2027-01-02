# ERP Data Migration & Quality Platform

**Status: synthetic data, SQL validation, simulated target loading, reconciliation, standalone BI dashboard, Power BI-ready model export, exception triage, bounded rule-evidence retrieval, retrieval evaluation, offline review copilot contract, interactive offline demo and reproducible case study, offline BI semantic acceptance audit and native-model acceptance exchange implemented (31 December 2026); one-command offline evidence bundle added (1 January 2027); independent bundle integrity verifier implemented (2 January 2027). Native Power BI execution remains unverified.**

**Start here:** [Recruiter-facing case study and reproducible walkthrough](CASE_STUDY.md) or generate the [one-command demo bundle](#one-command-reproducible-evidence-bundle).

An independent, synthetic-data case study for manufacturing ERP inventory migration.
The business goal is to detect and quarantine migration defects, load eligible
rows into a simulated target schema, reconcile quantities and valuations,
and present their status in an offline management dashboard and BI-ready analytical model. It does not contain
Flex records, proprietary mappings, internal code, or live ERP connectivity.

## One-command reproducible evidence bundle

From the repository root, using Python 3.10+ and its standard library:

```bash
python projects/erp-data-migration/run_demo.py --rows 1000 --seed 42 --output-dir /tmp/erp-demo-1000
python projects/erp-data-migration/verify_demo.py --bundle-dir /tmp/erp-demo-1000
python -m unittest discover -s projects/erp-data-migration/tests -v
```

Choose a new **nonexistent** output directory under an existing parent (use a
local temporary folder on Windows). Use `--rows 100000` and a different fresh
path for the larger fixture; the minimum baseline is three rows. The runner
calls the existing fixture, independent SQL validation, simulated migration,
dashboard, BI export, triage, retrieval evaluation, guarded local copilot and
HTML demo components. It audits the BI export and generates a read-only DAX
acceptance query, without executing DAX or fabricating a native result grid.

| Open this in the generated directory | What it demonstrates |
| --- | --- |
| `dashboard.html` | Management KPIs and site-level reconciliation |
| `migration/migration_summary.json` | Exact row, signed-unit and cent controls |
| `review_queue.csv` | Human-review prioritization |
| `copilot.html` | Offline examples with grounded evidence and abstention |
| `retrieval_evaluation.json` | Actual fixed-fixture retrieval test results |
| `bi_acceptance.json`, `acceptance_query.dax` | Offline acceptance values and user-run native-model query |
| `evidence_manifest.json` | Parameters, actual metrics and relative artifact paths with SHA-256 hashes and byte counts |

The manifest is generated from actual outputs, not static benchmark values.
The runner compares exact synthetic oracle keys with SQL exceptions and
cross-checks validation, migration, dashboard, BI and triage populations or
rule totals before publishing. Retrieval evaluation must pass, the supported
copilot must return checked review evidence, and the unsupported example
must abstain. A freshly audited BI export supplies the query and expected
scenario/metric-cell counts; native execution is explicitly `not_run`.
The manifest indexes every generated file except itself. For the same seed
and row count, the bundle is deterministic within the same implementation
and environment, independent of output location.

All processing occurs in disposable sibling staging. An existing output
(including symlinks) is never overwritten. After successful processing,
publication reserves a fresh directory exclusively and copies each artifact
without overwriting; the manifest is written last. Ordinary failures remove
staging and any files created during publication. Publication is not an
atomic directory transaction: wait for a successfully completed run and
manifest before reading, and do not write into the destination during creation.
An abruptly killed process can leave incomplete output; choose a fresh path
rather than trusting a partial directory. No generated bundle, credentials,
network calls, native BI results or employer data are committed by the runner.
Test results are reported separately by the unit/integration suite.

### Independently check a received bundle

Run the verifier above against an existing, completed bundle without
regenerating anything or importing the demo runner. It checks the completed
version-1 manifest, unique canonical relative paths, file inventory, byte
counts and streaming SHA-256 hashes. Missing or extra files, changed bytes,
invalid manifests, symlinks and special files fail with a nonzero exit code.
A successful command reports the actual verified artifact and byte counts
as JSON; it does not create or alter any files. Empty directories are ignored.

This is an integrity check against an **unsigned** manifest, not proof of
authorship or business correctness: someone who replaces both the files and
their manifest could pass the check. It assumes a stable local directory
(no concurrent writes) and does not execute Power BI DAX or claim native
execution. Keep an independently trusted manifest for stronger provenance.

## Day 1: reproducible test data

Run from the repository root using Python 3.10+ (standard library only):

```bash
python projects/erp-data-migration/generate_data.py --rows 1000 --seed 42 --output-dir /tmp/erp-inventory-demo
python -m unittest discover -s projects/erp-data-migration/tests -v
```

Choose a fresh output directory for each run. Generated CSVs are fixtures, not
source-controlled artifacts.

| File | Purpose | Rows for the command above |
| --- | --- | ---: |
| `clean_inventory.csv` | Valid reference stock positions | 1,000 |
| `legacy_inventory.csv` | Simulated legacy data with intentional defects | 1,010 |
| `expected_issues.csv` | Exact row-level ground truth for validation | 30 |

Each clean inventory row represents a unique item/site/warehouse position,
with a surrogate record ID, on-hand quantity, EUR unit cost, unit of measure
and synthetic last-update date. An item's unit cost is consistent across
its stock positions. The generator injects one distinct set of missing item
codes, one set of negative quantities, and appends a set of exact duplicate
records. Each set contains `max(1, rows // 100)` defects. The issue manifest
uses 1-based **data row** numbers (excluding the CSV header); for a
duplicate, the flagged row is the extra occurrence. Negative quantities
are defined as invalid in this simplified model, not in every real ERP.

The clean inventory and expected issue manifest are test oracles. The
validation pipeline inspects the legacy CSV independently. The tests compare
detected exceptions to this ground truth; production data has no such oracle.

## Day 2: SQL staging and data quality gate

From the repository root, after generating the fixtures above:

```bash
python projects/erp-data-migration/validate_inventory.py --input /tmp/erp-inventory-demo/legacy_inventory.csv --output-dir /tmp/erp-inventory-reports
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The Python CLI checks the CSV schema and stages the data in an in-memory
SQLite database. [SQL validation rules](sql/validation.sql) then detect the
three seeded defect classes independently of the test oracle:

| Rule | Business risk | Detection |
| --- | --- | --- |
| Missing item code | Stock cannot be matched to the item master | Blank or whitespace-only item code |
| Negative quantity | Invalid stock in this simplified case study | Integer quantity below zero |
| Duplicate record | Inflated stock counts on migration | Additional occurrence of a record ID, ordered by source row |

The source CSV is never changed. The CLI writes two reproducible files in a
fresh report directory:

- `inventory_exceptions.csv`: one record per failed rule, containing the source
  data row number, record ID, issue code and field.
- `validation_summary.json`: source, accepted and rejected row counts, total
  rule failures and counts by rule (including zero counts).

A row can have multiple exceptions; rejected rows are counted distinctly.
Accepted means passing these three checks, not certified ready for migration.
The validator does not repair records, verify foreign keys, validate dates or
costs, or load a target ERP. Duplicate detection uses the synthetic surrogate
ID, not a production composite business key. Non-integer or out-of-range quantities,
missing IDs and malformed CSV structure fail the batch rather than being
silently converted or accepted.

### Reproducible validation results

Generate a larger fixture in a new directory:

```bash
python projects/erp-data-migration/generate_data.py --rows 100000 --seed 42 --output-dir /tmp/erp-inventory-100k
python projects/erp-data-migration/validate_inventory.py --input /tmp/erp-inventory-100k/legacy_inventory.csv --output-dir /tmp/erp-inventory-100k-reports
```

| Metric | 1,000 clean baseline | 100,000 clean baseline |
| --- | ---: | ---: |
| Incoming records | 1,010 | 101,000 |
| Accepted records | 980 | 98,000 |
| Rejected records | 30 | 3,000 |
| Missing item codes | 10 | 1,000 |
| Negative quantities | 10 | 1,000 |
| Additional duplicate records | 10 | 1,000 |

The automated tests compare the **exact row, ID, rule and field** of every
detected exception with the fixture manifest at both scales. All seeded rule
failures were detected with no extra exceptions on those fixtures. This is
controlled synthetic evidence, not a claim about real-world detection accuracy.
Tests also cover overlapping exceptions, multiple duplicates, clean and empty
input, malformed data, repeatability and output overwrite protection.

## Day 3: simulated ERP migration and reconciliation

From the repository root, after generating the fixtures above:

```bash
python projects/erp-data-migration/migrate_inventory.py --input /tmp/erp-inventory-100k/legacy_inventory.csv --output-dir /tmp/erp-migration-100k
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The migration reuses the Day 2 SQL rules directly on the legacy CSV, not the
test oracle or a previously exported exception report. The [migration SQL](sql/migration.sql)
defines a source financial staging table, a quarantine population, an
explicit target schema, a target mapping and site-level reconciliation
views. Eligible rows are inserted into an in-memory SQLite target table;
quarantined records are retained for review, not repaired.

| Legacy field | Simulated target field |
| --- | --- |
| `record_id` | `inventory_id` (unique) |
| `site_code` | `plant_code` |
| `warehouse_code` | `storage_location` |
| `item_code` | `sku` |
| `quantity_on_hand` | `on_hand_units` |
| `unit_cost_eur` | `unit_cost_cents` (exact integer conversion) |
| Quantity × unit cost | `stock_value_cents` |
| `uom`, `last_updated` | `stock_uom`, `source_last_updated` |

Both populations retain the source data-row ordinal for traceability. The CLI
produces four deterministic artifacts (generated locally, not committed):

- `target_inventory.csv`: mapped rows loaded into the simulated target.
- `quarantine_inventory.csv`: one entry per rejected source row, with source
  fields, financial values and all failed rules in a semicolon-separated list.
- `site_reconciliation.csv`: source, target and quarantine counts, signed
  quantities and stock valuations in EUR cents, plus three variance columns.
- `migration_summary.json`: the same reconciliation totals across sites.

### Financial and migration controls

For record count, signed stock quantity and stock valuation separately:

```text
As-received source = Simulated target + Quarantine
Variance = Source - Target - Quarantine = 0
```

This includes erroneous quantities and duplicate values **as received** in the
source; the quarantine is not a financial adjustment or certified inventory.
The pipeline validates all unit costs (nonnegative decimal EUR, up to two
decimal places), calculates quantities and valuations using exact integer
arithmetic and rejects inputs that could overflow SQLite's integer aggregates.
Malformed costs fail the whole batch even for rows already flagged by a
data-quality rule. There is no silent rounding or defaulting to zero.
It fails on any site-level or total imbalance, and also compares every
mapped target field with eligible staging rows in both directions to catch
offsetting errors that totals alone might hide. Reports are written only after
these checks pass. Use a fresh output directory for each run.

### Verified run (seed 42, 100,000 clean baseline rows)

| Measure | As-received source | Simulated target | Quarantine | Variance |
| --- | ---: | ---: | ---: | ---: |
| Rows | 101,000 | 98,000 | 3,000 | 0 |
| Signed units | 250,216,368 | 245,190,576 | 5,025,792 | 0 |
| Stock value (EUR cents) | 30,983,680,411,556 | 30,355,480,506,439 | 628,199,905,117 | 0 |

All four synthetic sites reconcile exactly. These amounts are deliberately
fictional fixture values, not actual inventory, savings, employer results,
or a measurement of production-scale financial exposure. Zero variance is
a partition consistency check, not proof that all underlying stock is valid.

Tests independently compare the exact target and quarantine fields and site
totals to the generated test oracle at 1,000 and 100,000 baseline rows. They
also cover overlapping rules, bad costs, integer overflow, empty/clean/all-
rejected batches, deliberately tampered target records, repeatability and
overwrite protection. No external ERP connection, master-data validation,
general-ledger posting or actual production cutover is performed. The toy
field mapping is fixed, not a configurable enterprise mapping framework.

## Day 4: migration control dashboard

Generate a standalone HTML dashboard from the Day 3 report directory:

```bash
python projects/erp-data-migration/build_dashboard.py --reports-dir /tmp/erp-migration-100k --output /tmp/erp-dashboard-100k.html
python -m unittest discover -s projects/erp-data-migration/tests -v
```

Open the new HTML file in a browser. No server, network access, JavaScript,
external libraries or Power BI installation are required. The dashboard uses
three report artifacts: `migration_summary.json`, `site_reconciliation.csv`
and `quarantine_inventory.csv`. The output is not committed; regenerate it
locally using the commands above. Choose a new output filename for each run.

| Management question | Metric / control |
| --- | --- |
| How much inventory was loaded? | Source, target and quarantine counts; load rate = target / source |
| Which sites need investigation? | Site-level counts, load rates and reconciliation status |
| What caused quarantine? | Counts by rule, plus rule failures vs distinct rejected records |
| Do records and financial totals reconcile? | Source, target, quarantine and variance for rows, signed units and exact EUR values, including expandable site detail |

The report corroborates the summary against all site totals and reconstructs
quarantine counts, signed units and stock valuations by site from the
quarantine CSV. It validates schemas, unique source ordinals, known issue
codes, monetary arithmetic and all reported partition variances; it refuses
inconsistent reports and existing output files. Site labels are HTML-escaped
and monetary displays use exact integer cents, not floating-point conversion.

### Reproducible dashboard results (seed 42)

| KPI | 1,000 clean baseline | 100,000 clean baseline |
| --- | ---: | ---: |
| Incoming records | 1,010 | 101,000 |
| Loaded records | 980 | 98,000 |
| Quarantined records | 30 | 3,000 |
| Load rate | 97.03% | 97.03% |
| Quarantine rule failures | 30 | 3,000 |
| Sites with nonzero reported reconciliation variance | 0 | 0 |

Rule-failure counts may exceed rejected-row counts when multiple rules apply
to the same record; the exception bars use quarantined rows as their
denominator. An empty batch shows load rate as N/A. Tests cover both fixture
scales, overlapping reasons, empty and all-rejected inputs, malformed or
inconsistent reports, signed valuations, deterministic output, escaping and
overwrite protection.

This is a portable BI-style HTML report, not a native Power BI dashboard.
It checks consistency of the three report artifacts, not every underlying
source/target field or migration readiness. Zero variance is not proof of
real inventory accuracy. Amounts are fictional and not employer results,
savings or certified financial exposure. The report is intentionally offline
and displays aggregates rather than raw inventory record IDs.

## Day 5: Power BI-ready analytical model

Export four relational CSV tables from the completed Day 3 report folder:

```bash
python projects/erp-data-migration/export_bi_model.py --reports-dir /tmp/erp-migration-100k --output-dir /tmp/erp-bi-model-100k
python -m unittest discover -s projects/erp-data-migration/tests -v
```

Choose a fresh output directory. The exporter validates the three
dashboard input artifacts before writing the four tables.

| CSV | Purpose |
| --- | --- |
| `dim_site.csv` | Unique snapshot site keys, plant codes and labels |
| `dim_rule.csv` | Supported data-quality rule codes and labels |
| `fact_migration.csv` | Site-level migration counts, signed units, EUR cents and variances |
| `fact_exceptions.csv` | Rule occurrences by site, including zero counts |

See the [Power BI model and KPI guide](powerbi/model.md) for table grain,
import types, single-direction relationships, proposed DAX measures, report
layout and interactive acceptance checks. Site keys are run-local; use one
completed migration snapshot at a time. Both fact tables share the site
dimension, while the rule dimension filters only exceptions. Counts of
rule occurrences are not counts of distinct rejected records.

The 100,000-baseline reproducible fixture yields four site dimension rows,
three rule dimension rows, four migration fact rows and twelve site-rule
fact rows. It retains 101,000 source, 98,000 loaded and 3,000 quarantined
records, 97.03% load rate and zero row, quantity and cent variance. The test
suite independently compares site-level metrics and exception counts against
the fixture oracle at both baseline sizes, including overlapping rules,
signed quantities, empty or fully rejected batches and malformed reports.

Generated CSVs are not committed. This is a validated Python export and
documented model design, not an installed Power BI model or PBIX. The DAX,
relationships and visuals require validation in Power BI Desktop. No
proprietary employer data or production results are included.

## Day 6 (part 1): prioritized exception review

Create a deterministic human-review queue from an already reconciled migration:

```bash
python projects/erp-data-migration/prioritize_exceptions.py --reports-dir /tmp/erp-migration-100k --output /tmp/erp-exception-queue.csv
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The queue has exactly one row per quarantined source ordinal, preserving
its site, all reported rule codes, and signed and absolute synthetic inventory
value in EUR cents. The ranking policy is deliberately transparent:

1. More distinct failed rules first (multi-rule rows before single-rule rows).
2. Larger absolute stock value first within equal rule counts.
3. Ascending source ordinal resolves ties reproducibly.

This is an illustrative review policy, not a financial risk model: a signed
negative value stays negative, absolute value is a sorting proxy rather than
a loss forecast, and priority never authorizes repair, loading or release.
Someone reviewing a real migration would need verified operational priorities
and business-owner approval. The tool validates one completed snapshot of
the three existing report artifacts before writing a fresh output; it does not
recheck the original input or target. It does not disclose record IDs in the
queue, and generated CSVs remain local. The JSON CLI summary distinguishes
distinct quarantined rows, rule occurrences and single/multi-rule counts.

The seed-42 100,000-baseline fixture produces 3,000 queue rows, all single-rule
by construction, with 1,000 occurrences of each supported rule. Overlapping
rules, empty/clean and all-rejected runs, deterministic order, negative
valuations, malformed reports and overwrite protection are tested separately.

## Day 6 (part 2): evidence-grounded exception investigation

Retrieve the locally documented rules and human-review guidance:

```bash
python projects/erp-data-migration/retrieve_exception_evidence.py --query "How should I investigate missing item code?"
python projects/erp-data-migration/retrieve_exception_evidence.py --query "DUPLICATE_RECORD;NEGATIVE_QUANTITY"
python -m unittest discover -s projects/erp-data-migration/tests -v
```

[The versioned exception playbook](knowledge/exception_playbook.json) covers all
three existing SQL rules and references the [validation source](sql/validation.sql).
Each result returns a rule code, source, rule definition and suggested
human-review steps. The rule definitions describe the implemented toy
validation model; the review steps are illustrative proposals rather than
authoritative SAP/Oracle documentation or employer policy.

The module matches exact codes and aliases (including combinations copied
from the triage queue), with a deliberately bounded set of natural-language
review-question patterns. It returns explicit JSON `unsupported` with no
evidence and exit status 2 when the complete question cannot be matched.
It validates the schema, all supported codes and alias ambiguity, rejecting
unknown or malformed playbook entries.

This is deterministic local retrieval, not a RAG/LLM deployment, semantic
search, autonomous agent, actual record investigation or repair. It uses no
network, API credentials, raw employer records or third-party models and
does not alter quarantine or migration reports. A later grounded assistant
could consume this versioned evidence, with additional tests and human
authorization before any operational action. The supported grammar is
intentionally narrow (e.g. "what is", "explain", "how do I review"),
not a general natural-language understanding system.

## Day 7 (part 1): retrieval evaluation

Run the versioned, hand-labelled [evaluation fixture](knowledge/retrieval_eval_cases.json)
from the repository root:

```bash
python projects/erp-data-migration/evaluate_retrieval.py
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The evaluator reports per-case and per-category pass/fail, status accuracy,
exact rule-set accuracy, evidence validity, micro-averaged rule precision
and recall, and unsafe non-abstentions on clearly unsupported queries.
The fixture covers exact codes, aliases, bounded review questions,
multiple or repeated rules, unknown/mixed topics and attempted requests
outside the review scope. Labels are authored independently of the
retriever output; rule definitions and review steps must be nonempty and
cite the expected SQL source. The metric does not establish semantic
truth of arbitrary text or validate the accuracy of real ERP advice.

On this fixed fixture, the current deterministic retriever passed
24/24 cases (15 supported, 9 unsupported), with exact rule-set and
status accuracy of 1.0, valid evidence rate of 1.0, micro precision and
recall of 1.0, and 0 unsafe non-abstentions. These are **synthetic,
in-scope benchmark results, not production or LLM accuracy**. Deliberately
drifted test providers verify that incorrect rules, citations, duplicates
and unsafe answers cause failures even when some metrics remain perfect.
The CLI exits 1 for a failing evaluation and 2 for an invalid fixture.

## Day 7 (part 2): evidence-grounded review copilot prototype

Run the offline demonstration from the repository root:

```bash
python projects/erp-data-migration/erp_review_copilot.py --query "DUPLICATE_RECORD;NEGATIVE_QUANTITY"
python projects/erp-data-migration/erp_review_copilot.py --query "negative inventory and expired batch"
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The prototype retrieves the complete supported topic before invoking an
injectable provider. A provider receives the bounded question and a deep
copy of the retrieved synthetic rule excerpts. The provider may prioritize
rules and select one or more numbered focus steps per rule, using this
strict response contract (illustrative single-rule selection):

```json
{
  "selections": [
    {
      "rule_code": "NEGATIVE_QUANTITY",
      "source": "sql/validation.sql#inventory_exceptions",
      "focus_step_numbers": [1]
    }
  ]
}
```

Only retrieved rule codes, citations and valid one-based step numbers
are accepted. Every retrieved rule must be included exactly once. Unknown
fields, free-text claims, invalid citations, missing/duplicate rule
coverage and invalid step selectors block the complete response. The
copilot renders the definition, selected focus steps and the **entire
original review checklist** directly from checked local evidence; the
provider cannot rewrite evidence or remove human approval steps. An
unsupported or mixed unsupported question bypasses the provider. Invalid
knowledge or provider failure produces a blocked result with no review
output. No error details from the provider are echoed.

The CLI uses only the deterministic local demo provider. Its exit
codes are 0 (review ready), 2 (unsupported), or 3 (blocked). It has no
model API calls, credentials, database write tools or deployment. Python
callers can inject a mock provider through `review_exception(query, provider)`;
the interface checks provider **outputs**, not the side effects or
trustworthiness of arbitrary provider code. A future live model integration
would require separately designed transport, input controls, cost/privacy
review, evaluation, and explicit human authorization. This is a local
guardrail prototype, not a deployed LLM, autonomous agent, actual record
investigation or automated correction.

## Day 8 (part 1): interactive offline copilot demo

Generate a self-contained HTML file from the repository root:

```bash
python projects/erp-data-migration/build_copilot_demo.py --output /tmp/erp-review-demo.html
python -m unittest discover -s projects/erp-data-migration/tests -v
```

Choose a fresh HTML filename in an existing directory and open it locally
in a browser. Expand one of seven supported nonempty combinations of the
three existing validation rule codes, or the eighth scenario (a known topic
mixed with an unsupported topic). Results are generated at build time by
the actual local copilot, not hardcoded example answers. Each supported
scenario displays the query, checked rule definition, repository SQL
citation, selected focus steps and the **complete** human-review checklist.
The unsupported scenario displays the reason, without review steps.
A blocked or incomplete result aborts generation rather than displaying
a partial report.

The responsive page uses native HTML disclosure controls, no JavaScript,
external assets, model API, network transport or free-form input. Evidence
text is HTML-escaped. The output is generated locally and not committed;
the tool refuses to overwrite an existing file. There is no ability to
approve, alter, repair, load or release a record. The demo is an illustrative,
precomputed interface, not a deployed agent or a live inference service.

## Day 8 (part 2): recruiter-facing case study

The [case study](CASE_STUDY.md) summarizes the business problem, architecture,
control decisions, reproduced metrics, exact local commands and a five-minute
walkthrough. It distinguishes simulated results from production outcomes and
records limitations and realistic next steps.

## Day 9: BI semantic acceptance audit

Run the new [offline acceptance audit](audit_bi_model.py) after exporting the
four BI tables, using the same completed migration report as the independent
reference:

```bash
python projects/erp-data-migration/audit_bi_model.py --reports-dir /tmp/erp-migration-100k --model-dir /tmp/erp-bi-model-100k --output /tmp/erp-bi-acceptance-100k.json
python -m unittest discover -s projects/erp-data-migration/tests -v
```

The audit rejects malformed schemas, missing/duplicate/orphan keys, absent
zero-count fact rows, mismatched site totals (including exact cents) and
incorrect exception counts even when grand totals still reconcile. It
generates a deterministic JSON matrix of expected measures for all sites,
individual sites, representative multi-site selections, single/multiple
rules and empty filter contexts. The seed-42 four-site fixtures produce
42 scenarios each at the 1,000 and 100,000 baseline sizes; test cases also
cover empty and fully rejected batches, weighted rates and overlapping
exceptions (200% occurrences per quarantined row).

See [the BI guide](powerbi/model.md#5-offline-acceptance-matrix-for-the-imported-csv-snapshot)
for how to compare the values with Power BI Desktop. This is a Python
reference audit of CSVs, not executed DAX or a deployed semantic model.
No report artifacts are committed; the tool protects existing output
files and reads only completed synthetic reports.

## Day 10: Power BI acceptance query and result verifier

Generate a single `EVALUATE` query against the installed Desktop measures,
using a freshly audited snapshot (the same reports and BI model from Day 9):

```bash
python projects/erp-data-migration/powerbi_acceptance_exchange.py generate --reports-dir /tmp/erp-migration-100k --model-dir /tmp/erp-bi-model-100k --output /tmp/erp-bi-query.dax
```

Run the query yourself in DAX Query View after importing the CSVs and creating
all documented measures and relationships. Copy the full result grid and
save as UTF-8 tab-delimited text; then compare against the original audit:

```bash
python projects/erp-data-migration/powerbi_acceptance_exchange.py verify --reports-dir /tmp/erp-migration-100k --model-dir /tmp/erp-bi-model-100k --results /tmp/erp-bi-grid.tsv --output /tmp/erp-bi-verified.json
python -m unittest discover -s projects/erp-data-migration/tests -v
```

See the [acceptance exchange workflow](powerbi/model.md#6-native-model-acceptance-exchange-user-run)
for exact copying/formatting instructions. The verifier requires all 42 scopes
for the four-site baseline, checks 714 metric cells (whole numbers exactly;
percentages at two decimal places; BLANK distinct from zero), and rejects
stale, malformed, incomplete, duplicate or mismatching grids. The query
references existing measures instead of redefining them, tests rule-filter
isolation and distinguishes cleared filters from empty matching scopes.
The audit fingerprint helps prevent mixing snapshots, but cannot certify
provenance. Python verifies deliberately simulated result grids, not DAX
execution. Native Desktop validation is a user-run milestone; no generated
query, grid, PBIX or verification report is committed.

## Next milestones (planned, not implemented)

1. Measured live-model integration with privacy and cost controls, separately from the offline prototype.
2. Interactive Power BI Desktop import and report validation.

This is a fictional simulation, not an actual migration, commercial product,
or claim about an employer's results. The implementation and tests were
created with AI assistance under the portfolio owner's direction; review
and independent understanding are encouraged.

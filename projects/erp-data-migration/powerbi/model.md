# Power BI-ready ERP migration model

**Scope:** one validated, fictional migration snapshot. The exporter creates
four UTF-8 CSVs for importing into Power BI Desktop or another analytical
engine. It does not create a PBIX, deploy a semantic model to the Power BI
service, or execute DAX. All figures represent synthetic inventory, not Flex
results, financial savings, or certified business balances.

## 1. Generate a reproducible snapshot

From the repository root, run the following using Python 3.10+ and fresh
paths. On Windows choose corresponding local paths instead of `/tmp`.

```bash
python projects/erp-data-migration/generate_data.py --rows 100000 --seed 42 --output-dir /tmp/erp-bi-data
python projects/erp-data-migration/migrate_inventory.py --input /tmp/erp-bi-data/legacy_inventory.csv --output-dir /tmp/erp-bi-reports
python projects/erp-data-migration/export_bi_model.py --reports-dir /tmp/erp-bi-reports --output-dir /tmp/erp-bi-model
```

The exporter validates the same three report artifacts used by the standalone
dashboard. It groups known rule occurrences by plant and reconciles the
exported facts against the validated totals. It requires a completed migration
run; do not modify input artifacts while exporting. It refuses to overwrite an
existing output directory. Generated CSVs are local artifacts, not committed.

## 2. Table grain and keys

| File / logical table name | Grain | Key / attributes |
| --- | --- | --- |
| `dim_site.csv` / DimSite | One row per plant in the snapshot | `site_key` unique integer; `plant_code` original text; `site_label` unique readable label |
| `dim_rule.csv` / DimRule | One row per supported rule | `rule_code` unique text; `rule_label` |
| `fact_migration.csv` / FactMigration | One row per plant | `site_key`; source, target and quarantine counts, signed units and integer EUR cents; three variance columns |
| `fact_exceptions.csv` / FactExceptions | One row per plant and rule, including zero failures | Composite key (`site_key`, `rule_code`); `issue_occurrences` |

No raw inventory or record identifiers appear in the model. Site keys are
assigned in sorted plant-code order and are deterministic **within the
snapshot**. They are not durable cross-batch identifiers; never append
independently generated snapshots using these keys. A multi-batch model would
need a durable site master and batch dimension.

Use two shared dimension-to-fact paths, not a join between the fact tables:

```mermaid
erDiagram
    DimSite ||--o{ FactMigration : filters
    DimSite ||--o{ FactExceptions : filters
    DimRule ||--o{ FactExceptions : filters
```

The migration fact currently has exactly one row per site; set the model
relationship to one-to-many (single direction) even though each site has one
fact row in this snapshot. This keeps the dimension-to-fact filter path
consistent. Do not use bidirectional filtering or join facts on plant, which
would replicate migration totals across rules.

### Import and configure in Power BI Desktop

1. **Get data → Text/CSV** for each of the four CSV files. Select UTF-8 and
   comma delimiter, choose Transform Data, and rename queries to the logical
   table names shown above.
2. Explicitly set data types in Power Query, replacing automatic detection:
   `site_key`, all migration metrics and `issue_occurrences` = Whole Number
   (64-bit integers); `plant_code`, `site_label`, `rule_code`, `rule_label`
   = Text. Keep EUR cents as integers; do not convert the raw cents to a
   floating-point decimal. Use the site label for slicers (it disambiguates
   blank or case-variant site codes). Import CSV text as text rather than
   using a spreadsheet application that may interpret formulas.
3. Close & Apply. In Model view remove any inappropriate auto-detected
   relationships. Create these three active, single-direction relationships:

| From (one) | To (many) |
| --- | --- |
| DimSite[site_key] | FactMigration[site_key] |
| DimSite[site_key] | FactExceptions[site_key] |
| DimRule[rule_code] | FactExceptions[rule_code] |

4. Hide technical keys from Report view as desired. Add the following measures
   individually via New Measure, not as calculated columns. Save your own
   local PBIX after validating the results.

## 3. Proposed DAX measures

The formulas have not been executed in Power BI. They use additive site
facts and ratio-of-sums (not an unweighted average of plant percentages).
`COALESCE` displays zero on empty counts, while `DIVIDE` returns blank on a
zero denominator. Create each measure separately.

```dax
Source Rows = COALESCE(SUM(FactMigration[source_rows]), 0)
Loaded Rows = COALESCE(SUM(FactMigration[target_rows]), 0)
Quarantined Rows = COALESCE(SUM(FactMigration[quarantine_rows]), 0)
Load Rate = DIVIDE([Loaded Rows], [Source Rows])
Quarantine Rate = DIVIDE([Quarantined Rows], [Source Rows])
Row Variance = [Source Rows] - [Loaded Rows] - [Quarantined Rows]
```

Format the two rate measures as Percentage, two decimal places. For an empty
snapshot they should display blank, not 0% or 100%.

```dax
Source Units = COALESCE(SUM(FactMigration[source_units]), 0)
Loaded Units = COALESCE(SUM(FactMigration[target_units]), 0)
Quarantined Units = COALESCE(SUM(FactMigration[quarantine_units]), 0)
Quantity Variance = [Source Units] - [Loaded Units] - [Quarantined Units]

Source Value Cents = COALESCE(SUM(FactMigration[source_value_cents]), 0)
Loaded Value Cents = COALESCE(SUM(FactMigration[target_value_cents]), 0)
Quarantined Value Cents = COALESCE(SUM(FactMigration[quarantine_value_cents]), 0)
Value Variance Cents = [Source Value Cents] - [Loaded Value Cents] - [Quarantined Value Cents]
Source Value EUR = DIVIDE([Source Value Cents], 100)
Loaded Value EUR = DIVIDE([Loaded Value Cents], 100)
Quarantined Value EUR = DIVIDE([Quarantined Value Cents], 100)
```

Reconciliation uses whole-number cents; display-only EUR measures can incur
Power BI numeric rounding at large magnitudes. Format them as EUR with two
decimals. Cross-check exact values in cents, not rounded currency visuals.

```dax
Rule Occurrences = COALESCE(SUM(FactExceptions[issue_occurrences]), 0)
Occurrences per Quarantined Row = DIVIDE([Rule Occurrences], [Quarantined Rows])
Sites With Variance =
    COALESCE(
        COUNTROWS(
            FILTER(
                FactMigration,
                FactMigration[row_variance] <> 0
                    || FactMigration[quantity_variance] <> 0
                    || FactMigration[value_variance_cents] <> 0
            )
        ),
        0
    )
```

**Important filter semantics:** DimSite filters both facts; DimRule filters
only FactExceptions. Selecting a rule deliberately does not change overall
source, loaded or quarantined counts. The denominator for occurrences per
quarantined row is **all distinct quarantined rows at the selected sites**,
not rows matching the selected rules. Selecting multiple rule categories can
count the same quarantined row multiple times; this ratio can exceed 100%.
When selecting exactly one rule, the ratio is that rule's incidence among all
quarantined rows at the selected sites. This aggregate model cannot compute
the distinct rows satisfying any combination of selected rules, because
raw record identifiers are not exported.

The exporter rejects failed reconciliation rather than reporting an
unbalanced run. Thus Sites With Variance is zero for successfully exported
snapshots; it is a consistency check, not an independent readiness claim.

## 4. Report layout and acceptance checks

- **Overview:** Source Rows, Loaded Rows, Quarantined Rows, Load Rate.
- **Site comparison:** by DimSite[site_label], show row counts and load rates;
  click a site to filter both facts.
- **Exception analysis:** rule occurrence counts by DimRule[rule_label],
  with a tooltip explaining overlapping failures.
- **Reconciliation:** source, target and quarantine signed quantities and
  EUR amounts, plus variance measures. Zero means the reported partition
  reconciles, not that every inventory record is valid.

For seed 42 the expected totals are:

| Metric | Baseline 1,000 | Baseline 100,000 |
| --- | ---: | ---: |
| Source rows | 1,010 | 101,000 |
| Loaded rows | 980 | 98,000 |
| Quarantined rows | 30 | 3,000 |
| Load rate (rounded) | 97.03% | 97.03% |
| Rule occurrences | 30 | 3,000 |
| DimSite / FactMigration rows | 4 / 4 | 4 / 4 |
| DimRule / FactExceptions rows | 3 / 12 | 3 / 12 |
| Row / quantity / cents variance | 0 / 0 / 0 | 0 / 0 / 0 |

At baseline 100,000 the source valuation is 30,983,680,411,556 cents,
loaded valuation 30,355,480,506,439 cents, quarantine valuation
628,199,905,117 cents. These intentionally fictional values reconcile
exactly. Test a site filter; check that a rule filter changes occurrences but
not migration counts. In an overlap fixture, two quarantined records can
produce four rule failures; the occurrence-to-quarantine ratio is 200% when
all rules are included.

Python tests verify export schema, keys, referential integrity, per-site
totals and rule counts against independent fixture oracles, and handle empty
and overlap scenarios. They also check that malformed or inconsistent input
cannot generate a new model and that repeated runs produce byte-identical
output. Power BI import, relationships, DAX evaluation and report layout
require separate interactive validation.

## 5. Offline acceptance matrix for the imported CSV snapshot

After exporting, run the independent acceptance CLI against the saved CSVs
and the completed migration report:

```bash
python projects/erp-data-migration/audit_bi_model.py --reports-dir /tmp/erp-bi-reports --model-dir /tmp/erp-bi-model --output /tmp/erp-bi-acceptance.json
```

Omit `--output` to print the deterministic JSON to stdout. Use a fresh
output filename; a failed validation exits nonzero and does not create an
acceptance matrix. The audit reads the actual exported tables (not the
exporter's in-memory model) and validates their headers, integer types,
snapshot key mapping, unique fact grain, referential integrity and complete
site-rule grid, including zero occurrence counts. Each site metric is
compared in exact units and cents against the validated reconciliation;
every site-rule count is compared against the quarantine evidence. This
detects offsetting errors even if aggregate totals still reconcile.
Both input directories must contain one completed migration run, without
concurrent writers. Raw source and target inventory are not required.

Use `scenarios` to cross-check a local Power BI report after import:

| Scope | Expected check |
| --- | --- |
| `all_sites`, `all_rules` | All-site ratio of sums and exact counts, units, cents |
| `site_<key>`, `all_rules` | Both facts respect the selected plant |
| `first_two_sites` (when at least three sites) | Weighted multi-site percentages, not mean of site rates |
| Any site scope with one rule, or `first_two_rules` | Rule occurrences change; migration totals and denominator stay unchanged |
| `no_sites`, `no_rules` | Empty selections return zero additive counts; rates with zero denominator are null |

For the four-site seed-42 snapshot, the 42 scenarios cover seven site
scopes and six rule scopes. The full-batch result must match the table in
section 4; for the 100,000 baseline, selecting a single rule gives 1,000
occurrences while the denominator remains 3,000 quarantined records
(33.33%). The overlap fixture yields 200.00% for all rules. Rates are
two-decimal display strings, and JSON null means the corresponding DAX
rate should be blank, not zero. The `no_sites` and `no_rules` cases
model filter contexts with no matching dimension rows, not a cleared
slicer (which normally means all values). The matrix intentionally does
not estimate distinct quarantined records matching selected rules.

This is an offline reference, **not execution of the actual DAX measures**.
No guarantee is made about Power BI import settings, visuals, relationship
configuration, or service deployment. Native Desktop validation remains
a manual follow-up. Generated JSON and CSVs remain local artifacts.

## 6. Native-model acceptance exchange (user-run)

Install the model and measures in sections 2–3 first. The following CLI
creates a single read-only DAX Query View query, then verifies a grid copied
from a local Desktop session against the offline audit. Both commands redo
the audit on the same completed reports and four CSVs; they do not trust a
hand-edited expected-results file.

```bash
python projects/erp-data-migration/powerbi_acceptance_exchange.py generate --reports-dir /tmp/erp-bi-reports --model-dir /tmp/erp-bi-model --output /tmp/erp-bi-query.dax
```

1. Open the **same snapshot** in Power BI Desktop and create all measures
   from section 3. Use whole-number, unscaled formats with no separators for
   count, unit and cents measures. Do not use the display-only EUR measures
   as reconciliation inputs. The query checks 17 metrics, not visual layout
   or the three display-only EUR conversions.
2. In [DAX Query View](https://learn.microsoft.com/en-us/power-bi/transform-model/dax-query-view),
   open a new query tab, paste the generated DAX file and select Run. Do not
   overwrite any model measure. The generated `EVALUATE`/`UNION` query uses
   `ROW`/`CALCULATETABLE` and references existing measures instead of defining
   replacement formulas. All-site/all-rule scopes are unfiltered; selected
   keys use `TREATAS` on the corresponding dimension. Empty scopes apply an
   explicit zero-row filter rather than selecting a blank member. Neither
   the query nor the verifier changes relationships or data.
3. Use **Copy** in the results grid to copy the whole table, including the
   headers. Save the original tab-delimited text directly in a UTF-8 plain
   text file `/tmp/erp-bi-grid.tsv` (use a corresponding Windows path).
   Do not round cells, edit them, paste through Excel, or construct expected
   rows manually. The verifier also accepts CSV with `--format csv` if its
   values and headers are preserved. Bracketed DAX aliases and column/row
   reordering are supported; missing/duplicate/extra headers are not.
4. Verify the copied results locally using:

```bash
python projects/erp-data-migration/powerbi_acceptance_exchange.py verify --reports-dir /tmp/erp-bi-reports --model-dir /tmp/erp-bi-model --results /tmp/erp-bi-grid.tsv --output /tmp/erp-bi-verified.json
```

Omit `--output` to print to stdout. Output files must not already exist.
For each of the 42 scenarios in either seed-42 baseline, the verifier checks
14 integer measures exactly (including signed units and cents), plus three
rate measures formatted as two-decimal percentages using the explicit
`en-US` format locale. A DAX BLANK rate is emitted as the literal `BLANK`,
not `0.00%`. The query returns integers without applying a rounding or
conversion function; the verifier rejects blank, grouped, fractional or
scientific notation rather than silently normalizing them. If a local grid
is formatted unexpectedly, inspect the model's formats and copy the original
results again without changing their values. If a percentage disagrees, check
rounding and the underlying measure before accepting it.

The returned grid contains the audit fingerprint and site/rule scope labels.
The fingerprint binds the generated query to a specific offline acceptance
matrix and helps detect stale results; it is not a signature, nor a hash of
the actual Power BI model. The verifier requires each expected scope exactly
once, rejects mismatches (including changed denominators, even under a rule
selection), and exits nonzero without a success report on any invalid input.
A matching four-site grid reports 42 scenarios and 714 metric cells checked.
Only a genuinely copied native result, produced from the matching model,
can serve as evidence of actual measure execution. A successful comparison
is not proof of the grid's origin, comprehensive equivalence of the model,
or business readiness. Continue to inspect actual relationships, visuals,
refresh and import behavior manually.

The Python tests simulate grids from the offline audit and deliberately
corrupt them to verify rejection behavior. They do **not** run DAX or prove
that the generated query has been accepted by Desktop. Native execution is
still unverified; keep generated `.dax`, grid and JSON files local. No PBIX or
external report is produced.

Further reading: [Microsoft Learn — star schema](https://learn.microsoft.com/en-us/power-bi/guidance/star-schema)
and [DIVIDE](https://learn.microsoft.com/en-us/dax/divide-function-dax).

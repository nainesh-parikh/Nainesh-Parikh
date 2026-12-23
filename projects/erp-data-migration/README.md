# ERP Data Migration & Quality Platform

**Status: synthetic data generator and SQL validation implemented (23 December 2026).**

An independent, synthetic-data case study for manufacturing ERP inventory migration.
The business goal is to detect and quantify migration defects before target
loading, reconciliation, monitoring and business intelligence. It does not contain
Flex records, proprietary mappings, internal code, or live ERP connectivity.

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

## Next milestones (planned, not implemented)

1. Configurable field mappings, target loading and reconciliation of counts,
   quantities and stock valuation.
2. Migration monitoring, repeatable pipeline execution and BI reporting.
3. Evidence-based AI-assisted exception investigation with human review.

This is a fictional simulation, not an actual migration, commercial product,
or claim about an employer's results. The implementation and tests were
created with AI assistance under the portfolio owner's direction; review
and independent understanding are encouraged.

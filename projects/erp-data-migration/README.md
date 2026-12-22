# ERP Data Migration & Quality Platform

**Status: foundation implemented (22 December 2026).**

An independent, synthetic-data case study for manufacturing ERP inventory migration.
The business goal is to make migration defects reproducible before building SQL
reconciliation, ETL, monitoring and business intelligence. It does not contain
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

The clean inventory and expected issue manifest are test oracles. Future
validation should inspect the legacy CSV independently, then compare the
detected exceptions to this ground truth; production data has no such oracle.

## Next milestones (planned, not implemented)

1. SQL staging and validation rules; mismatch and exception reporting.
2. Configurable field mappings, target loading and reconciliation of counts,
   quantities and stock valuation.
3. Migration monitoring, repeatable pipeline execution and BI reporting.
4. Evidence-based AI-assisted exception investigation with human review.

This is a fictional simulation, not an actual migration, commercial product,
or claim about an employer's results. Initial implementation and tests were
created with AI assistance under the portfolio owner's direction; review
and independent understanding are encouraged.

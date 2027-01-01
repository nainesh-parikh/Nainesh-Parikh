# ERP migration analytics & guarded review copilot

A synthetic-data portfolio case study developed under Nainesh Parikh’s direction,
informed by experience in ERP migration, business systems and supply-chain
analytics. Implementation, tests and documentation are AI-assisted. No employer data, proprietary business rules,
internal tooling or production outcomes are used.

## Executive summary

**Business problem.** A manufacturing business consolidating stock records
into a new ERP needs more than a successful load: it needs traceable exceptions,
a reconciled inventory snapshot and an actionable review queue. Duplicate IDs,
missing item codes and unexpected negative quantities are deliberately seeded
to illustrate these risks.

**Decision supported.** Which records can pass the implemented quality checks,
which must remain quarantined, do the loaded and quarantined populations account
for the as-received source, and what should a data owner investigate next?

**Demonstrated outcome.** On a fixed seed-42 fixture of 100,000 clean baseline
rows (101,000 incoming rows after defect injection), the simulation loaded
98,000 and quarantined 3,000. Row, signed quantity and exact-cent variances
were zero at all four synthetic sites. The bounded retrieval benchmark passed
24 of 24 hand-labelled cases. The later offline BI audit covers 42 filter
scopes on each of the four-site fixtures; the result verifier was tested
against simulated grids covering 714 metric cells per fixture. These are
controlled synthetic results, not actual employer performance, independently validated production accuracy or
financial savings.

## Architecture and evidence

```text
Synthetic legacy CSV
    │
    ├── SQL quality gate ──→ Validation report
    │
    └── Simulated migration using the same SQL rules
           ├── Eligible target rows
           ├── Quarantine with source ordinals and rule codes
           └── Site and total reconciliation
                    ├── Read-only HTML management dashboard
                    ├── Power BI-ready dimension/fact CSVs
                    │        └── Offline KPI audit → DAX acceptance exchange
                    └── Prioritized exception queue
                             │  reviewer selects rule code(s)
                             ▼
                     Bounded playbook retrieval
                             ▼
                     Checked provider selectors
                             ▼
                     Complete human-review checklist
                         (no writeback or release)
```

The [fixture generator](generate_data.py) produces an independent test oracle.
The [SQL quality gate](sql/validation.sql) does not read that oracle.
The [simulated migration](migrate_inventory.py) uses the same validation rules
on the legacy input and checks the mapped target fields, not just totals.
The [dashboard](build_dashboard.py), [BI export](export_bi_model.py) and
[review queue](prioritize_exceptions.py) consume completed report artifacts.
The [BI semantic audit](audit_bi_model.py) compares the exported tables with
the migration reports and generates expected filter-scope measures. The
[acceptance exchange](powerbi_acceptance_exchange.py) generates a query against
the documented Desktop measures and compares a supplied grid with a fresh
audit; it cannot attest that DAX actually executed.
The review queue is a manual handoff: the copilot consumes rule topics, not the
queue, record-level inputs or live ERP credentials.

### Key design decisions

| Control | Implementation choice | Business rationale and remaining boundary |
| --- | --- | --- |
| Source traceability | Keep source ordinals and quarantine all records failing a rule | Reviewers can locate exceptions; there is no automated correction or release |
| Reconciliation | Signed units and exact integer EUR cents; fail on mismatches and invalid costs, including costs in quarantined rows | Avoid silent rounding, defaulting or treating quarantine as a financial adjustment |
| BI model | Site and rule dimensions; separate migration and exception facts | Prevent counting a multi-rule row as multiple rejected records; one completed snapshot at a time |
| BI acceptance | Validate imported-table grain, exact values and filter-scope reference measures; generate a query and check supplied results | Detect inconsistent exports and support user-run native model checks, without claiming native execution |
| Triage | More distinct failed rules first, then absolute stock value, then source ordinal | A transparent illustrative priority ranking, not a financial-risk score or loss forecast |
| Evidence retrieval | Match entire bounded topics and abstain on unknown or mixed unsupported requests | Avoid fabricating rule explanations |
| Copilot contract | Local provider chooses only verified codes, sources and allowed step indices; display every original step | The provider cannot omit the review checklist or authorize a correction |

See the [Power BI model and KPI design](powerbi/model.md),
[versioned rule playbook](knowledge/exception_playbook.json),
[retrieval benchmark](knowledge/retrieval_eval_cases.json) and
[guarded copilot](erp_review_copilot.py) for implementation details.

## Measured synthetic results

Migration, dashboard, BI export and retrieval results reproduced on 29 December 2026.
The offline BI acceptance exchange and local regression suite were verified
at the 31 December 2026 milestone; see the
[implementation and test evidence](https://github.com/nainesh-parikh/Nainesh-Parikh/commit/12016d4ac63d2ab069239d232946853363a3568d).

| Metric | Verified local result | Interpretation |
| --- | ---: | --- |
| As-received source records | 101,000 | Includes intentionally defective input |
| Simulated target records | 98,000 | Passed three simplified SQL rules |
| Quarantined records | 3,000 | Retained for human review |
| Load rate | 97.03% | Target rows divided by source rows |
| Quarantine rate | 2.97% | Rejected rows divided by source rows |
| Rule occurrences | 3,000 | 1,000 per rule in this fixture; other data may overlap |
| Sites with nonzero reconciliation variance | 0 of 4 | All sites accounted for the incoming amounts |
| Prioritized review queue | 3,000 rows | One per rejected source ordinal |
| BI export | 4 site, 3 rule, 4 migration, 12 exception rows | Validated export, not a deployed Power BI report |
| Bounded retrieval evaluation | 24/24 cases | 15 supported, 9 unsupported |
| Unsafe non-abstention | 0/9 unsupported cases | Specific to this synthetic test set |
| Offline BI acceptance | 42 filter scopes per four-site fixture | Python reference measures for the 1,000 and 100,000 clean baselines |
| BI result verifier | 714 metric cells per simulated result grid | Exact integer/cents, percentage and BLANK checks; not DAX execution |
| Python unit/integration suite (31 December milestone) | 105/105 tests passed | Local run, including nine exchange tests; not independent CI verification |

Exact reconciliation (cent values are deliberately fictional):

| Measure | Source | Target | Quarantine | Variance |
| --- | ---: | ---: | ---: | ---: |
| Rows | 101,000 | 98,000 | 3,000 | 0 |
| Signed units | 250,216,368 | 245,190,576 | 5,025,792 | 0 |
| Stock value, EUR cents | 30,983,680,411,556 | 30,355,480,506,439 | 628,199,905,117 | 0 |

Zero variance supports partition consistency; it does not certify real stock
accuracy, prove all defects were caught or justify an actual cutover decision.

## Reproduce the full workflow

Python 3.10+ and its standard library are sufficient. In a POSIX shell, run
from the repository root. On Windows choose equivalent fresh local paths.
All generated data and reports stay in a new local directory.

```bash
project=projects/erp-data-migration
work=$(mktemp -d)

python "$project/generate_data.py" --rows 100000 --seed 42 --output-dir "$work/source"
python "$project/validate_inventory.py" --input "$work/source/legacy_inventory.csv" --output-dir "$work/validation"
python "$project/migrate_inventory.py" --input "$work/source/legacy_inventory.csv" --output-dir "$work/migration"
python "$project/build_dashboard.py" --reports-dir "$work/migration" --output "$work/dashboard.html"
python "$project/export_bi_model.py" --reports-dir "$work/migration" --output-dir "$work/bi"
python "$project/prioritize_exceptions.py" --reports-dir "$work/migration" --output "$work/review_queue.csv"
python "$project/evaluate_retrieval.py" > "$work/retrieval_evaluation.json"
python "$project/erp_review_copilot.py" --query "DUPLICATE_RECORD;NEGATIVE_QUANTITY" > "$work/copilot_review.json"
python "$project/build_copilot_demo.py" --output "$work/copilot.html"
python "$project/audit_bi_model.py" --reports-dir "$work/migration" --model-dir "$work/bi" --output "$work/bi_acceptance.json"
python "$project/powerbi_acceptance_exchange.py" generate --reports-dir "$work/migration" --model-dir "$work/bi" --output "$work/acceptance_query.dax"
python -m unittest discover -s "$project/tests" -v
printf 'Artifacts: %s\n' "$work"
```

For the unsupported example, the CLI should exit 2 without review evidence:

```bash
rc=0
python "$project/erp_review_copilot.py" --query "negative inventory and expired batch" || rc=$?
test "$rc" -eq 2
```

### Five-minute hiring-manager walkthrough

1. Open `dashboard.html` in a local browser. Compare load rate, quarantine
   counts and site reconciliation with the tables above.
2. Inspect `migration/migration_summary.json`, `migration/site_reconciliation.csv`
   and `review_queue.csv` to see the audit trail and explicit prioritization.
3. Open `copilot.html`. Expand the two-rule scenario for negative quantity
   and duplicate record. Check the SQL citation, selected focus and complete
   original checklists. Then inspect the mixed unsupported scenario to see
   how evidence is withheld. The HTML is precomputed, not live inference.
4. Verify `retrieval_evaluation.json` and the test suite. Inspect the offline
   `bi_acceptance.json` and generated `acceptance_query.dax`. To test the
   installed measures yourself, import the validated CSVs and follow the
   [native acceptance exchange guide](powerbi/model.md#6-native-model-acceptance-exchange-user-run).
   The query and expected values alone do not validate native DAX, relationships
   or visuals.

The generated demo passed structural, evidence-integrity, escaping,
determinism and offline-resource tests. Interactive rendering in a real
browser was not verified in the 29 December test environment (the local
browser executable was unavailable).

## Next steps toward an enterprise-ready design

- Validate the model and DAX in Power BI Desktop, recording filter and
  reconciliation acceptance checks before presenting a PBIX as completed.
- Generalize the mapping, add master-data and business-key validation,
  migration batches, role-based approval and traceability requirements.
- Evaluate a separately controlled live-model provider on a larger labelled
  set. Design for privacy, timeouts, cost and abuse controls before using it
  with any real data.

The present implementation has no SAP or Oracle integration, deployed cloud
service, live LLM, financial posting, automated correction or production
cutover. The [technical project README](README.md) contains the detailed
scope and commands for each stage.

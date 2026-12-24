-- Day 3: typed financial staging, quarantine, target mapping and reconciliation.
-- Run after validation.sql. The caller validates monetary inputs and bounds
-- absolute quantity/value totals before any SQL aggregation.

CREATE TABLE source_financials (
    source_row_number INTEGER PRIMARY KEY REFERENCES inventory_staging,
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    stock_value_cents INTEGER NOT NULL
);

CREATE TABLE migration_rejected (
    source_row_number INTEGER PRIMARY KEY REFERENCES inventory_staging,
    issue_codes TEXT NOT NULL
);

CREATE TABLE inventory_target (
    source_row_number INTEGER NOT NULL UNIQUE REFERENCES inventory_staging,
    inventory_id TEXT PRIMARY KEY NOT NULL,
    plant_code TEXT NOT NULL,
    storage_location TEXT NOT NULL,
    sku TEXT NOT NULL,
    on_hand_units INTEGER NOT NULL CHECK (on_hand_units >= 0),
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    stock_value_cents INTEGER NOT NULL CHECK (stock_value_cents >= 0),
    stock_uom TEXT NOT NULL,
    source_last_updated TEXT NOT NULL
);

-- Explicit toy legacy-to-target field mapping: no employer mappings.
CREATE VIEW eligible_source AS
SELECT s.source_row_number,
       s.record_id AS inventory_id,
       s.site_code AS plant_code,
       s.warehouse_code AS storage_location,
       s.item_code AS sku,
       s.quantity_on_hand AS on_hand_units,
       f.unit_cost_cents,
       f.stock_value_cents,
       s.uom AS stock_uom,
       s.last_updated AS source_last_updated
FROM inventory_staging AS s
JOIN source_financials AS f USING (source_row_number)
WHERE NOT EXISTS (
    SELECT 1 FROM migration_rejected AS r
    WHERE r.source_row_number = s.source_row_number
);

-- One record per rejected source row; multiple reasons are retained.
CREATE VIEW quarantine_records AS
SELECT s.source_row_number, s.record_id, s.site_code, s.warehouse_code,
       s.item_code, s.quantity_on_hand, s.unit_cost_eur, s.uom, s.last_updated,
       f.unit_cost_cents, f.stock_value_cents, r.issue_codes
FROM migration_rejected AS r
JOIN inventory_staging AS s USING (source_row_number)
JOIN source_financials AS f USING (source_row_number);

-- Each population is measured independently. The source includes the
-- negative quantities and duplicates exactly as received; this is a
-- signed, as-received reconciliation, not certified financial inventory.
CREATE VIEW migration_ledger AS
SELECT s.site_code AS plant_code, 'source' AS population,
       s.quantity_on_hand AS units, f.stock_value_cents AS value_cents
FROM inventory_staging AS s
JOIN source_financials AS f USING (source_row_number)
UNION ALL
SELECT plant_code, 'target', on_hand_units, stock_value_cents
FROM inventory_target
UNION ALL
SELECT site_code, 'quarantine', quantity_on_hand, stock_value_cents
FROM quarantine_records;

CREATE VIEW site_reconciliation AS
WITH totals AS (
    SELECT plant_code,
           COUNT(CASE WHEN population = 'source' THEN 1 END) AS source_rows,
           COUNT(CASE WHEN population = 'target' THEN 1 END) AS target_rows,
           COUNT(CASE WHEN population = 'quarantine' THEN 1 END) AS quarantine_rows,
           SUM(CASE WHEN population = 'source' THEN units ELSE 0 END) AS source_units,
           SUM(CASE WHEN population = 'target' THEN units ELSE 0 END) AS target_units,
           SUM(CASE WHEN population = 'quarantine' THEN units ELSE 0 END) AS quarantine_units,
           SUM(CASE WHEN population = 'source' THEN value_cents ELSE 0 END) AS source_value_cents,
           SUM(CASE WHEN population = 'target' THEN value_cents ELSE 0 END) AS target_value_cents,
           SUM(CASE WHEN population = 'quarantine' THEN value_cents ELSE 0 END) AS quarantine_value_cents
    FROM migration_ledger
    GROUP BY plant_code
)
SELECT *,
       source_rows - target_rows - quarantine_rows AS row_variance,
       source_units - target_units - quarantine_units AS quantity_variance,
       source_value_cents - target_value_cents - quarantine_value_cents AS value_variance_cents
FROM totals;

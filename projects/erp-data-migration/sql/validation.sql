-- Staging schema and validation rules for the synthetic inventory migration.
-- Input row numbers are data-record ordinals (1-based, excluding the header).
CREATE TABLE inventory_staging (
    source_row_number INTEGER PRIMARY KEY,
    record_id TEXT NOT NULL,
    site_code TEXT NOT NULL,
    warehouse_code TEXT NOT NULL,
    item_code TEXT NOT NULL,
    quantity_on_hand INTEGER NOT NULL,
    unit_cost_eur TEXT NOT NULL,
    uom TEXT NOT NULL,
    last_updated TEXT NOT NULL
);

-- The first occurrence of a record ID is retained for duplicate checking.
-- An individual record can trigger more than one rule.
CREATE VIEW inventory_exceptions AS
WITH ranked AS (
    SELECT source_row_number, record_id,
           ROW_NUMBER() OVER (
               PARTITION BY record_id ORDER BY source_row_number
           ) AS occurrence
    FROM inventory_staging
)
SELECT source_row_number, record_id,
       'MISSING_ITEM_CODE' AS issue_code, 'item_code' AS field
FROM inventory_staging
WHERE trim(item_code, ' ' || char(9) || char(10) || char(13)) = ''
UNION ALL
SELECT source_row_number, record_id,
       'NEGATIVE_QUANTITY', 'quantity_on_hand'
FROM inventory_staging
WHERE quantity_on_hand < 0
UNION ALL
SELECT source_row_number, record_id,
       'DUPLICATE_RECORD', 'record_id'
FROM ranked
WHERE occurrence > 1;

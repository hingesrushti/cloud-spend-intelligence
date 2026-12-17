-- =============================================================================
-- 02_staging.sql — typed, cleaned, tag-mapped models + fiscal calendar
-- Fiscal year runs Feb 1 -> Jan 31 and is named for the calendar year it ends in
-- (Feb 2026 - Jan 2027 = FY2027).
-- =============================================================================

-- Fiscal calendar ------------------------------------------------------------
CREATE OR REPLACE TABLE staging.dim_date AS
WITH d AS (
    SELECT DISTINCT usage_date AS date_day FROM raw.cloud_billing_line_items
    UNION
    SELECT DISTINCT budget_month FROM raw.team_budgets
), base AS (
    SELECT
        date_day,
        CAST(DATE_TRUNC('month', date_day) AS DATE)                          AS month_start,
        YEAR(date_day) + CASE WHEN MONTH(date_day) >= 2 THEN 1 ELSE 0 END     AS fiscal_year,
        CAST(FLOOR(MOD(MONTH(date_day) + 10, 12) / 3) AS INTEGER) + 1        AS fiscal_quarter,
        DAYOFWEEKISO(date_day)                                               AS iso_day_of_week
    FROM d
)
SELECT
    date_day,
    month_start,
    fiscal_year,
    fiscal_quarter,
    'FY' || CAST(fiscal_year AS VARCHAR) || '-Q' || CAST(fiscal_quarter AS VARCHAR) AS fiscal_quarter_label,
    fiscal_year * 4 + fiscal_quarter                                         AS fiscal_quarter_seq,
    MIN(date_day) OVER (PARTITION BY fiscal_year, fiscal_quarter)            AS fiscal_quarter_start,
    iso_day_of_week,
    CASE WHEN iso_day_of_week >= 6 THEN TRUE ELSE FALSE END                  AS is_weekend
FROM base;

-- Account -> team -> org map (the "tag map") ----------------------------------
CREATE OR REPLACE TABLE staging.dim_account_team AS
SELECT
    a.account_id,
    a.account_name,
    a.cloud_provider,
    a.region,
    LOWER(TRIM(a.environment))                       AS environment,
    COALESCE(t.team, 'Unallocated')                  AS team,
    COALESCE(t.eng_org, 'Unallocated')               AS eng_org,
    COALESCE(t.product_area, 'Unallocated')          AS product_area,
    t.vp_owner,
    t.cost_center,
    a.launch_date
FROM raw.dim_account a
LEFT JOIN raw.dim_team t ON a.team = t.team;

-- Billing, enriched -----------------------------------------------------------
CREATE OR REPLACE TABLE staging.stg_billing AS
SELECT
    b.line_item_id,
    b.usage_date,
    b.cloud_provider,
    b.account_id,
    COALESCE(a.account_name, b.account_id)           AS account_name,
    b.region,
    COALESCE(a.environment, 'unmapped')              AS environment,
    COALESCE(a.team, 'Unallocated')                  AS team,
    COALESCE(a.eng_org, 'Unallocated')               AS eng_org,
    COALESCE(a.product_area, 'Unallocated')          AS product_area,
    a.cost_center,
    b.service_category,
    b.service_name,
    b.pricing_model,
    b.usage_quantity,
    b.usage_unit,
    b.list_cost_usd,
    b.net_cost_usd,
    b.list_cost_usd - b.net_cost_usd                 AS discount_usd
FROM raw.cloud_billing_line_items b
LEFT JOIN staging.dim_account_team a ON b.account_id = a.account_id;

-- =============================================================================
-- 05_data_quality_tests.sql — every row returned is a test; failures must be 0.
-- The pipeline stops if any test fails, so a bad export never reaches Tableau.
-- =============================================================================
SELECT 'billing: duplicate line_item_id' AS test_name, COUNT(*) AS failures
FROM (SELECT line_item_id FROM raw.cloud_billing_line_items GROUP BY 1 HAVING COUNT(*) > 1) x
UNION ALL
SELECT 'billing: account not in tag map', COUNT(*)
FROM staging.stg_billing WHERE team = 'Unallocated'
UNION ALL
SELECT 'billing: negative net cost', COUNT(*)
FROM raw.cloud_billing_line_items WHERE net_cost_usd < 0
UNION ALL
SELECT 'billing: net cost greater than list cost', COUNT(*)
FROM raw.cloud_billing_line_items WHERE net_cost_usd > list_cost_usd + 0.01
UNION ALL
SELECT 'billing: committed pricing outside prod', COUNT(*)
FROM staging.stg_billing WHERE pricing_model = 'Committed' AND environment <> 'prod'
UNION ALL
SELECT 'billing: usage before account launch', COUNT(*)
FROM staging.stg_billing s JOIN staging.dim_account_team a ON s.account_id = a.account_id
WHERE s.usage_date < a.launch_date
UNION ALL
SELECT 'fct: row count differs from raw', ABS((SELECT COUNT(*) FROM marts.fct_daily_spend) - (SELECT COUNT(*) FROM raw.cloud_billing_line_items))
UNION ALL
SELECT 'fct: net cost total differs from raw (> $1)',
       CASE WHEN ABS((SELECT SUM(net_cost_usd) FROM marts.fct_daily_spend) - (SELECT SUM(net_cost_usd) FROM raw.cloud_billing_line_items)) > 1 THEN 1 ELSE 0 END
UNION ALL
SELECT 'budgets: team not in org hierarchy', COUNT(*)
FROM raw.team_budgets b LEFT JOIN raw.dim_team t ON b.team = t.team WHERE t.team IS NULL
UNION ALL
SELECT 'revenue: product area not in org hierarchy', COUNT(*)
FROM (SELECT DISTINCT product_area FROM raw.consumption_revenue) r
LEFT JOIN (SELECT DISTINCT product_area FROM raw.dim_team) t ON r.product_area = t.product_area
WHERE t.product_area IS NULL
UNION ALL
SELECT 'bridge: waterfall does not close (> $1)', COUNT(*)
FROM (SELECT fiscal_quarter_seq, bridge_dimension,
             SUM(CASE WHEN step_order = 0 THEN amount WHEN step_order = 99 THEN -amount ELSE amount END) AS gap
      FROM marts.agg_qoq_bridge GROUP BY 1, 2) x
WHERE ABS(gap) > 1;

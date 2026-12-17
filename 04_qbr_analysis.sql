-- =============================================================================
-- 04_qbr_analysis.sql — standardized QBR queries.
-- Every query resolves "current quarter" the same way (latest complete fiscal
-- quarter), so the pack can be re-run each quarter without edits.
-- Each query starts with a "-- name:" marker so Python can run them by name.
-- =============================================================================

-- name: qbr_scorecard
SELECT fiscal_quarter_label, net_cost_usd, qoq_growth_pct, yoy_growth_pct, budget_usd,
       budget_variance_pct, revenue_usd, cloud_cogs_pct_revenue, net_cost_per_1k_credits,
       commitment_coverage_pct, effective_discount_pct, nonprod_share
FROM marts.agg_quarterly_kpis
WHERE is_complete_quarter
ORDER BY fiscal_quarter_seq DESC
LIMIT 5;

-- name: top_movers_qoq
WITH cur AS (SELECT MAX(fiscal_quarter_seq) AS seq FROM marts.agg_quarterly_kpis WHERE is_complete_quarter),
q AS (
    SELECT team, service_category, fiscal_quarter_seq, SUM(net_cost_usd) AS net
    FROM marts.fct_daily_spend
    WHERE fiscal_quarter_seq IN ((SELECT seq FROM cur), (SELECT seq - 1 FROM cur))
    GROUP BY 1, 2, 3
)
SELECT c.team, c.service_category,
       p.net AS prior_qtr_usd, c.net AS current_qtr_usd,
       c.net - p.net AS change_usd,
       c.net / NULLIF(p.net, 0) - 1 AS change_pct
FROM q c
JOIN q p ON p.team = c.team AND p.service_category = c.service_category
        AND p.fiscal_quarter_seq = c.fiscal_quarter_seq - 1
WHERE c.fiscal_quarter_seq = (SELECT seq FROM cur)
ORDER BY ABS(c.net - p.net) DESC
LIMIT 15;

-- name: budget_variance_by_team
WITH cur AS (SELECT MAX(fiscal_quarter_seq) AS seq FROM marts.agg_quarterly_kpis WHERE is_complete_quarter)
SELECT team, eng_org,
       SUM(actual_net_cost_usd) AS actual_usd,
       SUM(budget_usd) AS budget_usd,
       SUM(actual_net_cost_usd) - SUM(budget_usd) AS variance_usd,
       SUM(actual_net_cost_usd) / NULLIF(SUM(budget_usd), 0) - 1 AS variance_pct
FROM marts.agg_monthly_budget_vs_actual
WHERE fiscal_quarter_seq = (SELECT seq FROM cur)
GROUP BY team, eng_org
ORDER BY variance_usd DESC;

-- name: exit_run_rate
-- Annualized spend on the last 30 days vs the quarter average: tells execs where
-- next quarter is heading before any model runs.
WITH last_day AS (SELECT MAX(usage_date) AS d FROM marts.fct_daily_spend),
cur AS (SELECT MAX(fiscal_quarter_seq) AS seq FROM marts.agg_quarterly_kpis WHERE is_complete_quarter)
SELECT product_area,
       SUM(CASE WHEN usage_date > (SELECT d FROM last_day) - INTERVAL '30 days' THEN net_cost_usd ELSE 0 END) / 30 * 365 AS exit_run_rate_annualized_usd,
       SUM(CASE WHEN fiscal_quarter_seq = (SELECT seq FROM cur) THEN net_cost_usd ELSE 0 END)
         / NULLIF(COUNT(DISTINCT CASE WHEN fiscal_quarter_seq = (SELECT seq FROM cur) THEN usage_date END), 0) * 365 AS qtr_avg_annualized_usd
FROM marts.fct_daily_spend
GROUP BY product_area
ORDER BY exit_run_rate_annualized_usd DESC;

-- name: nonprod_weekend_utilization
-- Non-prod compute that barely drops on weekends is a scheduling opportunity.
WITH cur AS (SELECT MAX(fiscal_quarter_seq) AS seq FROM marts.agg_quarterly_kpis WHERE is_complete_quarter),
d AS (
    SELECT team, usage_date, is_weekend, SUM(net_cost_usd) AS net
    FROM marts.fct_daily_spend
    WHERE environment <> 'prod' AND service_category = 'Compute'
      AND fiscal_quarter_seq = (SELECT seq FROM cur)
    GROUP BY 1, 2, 3
)
SELECT team,
       AVG(CASE WHEN NOT is_weekend THEN net END) AS avg_weekday_usd,
       AVG(CASE WHEN is_weekend THEN net END)     AS avg_weekend_usd,
       AVG(CASE WHEN is_weekend THEN net END) / NULLIF(AVG(CASE WHEN NOT is_weekend THEN net END), 0) AS weekend_to_weekday_ratio,
       SUM(net) AS qtr_nonprod_compute_usd
FROM d
GROUP BY team
ORDER BY qtr_nonprod_compute_usd DESC;

-- name: provider_mix
WITH cur AS (SELECT MAX(fiscal_quarter_seq) AS seq FROM marts.agg_quarterly_kpis WHERE is_complete_quarter)
SELECT fiscal_quarter_label, cloud_provider,
       SUM(net_cost_usd) AS net_cost_usd,
       SUM(net_cost_usd) / SUM(SUM(net_cost_usd)) OVER (PARTITION BY fiscal_quarter_label) AS share_of_quarter
FROM marts.fct_daily_spend
WHERE fiscal_quarter_seq IN ((SELECT seq FROM cur), (SELECT seq - 4 FROM cur))
GROUP BY 1, 2
ORDER BY 1, 3 DESC;

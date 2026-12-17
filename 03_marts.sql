-- =============================================================================
-- 03_marts.sql — business-ready models. These are what Tableau connects to.
-- Grain is stated on every model.
-- =============================================================================

-- fct_daily_spend ------------------------------------------------------------
-- Grain: usage_date x account x service x pricing_model.  The main Tableau fact.
CREATE OR REPLACE TABLE marts.fct_daily_spend AS
SELECT
    s.usage_date,
    d.month_start,
    d.fiscal_year,
    d.fiscal_quarter,
    d.fiscal_quarter_label,
    d.fiscal_quarter_seq,
    d.is_weekend,
    s.cloud_provider,
    s.account_id,
    s.account_name,
    s.region,
    s.environment,
    s.team,
    s.eng_org,
    s.product_area,
    s.cost_center,
    s.service_category,
    s.service_name,
    s.pricing_model,
    s.usage_quantity,
    s.usage_unit,
    s.list_cost_usd,
    s.net_cost_usd,
    s.discount_usd
FROM staging.stg_billing s
JOIN staging.dim_date d ON s.usage_date = d.date_day;

-- agg_monthly_budget_vs_actual -------------------------------------------------
-- Grain: month x team.  Includes plan-only future months (actual is NULL).
CREATE OR REPLACE TABLE marts.agg_monthly_budget_vs_actual AS
WITH act AS (
    SELECT month_start, team, SUM(net_cost_usd) AS actual_net_cost_usd
    FROM marts.fct_daily_spend
    GROUP BY month_start, team
), bud AS (
    SELECT CAST(budget_month AS DATE) AS month_start, team, SUM(budget_usd) AS budget_usd
    FROM raw.team_budgets
    GROUP BY 1, 2
), cal AS (
    SELECT DISTINCT month_start, fiscal_year, fiscal_quarter, fiscal_quarter_label, fiscal_quarter_seq
    FROM staging.dim_date
), teams AS (
    SELECT DISTINCT team, eng_org, product_area FROM staging.dim_account_team
)
SELECT
    c.month_start,
    c.fiscal_year,
    c.fiscal_quarter,
    c.fiscal_quarter_label,
    c.fiscal_quarter_seq,
    COALESCE(a.team, b.team)                                   AS team,
    t.eng_org,
    t.product_area,
    a.actual_net_cost_usd,
    b.budget_usd,
    a.actual_net_cost_usd - b.budget_usd                       AS variance_usd,
    (a.actual_net_cost_usd - b.budget_usd) / NULLIF(b.budget_usd, 0) AS variance_pct,
    CASE WHEN a.actual_net_cost_usd IS NULL THEN 'Plan only' ELSE 'Actual' END AS period_status
FROM act a
FULL OUTER JOIN bud b ON a.month_start = b.month_start AND a.team = b.team
JOIN cal c            ON c.month_start = COALESCE(a.month_start, b.month_start)
LEFT JOIN teams t     ON t.team = COALESCE(a.team, b.team);

-- agg_quarterly_kpis ----------------------------------------------------------
-- Grain: fiscal quarter.  The QBR scorecard.
CREATE OR REPLACE TABLE marts.agg_quarterly_kpis AS
WITH q_cost AS (
    SELECT
        fiscal_quarter_seq, fiscal_quarter_label, fiscal_year, fiscal_quarter,
        MIN(usage_date)                                                       AS quarter_start,
        MAX(usage_date)                                                       AS quarter_end,
        COUNT(DISTINCT usage_date)                                            AS days_in_data,
        SUM(net_cost_usd)                                                     AS net_cost_usd,
        SUM(list_cost_usd)                                                    AS list_cost_usd,
        SUM(CASE WHEN environment = 'prod' THEN net_cost_usd ELSE 0 END)      AS prod_net_cost_usd,
        SUM(CASE WHEN environment <> 'prod' THEN net_cost_usd ELSE 0 END)     AS nonprod_net_cost_usd,
        SUM(CASE WHEN pricing_model = 'Committed' THEN list_cost_usd ELSE 0 END) AS committed_list_usd,
        SUM(CASE WHEN environment = 'prod' AND service_category IN ('Compute', 'AI Accelerators')
                 THEN list_cost_usd ELSE 0 END)                               AS commit_eligible_list_usd
    FROM marts.fct_daily_spend
    GROUP BY fiscal_quarter_seq, fiscal_quarter_label, fiscal_year, fiscal_quarter
), q_rev AS (
    SELECT d.fiscal_quarter_seq,
           SUM(r.consumption_revenue_usd) AS revenue_usd,
           SUM(r.credits_consumed)        AS credits_consumed
    FROM raw.consumption_revenue r
    JOIN staging.dim_date d ON r.usage_date = d.date_day
    GROUP BY d.fiscal_quarter_seq
), q_bud AS (
    SELECT fiscal_quarter_seq, SUM(budget_usd) AS budget_usd
    FROM marts.agg_monthly_budget_vs_actual
    GROUP BY fiscal_quarter_seq
)
SELECT
    q.*,
    CASE WHEN q.days_in_data >= 89 THEN TRUE ELSE FALSE END                 AS is_complete_quarter,
    b.budget_usd,
    q.net_cost_usd - b.budget_usd                                           AS budget_variance_usd,
    (q.net_cost_usd - b.budget_usd) / NULLIF(b.budget_usd, 0)               AS budget_variance_pct,
    r.revenue_usd,
    r.credits_consumed,
    q.net_cost_usd / NULLIF(r.credits_consumed, 0) * 1000                   AS net_cost_per_1k_credits,
    q.prod_net_cost_usd / NULLIF(r.revenue_usd, 0)                          AS cloud_cogs_pct_revenue,
    q.nonprod_net_cost_usd / NULLIF(q.net_cost_usd, 0)                      AS nonprod_share,
    q.committed_list_usd / NULLIF(q.commit_eligible_list_usd, 0)            AS commitment_coverage_pct,
    1 - q.net_cost_usd / NULLIF(q.list_cost_usd, 0)                         AS effective_discount_pct,
    LAG(q.net_cost_usd)    OVER (ORDER BY q.fiscal_quarter_seq)             AS prior_qtr_net_cost_usd,
    LAG(q.net_cost_usd, 4) OVER (ORDER BY q.fiscal_quarter_seq)             AS prior_year_qtr_net_cost_usd,
    q.net_cost_usd / NULLIF(LAG(q.net_cost_usd) OVER (ORDER BY q.fiscal_quarter_seq), 0) - 1    AS qoq_growth_pct,
    q.net_cost_usd / NULLIF(LAG(q.net_cost_usd, 4) OVER (ORDER BY q.fiscal_quarter_seq), 0) - 1 AS yoy_growth_pct
FROM q_cost q
LEFT JOIN q_rev r ON q.fiscal_quarter_seq = r.fiscal_quarter_seq
LEFT JOIN q_bud b ON q.fiscal_quarter_seq = b.fiscal_quarter_seq;

-- agg_qoq_bridge --------------------------------------------------------------
-- Grain: fiscal quarter x bridge dimension x step.  Pre-computed waterfall
-- (bar_start / bar_end) so Tableau can draw it as a Gantt bar with no table calcs.
CREATE OR REPLACE TABLE marts.agg_qoq_bridge AS
WITH src AS (
    SELECT fiscal_quarter_seq, fiscal_quarter_label, 'Service Category' AS bridge_dimension,
           service_category AS driver, SUM(net_cost_usd) AS net
    FROM marts.fct_daily_spend GROUP BY 1, 2, 3, 4
    UNION ALL
    SELECT fiscal_quarter_seq, fiscal_quarter_label, 'Team', team, SUM(net_cost_usd)
    FROM marts.fct_daily_spend GROUP BY 1, 2, 3, 4
    UNION ALL
    SELECT fiscal_quarter_seq, fiscal_quarter_label, 'Cloud Provider', cloud_provider, SUM(net_cost_usd)
    FROM marts.fct_daily_spend GROUP BY 1, 2, 3, 4
), pairs AS (
    SELECT cur.fiscal_quarter_seq, cur.fiscal_quarter_label, cur.bridge_dimension, cur.driver,
           cur.net                               AS current_net,
           COALESCE(prv.net, 0)                  AS prior_net,
           cur.net - COALESCE(prv.net, 0)        AS delta
    FROM src cur
    LEFT JOIN src prv
           ON prv.fiscal_quarter_seq = cur.fiscal_quarter_seq - 1
          AND prv.bridge_dimension   = cur.bridge_dimension
          AND prv.driver             = cur.driver
    WHERE cur.fiscal_quarter_seq > (SELECT MIN(fiscal_quarter_seq) FROM src)
), steps AS (
    SELECT fiscal_quarter_seq, fiscal_quarter_label, bridge_dimension,
           0 AS step_order, 'Prior quarter' AS step_label, 'Total' AS step_type, SUM(prior_net) AS amount
    FROM pairs GROUP BY 1, 2, 3
    UNION ALL
    SELECT fiscal_quarter_seq, fiscal_quarter_label, bridge_dimension,
           ROW_NUMBER() OVER (PARTITION BY fiscal_quarter_seq, bridge_dimension ORDER BY delta DESC),
           driver, CASE WHEN delta >= 0 THEN 'Increase' ELSE 'Decrease' END, delta
    FROM pairs
    UNION ALL
    SELECT fiscal_quarter_seq, fiscal_quarter_label, bridge_dimension,
           99, 'Current quarter', 'Total', SUM(current_net)
    FROM pairs GROUP BY 1, 2, 3
), running AS (
    SELECT steps.*,
           SUM(CASE WHEN step_order = 99 THEN 0 ELSE amount END)
               OVER (PARTITION BY fiscal_quarter_seq, bridge_dimension ORDER BY step_order
                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total
    FROM steps
)
SELECT
    fiscal_quarter_seq, fiscal_quarter_label, bridge_dimension, step_order, step_label, step_type, amount,
    CASE WHEN step_type = 'Total' THEN 0 ELSE running_total - amount END     AS bar_start,
    CASE WHEN step_order = 99 THEN amount ELSE running_total END             AS bar_end
FROM running;

-- agg_unit_economics_monthly ---------------------------------------------------
-- Grain: month x revenue-generating product area.
-- Shared Infrastructure prod cost is allocated to product areas by revenue share
-- so cost-per-credit is fully loaded.
CREATE OR REPLACE TABLE marts.agg_unit_economics_monthly AS
WITH prod AS (
    SELECT month_start, product_area, SUM(net_cost_usd) AS direct_cost_usd
    FROM marts.fct_daily_spend
    WHERE environment = 'prod'
    GROUP BY month_start, product_area
), rev AS (
    SELECT d.month_start, r.product_area,
           SUM(r.consumption_revenue_usd) AS revenue_usd,
           SUM(r.credits_consumed)        AS credits_consumed
    FROM raw.consumption_revenue r
    JOIN staging.dim_date d ON r.usage_date = d.date_day
    GROUP BY d.month_start, r.product_area
), shared AS (
    SELECT month_start, direct_cost_usd AS shared_cost_usd
    FROM prod WHERE product_area = 'Shared Infrastructure'
), alloc AS (
    SELECT r.month_start, r.product_area, r.revenue_usd, r.credits_consumed,
           COALESCE(p.direct_cost_usd, 0) AS direct_cost_usd,
           COALESCE(s.shared_cost_usd, 0) * r.revenue_usd
               / SUM(r.revenue_usd) OVER (PARTITION BY r.month_start) AS allocated_shared_cost_usd
    FROM rev r
    LEFT JOIN prod p   ON p.month_start = r.month_start AND p.product_area = r.product_area
    LEFT JOIN shared s ON s.month_start = r.month_start
)
SELECT
    a.*,
    d.fiscal_year, d.fiscal_quarter_label,
    a.direct_cost_usd + a.allocated_shared_cost_usd                                  AS fully_loaded_cogs_usd,
    (a.direct_cost_usd + a.allocated_shared_cost_usd) / NULLIF(a.credits_consumed, 0) * 1000 AS cost_per_1k_credits,
    (a.direct_cost_usd + a.allocated_shared_cost_usd) / NULLIF(a.revenue_usd, 0)      AS cogs_pct_revenue,
    1 - (a.direct_cost_usd + a.allocated_shared_cost_usd) / NULLIF(a.revenue_usd, 0)  AS cloud_gross_margin_pct
FROM alloc a
JOIN (SELECT DISTINCT month_start, fiscal_year, fiscal_quarter_label FROM staging.dim_date) d
  ON d.month_start = a.month_start;

-- agg_commitment_coverage_monthly ---------------------------------------------
-- Grain: month x provider x commit-eligible category (prod only).
CREATE OR REPLACE TABLE marts.agg_commitment_coverage_monthly AS
WITH m AS (
    SELECT month_start, cloud_provider, service_category,
           SUM(list_cost_usd)                                                         AS eligible_list_usd,
           SUM(CASE WHEN pricing_model = 'Committed' THEN list_cost_usd ELSE 0 END)   AS committed_list_usd,
           SUM(CASE WHEN pricing_model = 'Committed' THEN net_cost_usd  ELSE 0 END)   AS committed_net_usd,
           SUM(CASE WHEN pricing_model = 'On-Demand' THEN list_cost_usd ELSE 0 END)   AS ondemand_list_usd,
           SUM(CASE WHEN pricing_model = 'On-Demand' THEN net_cost_usd  ELSE 0 END)   AS ondemand_net_usd
    FROM marts.fct_daily_spend
    WHERE environment = 'prod' AND service_category IN ('Compute', 'AI Accelerators')
    GROUP BY 1, 2, 3
)
SELECT
    m.*,
    committed_list_usd / NULLIF(eligible_list_usd, 0)                                AS coverage_pct,
    ondemand_net_usd / NULLIF(ondemand_list_usd, 0)                                  AS ondemand_effective_rate,
    -- what committed usage would have cost on-demand, minus what it did cost
    committed_list_usd * (ondemand_net_usd / NULLIF(ondemand_list_usd, 0)) - committed_net_usd AS realized_commit_savings_usd
FROM m;

-- ml_daily_account_category ---------------------------------------------------
-- Grain: usage_date x account x service_category.  Input to the anomaly models.
CREATE OR REPLACE TABLE marts.ml_daily_account_category AS
SELECT
    usage_date, account_id, cloud_provider, environment, team, product_area, service_category,
    SUM(net_cost_usd)                                                            AS net_cost_usd,
    SUM(CASE WHEN pricing_model = 'On-Demand' THEN net_cost_usd ELSE 0 END)       AS ondemand_net_cost_usd
FROM marts.fct_daily_spend
GROUP BY 1, 2, 3, 4, 5, 6, 7;

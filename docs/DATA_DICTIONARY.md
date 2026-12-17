# Data Dictionary

Money is USD. **List** = public price; **net** = after the enterprise discount and, for committed usage, the commitment discount. Fiscal year runs Feb 1 – Jan 31 and is named for the year it ends (Feb 2026 – Jan 2027 = FY2027).

## Raw inputs (`data/raw/`)

| Table | Grain | Key columns |
|---|---|---|
| `cloud_billing_line_items` | day × account × service × pricing model | `usage_date`, `cloud_provider`, `account_id`, `service_category` (normalized across clouds), `service_name` (native), `pricing_model` (Committed / On-Demand), `usage_quantity`, `usage_unit`, `list_cost_usd`, `net_cost_usd` |
| `dim_account` | account | `account_id`, `environment` (prod / staging / dev), `team`, `region`, `launch_date` — the tag map |
| `dim_team` | team | `team`, `eng_org`, `product_area`, `vp_owner`, `cost_center` |
| `team_budgets` | month × team | `budget_month`, `budget_usd` (set once per fiscal year) |
| `consumption_revenue` | day × product area | `credits_consumed`, `consumption_revenue_usd` |
| `resource_inventory` | resource (30-day snapshot) | `monthly_cost_usd`, `avg_cpu_util_pct`, `p95_cpu_util_pct`, `runtime_hours_30d`, `storage_tier`, `last_access_days`, `owner_tag` (NULL = untagged), `pricing_model` |
| `known_events` | planned change | migrations, launches, commitment purchases used to suppress expected alerts |
| `anomaly_ground_truth` | injected incident | used only to score the anomaly model |

## Marts (`data/marts/`, Tableau extracts)

| Extract | Grain | Notes |
|---|---|---|
| `fct_daily_spend` | day × account × service × pricing model | Billing + org + fiscal attributes. Main fact. |
| `agg_quarterly_kpis` | fiscal quarter | Net cost, QoQ / YoY, budget variance, revenue, `cloud_cogs_pct_revenue` (prod cost ÷ revenue), `net_cost_per_1k_credits`, `commitment_coverage_pct` (committed ÷ commit-eligible list), `effective_discount_pct`, `nonprod_share`, `is_complete_quarter` |
| `agg_monthly_budget_vs_actual` | month × team | Includes plan-only future months (`period_status` = Plan only) |
| `agg_qoq_bridge` | quarter × bridge dimension × step | Waterfall: `step_order` 0 = prior quarter, 99 = current; `bar_start` / `bar_end` pre-computed |
| `agg_unit_economics_monthly` | month × revenue product area | Shared infrastructure allocated by revenue share → `fully_loaded_cogs_usd`, `cost_per_1k_credits`, `cloud_gross_margin_pct` |
| `agg_commitment_coverage_monthly` | month × provider × category | Prod Compute and GPU only; `realized_commit_savings_usd` vs on-demand rate |
| `ml_anomaly_scores` | day × account × service category | `expected_cost_usd`, `upper_band_usd` (alert threshold), `robust_z`, `iforest_score`, `is_anomaly`, `detected_by` |
| `ml_anomaly_incidents` | incident | Consecutive flagged days. `excess_cost_usd`, `peak_lift_pct`, `severity` (Critical ≥ $250K, High ≥ $50K, Medium ≥ $10K), `status` (Open / Suppressed - planned change), `root_cause_hints` |
| `ml_anomaly_incident_timeline` | incident × day | 45 days before to 21 after each incident, for the drill-down |
| `ml_forecast_daily` | day × product area | Point forecast + P10 / P90 |
| `ml_forecast_monthly` | month × product area | History and forecast in one series; `cost_usd` = actual else forecast; `record_type`; `budget_usd` |
| `ml_forecast_quarterly` | fiscal quarter × product area | Landing estimate, P10 / P90, `forecast_vs_budget_pct`, `prob_over_budget` |
| `ml_forecast_backtest` | origin × model × product area | `qtr_ape` (abs. % error on the quarter total), `daily_mape` |
| `ml_optimization_recommendations` | recommendation | `lever`, `est_monthly/annual_savings_usd`, `confidence`, `effort`, `priority_score`, `rationale`, `one_time_impact_usd` |
| `ml_optimization_lever_summary` | lever | Count, annual and risk-adjusted savings |
| `ai_insights` / `ai_actions` | insight / action | Written by the insight agent for the Tableau panel; `grounding_score` = share of figures verified |

## Metric definitions

| Metric | Definition |
|---|---|
| Net cloud spend | Σ `net_cost_usd` |
| QoQ growth | quarter net ÷ prior quarter net − 1 |
| Budget variance % | actual ÷ budget − 1 (positive = over) |
| Cloud COGS % revenue | prod net cost ÷ consumption revenue (non-prod is treated as R&D, not COGS) |
| Cost per 1K credits | net cost ÷ credits × 1,000 |
| Commitment coverage | committed list cost ÷ commit-eligible list cost (prod Compute + GPU) |
| Effective discount | 1 − net ÷ list |
| Risk-adjusted savings | annual savings × confidence |

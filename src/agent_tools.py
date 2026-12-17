"""
agent_tools.py
--------------
The tools the insight agent (and the Streamlit "Ask" tab) can call. Each tool is a
plain function over the warehouse that returns JSON-safe data, plus a JSON schema the
LLM sees. Keeping tools narrow and typed is what makes the agent reliable: the model
decides *what* to look at; the numbers always come from governed SQL.
"""
from __future__ import annotations

import datetime as dt
import decimal
import re

import duckdb
import pandas as pd

from common import WAREHOUSE

MAX_ROWS = 200
BLOCKED = re.compile(
    r"\b(insert|update|delete|drop|create|alter|copy|attach|detach|pragma|install|load|export|import|call|set|"
    r"read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob)\b", re.I)


def _con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(WAREHOUSE), read_only=True)
    con.execute("SET enable_external_access = false")   # no file / network reads from agent SQL
    return con


def _records(frame: pd.DataFrame) -> list[dict]:
    def clean(v):
        if isinstance(v, (pd.Timestamp, dt.date, dt.datetime)):
            return str(v)[:10]
        if isinstance(v, decimal.Decimal):
            v = float(v)
        if isinstance(v, float):
            return None if pd.isna(v) else round(v, 4)
        if hasattr(v, "item"):
            return v.item()
        return v
    return [{k: clean(v) for k, v in row.items()} for row in frame.to_dict("records")]


def _q(sql: str) -> list[dict]:
    con = _con()
    try:
        return _records(con.execute(sql).df())
    finally:
        con.close()


CUR_Q = "(SELECT MAX(fiscal_quarter_seq) FROM marts.agg_quarterly_kpis WHERE is_complete_quarter)"


# ----------------------------------------------------------------------------- tools
def get_quarter_scorecard() -> dict:
    rows = _q("""SELECT fiscal_quarter_label, net_cost_usd, qoq_growth_pct, yoy_growth_pct, budget_usd,
                        budget_variance_usd, budget_variance_pct, revenue_usd, cloud_cogs_pct_revenue,
                        net_cost_per_1k_credits, commitment_coverage_pct, effective_discount_pct, nonprod_share
                 FROM marts.agg_quarterly_kpis WHERE is_complete_quarter
                 ORDER BY fiscal_quarter_seq DESC LIMIT 5""")
    return {"current_quarter": rows[0]["fiscal_quarter_label"], "quarters_newest_first": rows}


def get_cost_drivers(dimension: str = "Service Category") -> dict:
    dimension = dimension if dimension in ("Service Category", "Team", "Cloud Provider") else "Service Category"
    bridge = _q(f"""SELECT fiscal_quarter_label, step_order, step_label, step_type, amount
                    FROM marts.agg_qoq_bridge
                    WHERE fiscal_quarter_seq = {CUR_Q} AND bridge_dimension = '{dimension}'
                    ORDER BY step_order""")
    movers = _q(f"""WITH q AS (SELECT team, service_category, fiscal_quarter_seq, SUM(net_cost_usd) AS net
                               FROM marts.fct_daily_spend
                               WHERE fiscal_quarter_seq IN ({CUR_Q}, {CUR_Q} - 1) GROUP BY 1, 2, 3)
                    SELECT c.team, c.service_category, p.net AS prior_qtr_usd, c.net AS current_qtr_usd,
                           c.net - p.net AS change_usd, c.net / p.net - 1 AS change_pct
                    FROM q c JOIN q p ON p.team = c.team AND p.service_category = c.service_category
                                     AND p.fiscal_quarter_seq = c.fiscal_quarter_seq - 1
                    WHERE c.fiscal_quarter_seq = {CUR_Q}
                    ORDER BY ABS(c.net - p.net) DESC LIMIT 8""")
    return {"dimension": dimension, "qoq_bridge": bridge, "top_movers_team_x_category": movers}


def get_budget_variance() -> dict:
    return {"by_team_current_quarter": _q(f"""
        SELECT team, eng_org, SUM(actual_net_cost_usd) AS actual_usd, SUM(budget_usd) AS budget_usd,
               SUM(actual_net_cost_usd) - SUM(budget_usd) AS variance_usd,
               SUM(actual_net_cost_usd) / SUM(budget_usd) - 1 AS variance_pct
        FROM marts.agg_monthly_budget_vs_actual WHERE fiscal_quarter_seq = {CUR_Q}
        GROUP BY 1, 2 ORDER BY variance_usd DESC""")}


def get_anomalies(lookback_days: int = 120) -> dict:
    lookback_days = int(max(7, min(lookback_days, 730)))
    rows = _q(f"""SELECT incident_id, team, account_id, service_category, environment, start_date, end_date,
                         days_flagged, excess_cost_usd, peak_lift_pct, severity, detected_by, root_cause_hints
                  FROM ml.anomaly_incidents
                  WHERE status = 'Open' AND severity IN ('Critical', 'High', 'Medium')
                    AND end_date >= (SELECT MAX(usage_date) FROM marts.fct_daily_spend) - INTERVAL '{lookback_days} days'
                  ORDER BY excess_cost_usd DESC""")
    total = sum(r["excess_cost_usd"] for r in rows)
    return {"lookback_days": lookback_days, "material_incidents": len(rows),
            "total_excess_cost_usd": round(total, 2), "incidents": rows}


def get_forecast() -> dict:
    q = _q("""SELECT fiscal_quarter_label, product_area, forecast_cost_usd, p10_cost_usd, p90_cost_usd,
                     budget_usd, forecast_vs_budget_usd, forecast_vs_budget_pct, prob_over_budget
              FROM ml.forecast_quarterly ORDER BY fiscal_quarter_label, product_area""")
    bt = _q("""SELECT model, AVG(qtr_ape) AS mean_quarterly_ape
               FROM ml.forecast_backtest WHERE product_area = 'TOTAL' GROUP BY model ORDER BY 2""")
    return {"production_model": bt[0]["model"], "backtest_mean_quarterly_ape": bt, "quarterly_landing": q}


def get_optimization_opportunities(top_n: int = 8) -> dict:
    top_n = int(max(1, min(top_n, 25)))
    levers = _q("SELECT * FROM ml.optimization_lever_summary ORDER BY annual_savings_usd DESC")
    top = _q(f"""SELECT rec_id, lever, team, account_id, est_annual_savings_usd, confidence, effort, rationale
                 FROM ml.optimization_recommendations ORDER BY priority_score DESC LIMIT {top_n}""")
    run_rate = _q("""SELECT SUM(net_cost_usd) * 365 / 30 AS annualized_run_rate_usd FROM marts.fct_daily_spend
                     WHERE usage_date > (SELECT MAX(usage_date) FROM marts.fct_daily_spend) - INTERVAL '30 days'""")[0]
    coverage = _q("""SELECT fiscal_quarter_label, commitment_coverage_pct FROM marts.agg_quarterly_kpis
                     WHERE is_complete_quarter ORDER BY fiscal_quarter_seq DESC LIMIT 4""")
    untagged = _q("""SELECT COUNT(*) AS untagged_resources, SUM(monthly_cost_usd) AS untagged_monthly_cost_usd
                     FROM raw.resource_inventory WHERE owner_tag IS NULL""")[0]
    total = sum(l["annual_savings_usd"] for l in levers)
    return {"total_annual_savings_usd": total,
            "total_risk_adjusted_annual_usd": sum(l["risk_adjusted_annual_usd"] for l in levers),
            "savings_pct_of_run_rate": round(total / run_rate["annualized_run_rate_usd"], 4),
            **run_rate, "by_lever": levers, "top_recommendations": top,
            "commitment_coverage_trend": coverage, "tagging": untagged}


def get_unit_economics() -> dict:
    return {"monthly_by_product_area": _q("""
        SELECT month_start, product_area, revenue_usd, fully_loaded_cogs_usd, cost_per_1k_credits, cloud_gross_margin_pct
        FROM marts.agg_unit_economics_monthly
        WHERE month_start IN (SELECT DISTINCT month_start FROM marts.agg_unit_economics_monthly ORDER BY month_start DESC LIMIT 1)
           OR month_start IN (SELECT DISTINCT month_start - INTERVAL '1 year' FROM marts.agg_unit_economics_monthly
                              ORDER BY 1 DESC LIMIT 1)
        ORDER BY month_start DESC, product_area""")}


def run_sql(query: str) -> dict:
    """Read-only, single-statement SELECT against the warehouse, capped at MAX_ROWS."""
    q = re.sub(r"--[^\n]*", "", query).strip().rstrip(";").strip()
    if ";" in q:
        return {"error": "Only one statement is allowed."}
    if not re.match(r"^(select|with)\b", q, re.I):
        return {"error": "Only SELECT / WITH queries are allowed."}
    if BLOCKED.search(q):
        return {"error": "Query contains a blocked keyword or function."}
    try:
        rows = _q(f"SELECT * FROM ({q}) AS agent_query LIMIT {MAX_ROWS}")
        return {"row_count": len(rows), "rows": rows}
    except Exception as e:  # surfaced to the model so it can fix its own SQL
        return {"error": f"{type(e).__name__}: {str(e)[:300]}"}


SCHEMA_HINT = """Tables (DuckDB/Snowflake SQL):
marts.fct_daily_spend(usage_date, month_start, fiscal_year, fiscal_quarter, fiscal_quarter_label, fiscal_quarter_seq,
  is_weekend, cloud_provider, account_id, region, environment, team, eng_org, product_area, service_category,
  service_name, pricing_model, list_cost_usd, net_cost_usd, discount_usd)
marts.agg_quarterly_kpis, marts.agg_monthly_budget_vs_actual, marts.agg_unit_economics_monthly,
marts.agg_commitment_coverage_monthly, marts.agg_qoq_bridge,
ml.anomaly_incidents, ml.anomaly_scores, ml.forecast_quarterly, ml.forecast_monthly,
ml.optimization_recommendations, ml.optimization_lever_summary, raw.resource_inventory"""

TOOLS = {
    "get_quarter_scorecard": (get_quarter_scorecard,
        "QBR scorecard for the last 5 complete fiscal quarters: net cost, QoQ/YoY growth, budget variance, "
        "revenue, cloud COGS % of revenue, cost per 1K credits, commitment coverage, non-prod share.",
        {"type": "object", "properties": {}}),
    "get_cost_drivers": (get_cost_drivers,
        "Quarter-over-quarter spend bridge for the current quarter by a dimension, plus the top team x "
        "service-category movers.",
        {"type": "object", "properties": {"dimension": {"type": "string",
         "enum": ["Service Category", "Team", "Cloud Provider"]}}}),
    "get_budget_variance": (get_budget_variance,
        "Actual vs budget by team for the current fiscal quarter.",
        {"type": "object", "properties": {}}),
    "get_anomalies": (get_anomalies,
        "Material open cost anomalies (Medium+) detected by the ML models in the lookback window, with "
        "excess cost and root-cause hints.",
        {"type": "object", "properties": {"lookback_days": {"type": "integer", "minimum": 7, "maximum": 730}}}),
    "get_forecast": (get_forecast,
        "Next two fiscal quarters' spend forecast by product area with P10/P90, budget, probability of "
        "landing over budget, and model backtest accuracy.",
        {"type": "object", "properties": {}}),
    "get_optimization_opportunities": (get_optimization_opportunities,
        "Savings levers with annual and risk-adjusted $, top-priority recommendations, commitment coverage "
        "trend and untagged spend.",
        {"type": "object", "properties": {"top_n": {"type": "integer", "minimum": 1, "maximum": 25}}}),
    "get_unit_economics": (get_unit_economics,
        "Fully loaded cloud cost per 1K credits and cloud gross margin by product area, latest month vs a "
        "year earlier.",
        {"type": "object", "properties": {}}),
    "run_sql": (run_sql,
        "Run ONE read-only SELECT against the warehouse (max 200 rows) when no other tool answers the "
        "question or you need a derived figure. " + SCHEMA_HINT,
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}),
}


def anthropic_tool_specs() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": s} for n, (_, d, s) in TOOLS.items()]


def call_tool(name: str, args: dict) -> dict:
    if name not in TOOLS:
        return {"error": f"Unknown tool {name}"}
    fn = TOOLS[name][0]
    try:
        return fn(**(args or {}))
    except TypeError as e:
        return {"error": f"Bad arguments: {e}"}

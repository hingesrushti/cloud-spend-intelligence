"""
Tests for the parts that must not silently break: SQL guardrails, the grounding
checker, the agent's tool loop + self-correction, and model quality floors.
Run after the pipeline:  pytest -q
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import agent_tools  # noqa: E402
import insight_agent  # noqa: E402
from common import MARTS, OUTPUTS  # noqa: E402


# ------------------------------------------------------------------ SQL guardrails
def test_run_sql_allows_select():
    out = agent_tools.run_sql("SELECT COUNT(*) AS n FROM marts.fct_daily_spend")
    assert out["rows"][0]["n"] > 100_000


def test_run_sql_blocks_writes_files_and_multi_statements():
    for q in ["DROP TABLE raw.dim_team",
              "SELECT 1; DELETE FROM raw.dim_team",
              "SELECT * FROM read_csv_auto('/etc/passwd')",
              "WITH x AS (SELECT 1) INSERT INTO raw.dim_team SELECT * FROM x"]:
        assert "error" in agent_tools.run_sql(q), q


def test_run_sql_caps_rows():
    out = agent_tools.run_sql("SELECT * FROM marts.fct_daily_spend")
    assert out["row_count"] == agent_tools.MAX_ROWS


# ------------------------------------------------------------------ grounding checker
def test_grounding_accepts_rounded_tool_numbers_and_flags_invented_ones():
    trace = [{"result": {"net": 62_109_134.59, "growth": 0.1052, "unit": 944.38}}]
    good = {"headline": "Spend $62.1M, +10.5% QoQ, $944 per 1K credits"}
    bad = {"headline": "Spend $64.0M, +12.0% QoQ"}
    assert insight_agent.grounding_check(good, trace)["unverified"] == []
    assert set(insight_agent.grounding_check(bad, trace)["unverified"]) == {"$64.0M", "+12.0%"}


# ------------------------------------------------------------------ agent loop with a scripted fake LLM
class FakeClient:
    """Scripted stand-in for anthropic.Anthropic(): tool call -> bad draft -> corrected draft."""

    def __init__(self):
        self.calls = 0
        self.received = []
        self.messages = self

    def create(self, **kwargs):
        self.received.append(kwargs["messages"][-1])
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(stop_reason="tool_use", content=[
                SimpleNamespace(type="tool_use", id="t1", name="get_quarter_scorecard", input={})])
        cur = agent_tools.get_quarter_scorecard()["quarters_newest_first"][0]
        spend = insight_agent.m(cur["net_cost_usd"]) if self.calls == 3 else "$99.9M"   # first draft hallucinates
        brief = {"headline": f"Spend was {spend}.", "insights": [], "risks": [], "recommended_actions": []}
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(brief))])


def test_agent_executes_tools_and_self_corrects():
    client = FakeClient()
    brief, trace = insight_agent.run_llm_agent(client, model="fake")
    assert [t["tool"] for t in trace] == ["get_quarter_scorecard"]
    assert client.calls == 3                                   # tool turn, bad draft, corrected draft
    assert "Grounding check failed" in client.received[-1]["content"]
    assert insight_agent.grounding_check(brief, trace)["unverified"] == []


# ------------------------------------------------------------------ model quality floors
def test_anomaly_model_quality():
    ev = json.loads((OUTPUTS / "model_metrics" / "anomaly_detection_eval.json").read_text())
    assert ev["recall"] >= 0.8
    assert ev["precision_material_open_incidents"] >= 0.8


def test_forecast_beats_run_rate_baseline():
    fb = json.loads((OUTPUTS / "model_metrics" / "forecast_backtest.json").read_text())
    ape = fb["mean_quarterly_ape_total"]
    assert ape[fb["production_model"]] < ape["run_rate"]


def test_recommendations_do_not_double_count_resources():
    recs = pd.read_csv(MARTS / "ml_optimization_recommendations.csv")
    res = recs.dropna(subset=["resource_id"])
    assert res["resource_id"].is_unique

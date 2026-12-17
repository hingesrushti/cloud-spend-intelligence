"""
insight_agent.py
----------------
Agentic QBR brief generator.

  LLM mode (ANTHROPIC_API_KEY set and `anthropic` installed):
    plan -> call tools -> draft -> grounding check -> one self-correction pass -> publish.
    The model chooses which tools to call and in what order; every number it writes is
    then checked against the tool results it actually received.

  Offline mode (default when no key, or --offline):
    the same tools run in a fixed plan and a rules-based writer fills the brief, so the
    whole project runs end-to-end with no API key.

Outputs
  outputs/qbr_executive_brief.md      the brief
  outputs/agent_trace.json            every tool call + result size (observability)
  outputs/anomaly_notices.md          owner-facing notices for recent incidents
  data/marts/ai_insights.csv          insights table for the Tableau "AI Insights" panel
  data/marts/ai_actions.csv           recommended actions table for Tableau
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import time

import pandas as pd

from agent_tools import anthropic_tool_specs, call_tool
from common import MARTS, OUTPUTS, PROMPTS

DEFAULT_MODEL = os.environ.get("CSI_MODEL", "claude-sonnet-5-5")
MAX_TURNS = 14
USER_TASK = ("Prepare the QBR brief on cloud spend for the latest complete fiscal quarter. "
             "Follow your process: plan, gather with tools, verify, then return the JSON brief.")


# ----------------------------------------------------------------------------- formatting
def m(x: float) -> str:
    x = float(x)
    sign = "-" if x < 0 else ""
    x = abs(x)
    if x >= 1e6:
        return f"{sign}${x / 1e6:,.1f}M"
    if x >= 1e3:
        return f"{sign}${x / 1e3:,.0f}K"
    return f"{sign}${x:,.0f}"


def usd(x: float) -> str:
    """Unit costs (e.g. per 1K credits) in whole dollars."""
    return f"${float(x):,.0f}"


def p(x: float, signed: bool = False) -> str:
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


# ----------------------------------------------------------------------------- grounding
NUM_RE = re.compile(r"(?P<dollar>\$)?(?P<sign>[+-])?(?P<num>\d[\d,]*(?:\.\d+)?)\s?(?P<suffix>[MKB]\b|%)?")


def _tool_numbers(trace: list[dict]) -> list[float]:
    vals = []
    def walk(o):
        if isinstance(o, bool):
            return
        if isinstance(o, (int, float)):
            vals.append(abs(float(o)))
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for t in trace:
        walk(t["result"])
    return vals


def grounding_check(brief: dict, trace: list[dict]) -> dict:
    """Every $ amount and % in the brief must match a number some tool returned (within display rounding)."""
    known = _tool_numbers(trace)
    text = json.dumps(brief, ensure_ascii=False)
    checked, unverified = 0, []
    for mt in NUM_RE.finditer(text):
        dollar, suffix = mt.group("dollar"), mt.group("suffix")
        if not dollar and suffix != "%":
            continue
        raw = mt.group("num").replace(",", "")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        scale = {"M": 1e6, "K": 1e3, "B": 1e9}.get(suffix, 1.0)
        value = float(raw) * scale
        tol = 0.5 * 10 ** (-decimals) * scale
        if suffix == "%":
            value, tol = value / 100, tol / 100
        tol += 1e-9
        checked += 1
        if not any(abs(k - value) <= tol for k in known):
            unverified.append(mt.group(0).strip())
    return {"figures_checked": checked, "unverified": unverified,
            "grounding_score": round(1 - len(unverified) / max(checked, 1), 3)}


# ----------------------------------------------------------------------------- LLM agent
def _parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def run_llm_agent(client, model: str = DEFAULT_MODEL, max_turns: int = MAX_TURNS) -> tuple[dict, list[dict]]:
    system = (PROMPTS / "insight_agent_system.md").read_text()
    messages: list[dict] = [{"role": "user", "content": USER_TASK}]
    trace: list[dict] = []
    brief, revised = None, False
    for turn in range(max_turns):
        resp = client.messages.create(model=model, max_tokens=4096, system=system,
                                      tools=anthropic_tool_specs(), messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "tool_use":
            results = []
            for block in resp.content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                t0 = time.time()
                out = call_tool(block.name, block.input)
                trace.append({"turn": turn, "tool": block.name, "input": block.input, "result": out,
                              "ms": round((time.time() - t0) * 1000), "chars": len(json.dumps(out))})
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(out, default=str)[:20_000]})
            messages.append({"role": "user", "content": results})
            continue

        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
        try:
            brief = _parse_json(text)
        except (ValueError, json.JSONDecodeError):
            messages.append({"role": "user", "content": "That was not valid JSON. Return only the JSON object."})
            continue
        g = grounding_check(brief, trace)
        if g["unverified"] and not revised:
            revised = True
            messages.append({"role": "user", "content":
                "Grounding check failed. These figures do not match any tool result: "
                f"{g['unverified']}. Replace each with a figure from a tool result (use run_sql for derived "
                "figures) or remove it, then return the full corrected JSON."})
            continue
        break
    if brief is None:
        raise RuntimeError("Agent did not return a brief within the turn limit.")
    return brief, trace


def ask(client, question: str, model: str = DEFAULT_MODEL, max_turns: int = 8) -> tuple[str, list[dict]]:
    """Free-form Q&A over the same tools (used by the Streamlit 'Ask the data' tab)."""
    system = ("You answer questions about cloud spend for Finance and Engineering. Use the tools; every number "
              "you state must come from a tool result. Answer in at most 5 sentences, money as $X.XM or $XK.")
    messages, trace = [{"role": "user", "content": question}], []
    for turn in range(max_turns):
        resp = client.messages.create(model=model, max_tokens=1500, system=system,
                                      tools=anthropic_tool_specs(), messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text"), trace
        results = []
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                out = call_tool(block.name, block.input)
                trace.append({"turn": turn, "tool": block.name, "input": block.input, "result": out})
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(out, default=str)[:20_000]})
        messages.append({"role": "user", "content": results})
    return "I couldn't finish within the step limit; try a narrower question.", trace


# ----------------------------------------------------------------------------- offline agent
def run_offline_agent() -> tuple[dict, list[dict]]:
    """Fixed plan over the same tools; rules-based writer. Every figure comes from a tool result."""
    trace = []
    def tool(name, **kw):
        out = call_tool(name, kw)
        trace.append({"turn": len(trace), "tool": name, "input": kw, "result": out, "ms": 0,
                      "chars": len(json.dumps(out, default=str))})
        return out

    sc = tool("get_quarter_scorecard")
    drv = tool("get_cost_drivers", dimension="Service Category")
    bud = tool("get_budget_variance")
    an = tool("get_anomalies", lookback_days=120)
    fc = tool("get_forecast")
    opt = tool("get_optimization_opportunities", top_n=8)
    tool("get_unit_economics")

    q = sc["quarters_newest_first"]
    cur = q[0]
    yago = q[4] if len(q) > 4 else None
    insights = []

    insights.append(dict(category="Spend", title=f"{cur['fiscal_quarter_label']} spend {m(cur['net_cost_usd'])}, on budget",
        detail=f"Net cloud spend was {m(cur['net_cost_usd'])}, {p(cur['qoq_growth_pct'], True)} QoQ and "
               f"{p(cur['yoy_growth_pct'], True)} YoY, landing {p(cur['budget_variance_pct'], True)} vs a "
               f"{m(cur['budget_usd'])} budget. Growth is in line with consumption: revenue reached {m(cur['revenue_usd'])}.",
        owner="Product Finance", source_tools=["get_quarter_scorecard"]))

    teams = bud["by_team_current_quarter"]
    over = [t for t in teams if t["variance_pct"] > 0.05]
    if over:
        names = " and ".join(f"{t['team']} ({p(t['variance_pct'], True)}, {m(t['variance_usd'])})" for t in over[:2])
        under = [t for t in teams if t["variance_usd"] < 0]
        insights.append(dict(category="Budget", title=f"{over[0]['eng_org']} is running over budget",
            detail=f"{names} ran over plan. Underruns in {len(under)} other teams offset it this quarter, "
                   f"so the total hides a structural AI/ML overrun.",
            owner=f"VP, {over[0]['eng_org']} + Product Finance", source_tools=["get_budget_variance"]))

    steps = [s for s in drv["qoq_bridge"] if s["step_type"] == "Increase"][:3]
    mv = drv["top_movers_team_x_category"][0]
    insights.append(dict(category="Drivers", title="Compute, GPUs and storage drove the increase",
        detail=f"Spend rose from {m(drv['qoq_bridge'][0]['amount'])} to {m(drv['qoq_bridge'][-1]['amount'])}; "
               + ", ".join(f"{s['step_label']} added {m(s['amount'])}" for s in steps)
               + f". Biggest single mover: {mv['team']} {mv['service_category']} ({p(mv['change_pct'], True)}, {m(mv['change_usd'])}).",
        owner="Engineering cost owners", source_tools=["get_cost_drivers"]))

    if an["incidents"]:
        top = an["incidents"][0]
        insights.append(dict(category="Anomalies",
            title=f"{an['material_incidents']} anomalies cost {m(an['total_excess_cost_usd'])} extra",
            detail=f"The models flagged {an['material_incidents']} material incidents in the last {an['lookback_days']} days. "
                   f"Largest: {top['team']} {top['service_category']} ({top['start_date']} to {top['end_date']}), "
                   f"{m(top['excess_cost_usd'])} above expected; likely cause to be confirmed by {top['team']}.",
            owner=", ".join(sorted({i["team"] for i in an["incidents"]})), source_tools=["get_anomalies"]))

    land = [r for r in fc["quarterly_landing"] if r["budget_usd"] is not None]
    tot = next(r for r in land if r["product_area"] == "All Product Areas")
    risk = max((r for r in land if r["product_area"] != "All Product Areas"), key=lambda r: r["forecast_vs_budget_pct"])
    bt = {b["model"]: b["mean_quarterly_ape"] for b in fc["backtest_mean_quarterly_ape"]}
    insights.append(dict(category="Forecast",
        title=f"{tot['fiscal_quarter_label']} lands near plan; {risk['product_area']} won't",
        detail=f"Total forecast is {m(tot['forecast_cost_usd'])} (P10 {m(tot['p10_cost_usd'])} to P90 {m(tot['p90_cost_usd'])}) vs "
               f"{m(tot['budget_usd'])} budget, but {risk['product_area']} is forecast at {m(risk['forecast_cost_usd'])} vs "
               f"{m(risk['budget_usd'])} ({p(risk['prob_over_budget'])} probability of overrun). "
               f"The {fc['production_model'].replace('_', '-')} model's backtest error is {p(bt[fc['production_model']])} per quarter "
               f"vs {p(bt['run_rate'])} for a run-rate forecast.",
        owner="Product Finance", source_tools=["get_forecast"]))

    lev = {l["lever"]: l for l in opt["by_lever"]}
    top3 = [l for l in opt["by_lever"] if l["annual_savings_usd"] > 0][:3]
    insights.append(dict(category="Optimization",
        title=f"{m(opt['total_annual_savings_usd'])} in annual savings identified",
        detail=f"That is {p(opt['savings_pct_of_run_rate'])} of the {m(opt['annualized_run_rate_usd'])} run-rate "
               f"({m(opt['total_risk_adjusted_annual_usd'])} risk-adjusted). Largest levers: "
               + ", ".join(f"{l['lever'].replace('_', ' ')} {m(l['annual_savings_usd'])}" for l in top3) + ".",
        owner="FinOps + engineering owners", source_tools=["get_optimization_opportunities"]))

    cov = opt["commitment_coverage_trend"]
    if cov[0]["commitment_coverage_pct"] < cov[1]["commitment_coverage_pct"]:
        insights.append(dict(category="Optimization", title="Commitment coverage is slipping",
            detail=f"Coverage of commit-eligible prod usage fell from {p(cov[1]['commitment_coverage_pct'])} in "
                   f"{cov[1]['fiscal_quarter_label']} to {p(cov[0]['commitment_coverage_pct'])} as GPU and compute growth "
                   f"landed on on-demand pricing; new commitments are worth {m(lev['commitment_purchase']['annual_savings_usd'])} a year.",
            owner="Procurement + Product Finance", source_tools=["get_optimization_opportunities"]))

    if yago:
        insights.append(dict(category="Unit Economics", title="Unit costs keep improving",
            detail=f"Cost per 1K credits fell from {usd(yago['net_cost_per_1k_credits'])} in {yago['fiscal_quarter_label']} to "
                   f"{usd(cur['net_cost_per_1k_credits'])}, and cloud COGS dropped from {p(yago['cloud_cogs_pct_revenue'])} to "
                   f"{p(cur['cloud_cogs_pct_revenue'])} of revenue: spend is growing slower than consumption.",
            owner="CFO staff", source_tools=["get_quarter_scorecard", "get_unit_economics"]))

    tg = opt["tagging"]
    insights.append(dict(category="Governance", title=f"{m(tg['untagged_monthly_cost_usd'])} a month has no owner tag",
        detail=f"{tg['untagged_resources']} resources lack an owner tag, so their cost cannot be charged back or acted on.",
        owner="Platform engineering", source_tools=["get_optimization_opportunities"]))

    for i, ins in enumerate(insights, 1):
        ins["rank"] = i

    actions = [
        dict(action=f"Re-forecast the {risk['product_area']} budget for {tot['fiscal_quarter_label']} or approve the overrun before quarter-end",
             owner=f"Product Finance + {risk['product_area']} leadership", est_annual_savings_usd=None, due="30 days"),
        dict(action=f"Terminate the {lev['idle_termination']['recommendations']} idle resources after owner confirmation",
             owner="Engineering cost owners", due="30 days",
             est_annual_savings_usd=lev["idle_termination"]["annual_savings_usd"]),
        dict(action=f"Rightsizing sprint on the {lev['rightsizing']['recommendations']} flagged instances",
             owner="Engineering cost owners", due="60 days",
             est_annual_savings_usd=lev["rightsizing"]["annual_savings_usd"]),
        dict(action="After cleanup, buy 1-year commitments sized to the steady on-demand floor", owner="Procurement",
             due="90 days", est_annual_savings_usd=lev["commitment_purchase"]["annual_savings_usd"]),
        dict(action="Schedule dev and staging compute to business hours", owner="Platform engineering", due="30 days",
             est_annual_savings_usd=lev["nonprod_scheduling"]["annual_savings_usd"]),
        dict(action="Post-incident reviews for recent anomalies and budget alerts on GPU and egress spend",
             owner="Affected teams + FinOps", due="30 days", est_annual_savings_usd=None),
    ]

    headline = (f"{cur['fiscal_quarter_label']} cloud spend landed on budget at {m(cur['net_cost_usd'])}, but AI/ML is "
                f"over plan and will overrun again in {tot['fiscal_quarter_label']}; {m(opt['total_annual_savings_usd'])} "
                f"of identified savings can fund it.")
    risks = [
        f"{risk['product_area']} overrun: {p(risk['prob_over_budget'])} probability of exceeding the {tot['fiscal_quarter_label']} budget.",
        "Committing before rightsizing locks in waste; sequence cleanup first.",
        "Anomalies that recur (GPU clusters, cross-region egress) need guardrails, not one-off fixes.",
    ]
    return dict(headline=headline, insights=insights, risks=risks, recommended_actions=actions), trace


# ----------------------------------------------------------------------------- anomaly notices
def anomaly_notices(trace: list[dict], client=None, model: str = DEFAULT_MODEL) -> str:
    incidents = next((t["result"]["incidents"] for t in trace if t["tool"] == "get_anomalies"), [])
    if not incidents:
        incidents = call_tool("get_anomalies", {"lookback_days": 120})["incidents"]
    template = (PROMPTS / "anomaly_explainer.md").read_text()
    out = ["# Anomaly notices to cost owners\n"]
    for inc in incidents[:3]:
        if client is not None:
            resp = client.messages.create(model=model, max_tokens=400, messages=[
                {"role": "user", "content": template.replace("{incident_json}", json.dumps(inc, default=str))}])
            body = "".join(getattr(b, "text", "") for b in resp.content)
        else:
            hints = inc["root_cause_hints"].split("; ")
            body = (f"{inc['service_category']} spend in `{inc['account_id']}` ran {m(inc['excess_cost_usd'])} above expected "
                    f"from {inc['start_date']} to {inc['end_date']} ({inc['days_flagged']} days, peak "
                    f"{p(inc['peak_lift_pct'])} above normal). Possible causes to check: {', '.join(hints)}. "
                    f"Was this planned work? If not, please add a guardrail (budget alert, quota or auto-shutdown) so it can't recur.")
        out.append(f"## {inc['incident_id']} - {inc['team']} ({inc['severity']})\n\n{body}\n")
    return "\n".join(out)


# ----------------------------------------------------------------------------- render + persist
def render_markdown(brief: dict, grounding: dict, trace: list[dict], mode: str) -> str:
    sc = next(t["result"] for t in trace if t["tool"] == "get_quarter_scorecard")
    cur = sc["quarters_newest_first"][0]
    lines = [f"# Cloud Spend QBR - {cur['fiscal_quarter_label']}", "",
             f"**{brief['headline']}**", "",
             "| Metric | Value |", "|---|---|",
             f"| Net cloud spend | {m(cur['net_cost_usd'])} |",
             f"| QoQ / YoY | {p(cur['qoq_growth_pct'], True)} / {p(cur['yoy_growth_pct'], True)} |",
             f"| vs budget | {p(cur['budget_variance_pct'], True)} |",
             f"| Cloud COGS % revenue | {p(cur['cloud_cogs_pct_revenue'])} |",
             f"| Cost per 1K credits | {usd(cur['net_cost_per_1k_credits'])} |",
             f"| Commitment coverage | {p(cur['commitment_coverage_pct'])} |", "",
             "## Insights", ""]
    for ins in brief["insights"]:
        lines += [f"**{ins['rank']}. {ins['title']}** _({ins['category']}, owner: {ins['owner']})_  ", ins["detail"], ""]
    lines += ["## Risks", ""] + [f"- {r}" for r in brief["risks"]] + ["", "## Recommended actions", "",
              "| Action | Owner | Est. annual savings | Due |", "|---|---|---|---|"]
    for a in brief["recommended_actions"]:
        s = a.get("est_annual_savings_usd")
        lines.append(f"| {a['action']} | {a['owner']} | {m(s) if s else '-'} | {a['due']} |")
    lines += ["", "---",
              f"_Generated {dt.datetime.now():%Y-%m-%d %H:%M} by the insight agent ({mode}); "
              f"{len(trace)} tool calls; grounding check: {grounding['figures_checked']} figures checked, "
              f"{len(grounding['unverified'])} unverified (score {grounding['grounding_score']:.0%})._"]
    if grounding["unverified"]:
        lines.append(f"_Unverified figures: {', '.join(grounding['unverified'])}_")
    return "\n".join(lines) + "\n"


def main(force_offline: bool = False) -> dict:
    client, mode = None, "offline rules-based writer"
    if not force_offline and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            import anthropic
            client = anthropic.Anthropic()
            mode = f"LLM agent, {DEFAULT_MODEL}"
        except ImportError:
            print("  anthropic package not installed - falling back to offline mode")

    brief, trace = run_llm_agent(client) if client else run_offline_agent()
    grounding = grounding_check(brief, trace)
    quarter = next(t["result"]["current_quarter"] for t in trace if t["tool"] == "get_quarter_scorecard")

    OUTPUTS.mkdir(exist_ok=True)
    (OUTPUTS / "qbr_executive_brief.md").write_text(render_markdown(brief, grounding, trace, mode))
    (OUTPUTS / "anomaly_notices.md").write_text(anomaly_notices(trace, client))
    (OUTPUTS / "agent_trace.json").write_text(json.dumps(
        {"mode": mode, "grounding": grounding,
         "calls": [{k: v for k, v in t.items() if k != "result"} for t in trace]}, indent=2, default=str))

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    ins = pd.DataFrame(brief["insights"]).drop(columns=["source_tools"], errors="ignore")
    ins.insert(0, "fiscal_quarter_label", quarter)
    ins["generated_by"], ins["generated_at"] = mode, stamp
    ins["grounding_score"] = grounding["grounding_score"]
    ins.to_csv(MARTS / "ai_insights.csv", index=False)
    acts = pd.DataFrame(brief["recommended_actions"])
    acts.insert(0, "fiscal_quarter_label", quarter)
    acts.to_csv(MARTS / "ai_actions.csv", index=False)
    print(f"  brief written ({mode}) | {len(trace)} tool calls | grounding {grounding['grounding_score']:.0%} "
          f"({grounding['figures_checked']} figures checked)")
    if grounding["unverified"]:
        print("  unverified:", grounding["unverified"])
    return grounding


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="skip the LLM even if ANTHROPIC_API_KEY is set")
    main(force_offline=ap.parse_args().offline)

"""
optimization.py
---------------
Turns the resource inventory, commitment coverage and open anomalies into a ranked,
owner-assigned list of cost-optimization recommendations with $ savings estimates.

Levers (one compute lever per resource, so savings are never double-counted):
  idle_termination     avg CPU < 3% and p95 < 10%                     -> save ~100%
  nonprod_scheduling   non-prod, running ~24x7                         -> run 12h x 5d, save ~64%
  rightsizing          avg CPU < 20% and p95 < 50%                     -> one size down, save ~50%
  storage_tiering      Standard tier, untouched > 90 days              -> infrequent/archive, save ~45%
  commitment_purchase  steady on-demand floor in prod Compute / GPU    -> cover 80% of floor at the commit discount
  anomaly_remediation  material anomaly in the last 45 days           -> active: stop the excess run-rate
                                                                          resolved: one-time impact + guardrail, $0 savings claimed
  tagging_governance   resources with no owner tag                     -> $0 savings, $ exposure tracked

priority_score = annualized savings x confidence / effort weight
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from common import MARTS, OUTPUTS, connect, df

COMMIT_DISCOUNT = 0.30
SCHEDULE_SAVINGS = 1 - (12 * 5) / (24 * 7)     # run 12h on weekdays only
EFFORT_WEIGHT = {"Low": 1.0, "Medium": 1.6, "High": 2.5}


def resource_recs(inv: pd.DataFrame) -> list[dict]:
    recs = []
    for r in inv.itertuples(index=False):
        base = dict(team=r.team, account_id=r.account_id, cloud_provider=r.cloud_provider,
                    environment=r.environment, service_category=r.service_category,
                    resource_id=r.resource_id, current_monthly_cost_usd=r.monthly_cost_usd)
        committed = r.pricing_model == "Committed"
        if r.service_category == "Storage":
            if r.storage_tier == "Standard" and r.last_access_days > 90:
                recs.append({**base, "lever": "storage_tiering", "effort": "Low", "confidence": 0.85,
                             "est_monthly_savings_usd": r.monthly_cost_usd * 0.45,
                             "rationale": f"Not accessed in {r.last_access_days} days; move to an infrequent-access or archive tier."})
            continue
        if r.avg_cpu_util_pct < 3 and r.p95_cpu_util_pct < 10:
            recs.append({**base, "lever": "idle_termination", "effort": "Low", "confidence": 0.70,
                         # committed capacity keeps billing until the commitment is reassigned -> count half
                         "est_monthly_savings_usd": r.monthly_cost_usd * (0.5 if committed else 1.0),
                         "rationale": f"Avg CPU {r.avg_cpu_util_pct}% / p95 {r.p95_cpu_util_pct}% over 30 days; confirm with owner and terminate."
                                      + (" Committed capacity: reassign the commitment to another workload." if committed else "")})
        elif r.environment != "prod" and r.runtime_hours_30d >= 700:
            recs.append({**base, "lever": "nonprod_scheduling", "effort": "Low", "confidence": 0.90,
                         "est_monthly_savings_usd": r.monthly_cost_usd * SCHEDULE_SAVINGS,
                         "rationale": f"{r.environment} resource running {r.runtime_hours_30d}h of 720h; schedule to business hours (12h x 5d)."})
        elif r.avg_cpu_util_pct < 20 and r.p95_cpu_util_pct < 50:
            recs.append({**base, "lever": "rightsizing", "effort": "Medium",
                         "confidence": 0.50 if committed else 0.75,
                         "est_monthly_savings_usd": r.monthly_cost_usd * 0.50,
                         "rationale": f"{r.resource_type}: avg CPU {r.avg_cpu_util_pct}%, p95 {r.p95_cpu_util_pct}%; downsize one instance size."
                                      + (" Savings realized at commitment renewal." if committed else "")})
    return recs


def commitment_recs(con) -> list[dict]:
    d = df(con, """
        SELECT usage_date, account_id, team, cloud_provider, service_category,
               SUM(CASE WHEN pricing_model = 'On-Demand' THEN net_cost_usd ELSE 0 END) AS ondemand_net
        FROM marts.fct_daily_spend
        WHERE environment = 'prod' AND service_category IN ('Compute', 'AI Accelerators')
          AND usage_date > (SELECT MAX(usage_date) FROM marts.fct_daily_spend) - INTERVAL '60 days'
        GROUP BY 1, 2, 3, 4, 5""")
    recs = []
    for (acct, team, cloud, cat), g in d.groupby(["account_id", "team", "cloud_provider", "service_category"]):
        floor = np.percentile(g["ondemand_net"], 10)          # steady on-demand you pay every day
        coverable = 0.8 * floor * 30.4
        if coverable < 5_000:
            continue
        recs.append(dict(team=team, account_id=acct, cloud_provider=cloud, environment="prod",
                         service_category=cat, resource_id=None, lever="commitment_purchase",
                         current_monthly_cost_usd=g["ondemand_net"].mean() * 30.4,
                         est_monthly_savings_usd=coverable * COMMIT_DISCOUNT, effort="Medium", confidence=0.85,
                         rationale=f"P10 daily on-demand spend is ${floor:,.0f} over 60 days; a 1-yr commitment "
                                   f"covering 80% of that floor (~${coverable:,.0f}/mo) saves ~{COMMIT_DISCOUNT:.0%}. "
                                   f"Sequence after rightsizing/idle cleanup so you don't commit to waste."))
    return recs


def anomaly_recs(con) -> list[dict]:
    """Recent material incidents. Only a still-active incident counts as run-rate savings;
    a resolved one is a one-time impact plus a post-incident review (no savings claimed)."""
    last_day = pd.Timestamp(con.execute("SELECT MAX(usage_date) FROM marts.fct_daily_spend").fetchone()[0])
    inc = df(con, """
        SELECT * FROM ml.anomaly_incidents
        WHERE status = 'Open' AND severity IN ('Critical', 'High', 'Medium')
          AND end_date >= (SELECT MAX(usage_date) FROM marts.fct_daily_spend) - INTERVAL '45 days'""")
    recs = []
    for r in inc.itertuples():
        start, end = pd.Timestamp(r.start_date).date(), pd.Timestamp(r.end_date).date()
        active = pd.Timestamp(r.end_date) >= last_day - pd.Timedelta(days=1)
        daily_excess = r.excess_cost_usd / r.days_flagged
        recs.append(dict(
            team=r.team, account_id=r.account_id, cloud_provider=r.cloud_provider,
            environment=r.environment, service_category=r.service_category, resource_id=None,
            lever="anomaly_remediation", current_monthly_cost_usd=r.actual_cost_usd / r.days_flagged * 30.4,
            est_monthly_savings_usd=daily_excess * 30.4 if active else 0.0,
            one_time_impact_usd=round(r.excess_cost_usd, 0),
            effort="Low", confidence=0.60 if active else 1.0,
            rationale=(f"{r.incident_id} is still active ({start} onward, ${daily_excess:,.0f}/day excess): stop the workload causing it."
                       if active else
                       f"{r.incident_id} ({r.severity}, {start} to {end}) cost ${r.excess_cost_usd:,.0f} one-time and has stopped. "
                       f"Run a post-incident review and add a guardrail (budget alert / quota) so it can't recur.")))
    return recs


def main() -> dict:
    con = connect()
    inv = df(con, "SELECT * FROM raw.resource_inventory")
    recs = pd.DataFrame(resource_recs(inv) + commitment_recs(con) + anomaly_recs(con))
    recs["est_monthly_savings_usd"] = recs["est_monthly_savings_usd"].round(2)
    recs["est_annual_savings_usd"] = (recs["est_monthly_savings_usd"] * 12).round(0)
    recs["priority_score"] = (recs["est_annual_savings_usd"] * recs["confidence"] /
                              recs["effort"].map(EFFORT_WEIGHT)).round(0)
    recs = recs.sort_values("priority_score", ascending=False).reset_index(drop=True)
    recs.insert(0, "rec_id", [f"REC-{i + 1:04d}" for i in range(len(recs))])
    recs["status"] = "Open"

    untagged = inv[inv["owner_tag"].isna()]
    governance = dict(untagged_resources=len(untagged),
                      untagged_monthly_cost_usd=round(untagged["monthly_cost_usd"].sum(), 0))

    lever_summary = recs.groupby("lever").agg(
        recommendations=("rec_id", "count"),
        monthly_savings_usd=("est_monthly_savings_usd", "sum"),
        annual_savings_usd=("est_annual_savings_usd", "sum"),
        risk_adjusted_annual_usd=("est_annual_savings_usd", lambda s: (s * recs.loc[s.index, "confidence"]).sum()),
    ).round(0).sort_values("annual_savings_usd", ascending=False).reset_index()

    con.register("recs_df", recs)
    con.execute("CREATE OR REPLACE TABLE ml.optimization_recommendations AS SELECT * FROM recs_df")
    con.register("lever_df", lever_summary)
    con.execute("CREATE OR REPLACE TABLE ml.optimization_lever_summary AS SELECT * FROM lever_df")
    monthly_spend = con.execute("""SELECT SUM(net_cost_usd) FROM marts.fct_daily_spend
        WHERE usage_date > (SELECT MAX(usage_date) FROM marts.fct_daily_spend) - INTERVAL '30 days'""").fetchone()[0]
    con.close()

    recs.to_csv(MARTS / "ml_optimization_recommendations.csv", index=False)
    lever_summary.to_csv(MARTS / "ml_optimization_lever_summary.csv", index=False)
    summary = dict(recommendations=len(recs),
                   annual_savings_usd=float(recs["est_annual_savings_usd"].sum()),
                   risk_adjusted_annual_savings_usd=float(lever_summary["risk_adjusted_annual_usd"].sum()),
                   pct_of_annualized_run_rate=round(recs["est_monthly_savings_usd"].sum() / float(monthly_spend), 4),
                   **governance)
    (OUTPUTS / "model_metrics").mkdir(parents=True, exist_ok=True)
    (OUTPUTS / "model_metrics" / "optimization_summary.json").write_text(json.dumps(summary, indent=2))
    print(f"  {len(recs)} recommendations | ${summary['annual_savings_usd']/1e6:,.1f}M annual "
          f"(${summary['risk_adjusted_annual_savings_usd']/1e6:,.1f}M risk-adjusted) | "
          f"{summary['pct_of_annualized_run_rate']:.1%} of run-rate")
    return summary


if __name__ == "__main__":
    main()

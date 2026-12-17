"""
generate_data.py
----------------
Generates a realistic, fully synthetic multi-cloud billing dataset for a data-cloud
software company (AWS / Azure / GCP), shaped like the cost data a Product Finance
team analyzes: daily billing line items, an account->team tag map, an org hierarchy,
monthly budgets, consumption revenue (credits), a resource-inventory snapshot used
for optimization, and a ground-truth file of injected cost anomalies so the ML
models can be scored.

Everything is synthetic. No real company data is used or implied.

Output: data/raw/*.csv
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

RNG = np.random.default_rng(42)
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

START = pd.Timestamp("2024-11-01")
END = pd.Timestamp("2026-10-31")          # last closed day = end of fiscal Q3 FY2027
PLAN_END = pd.Timestamp("2027-01-31")     # budgets run to fiscal year end
DATES = pd.date_range(START, END, freq="D")
PLAN_DATES = pd.date_range(START, PLAN_END, freq="D")

ENTERPRISE_DISCOUNT = 0.12   # negotiated discount on all list prices
COMMIT_DISCOUNT = 0.30       # additional discount on committed (RI / savings plan) usage
PRICE_PER_CREDIT = 2.40      # synthetic blended price used to convert credits -> revenue

CATEGORIES = ["Compute", "Storage", "Data Transfer", "Database",
              "AI Accelerators", "Observability", "Support & Other"]

SERVICES = {
    "AWS":   {"Compute": "Amazon EC2", "Storage": "Amazon S3", "Data Transfer": "AWS Data Transfer",
              "Database": "Amazon RDS", "AI Accelerators": "EC2 GPU Instances",
              "Observability": "Amazon CloudWatch", "Support & Other": "AWS Support & Misc"},
    "Azure": {"Compute": "Virtual Machines", "Storage": "Blob Storage", "Data Transfer": "Bandwidth",
              "Database": "Azure SQL Database", "AI Accelerators": "GPU Virtual Machines",
              "Observability": "Azure Monitor", "Support & Other": "Azure Support & Misc"},
    "GCP":   {"Compute": "Compute Engine", "Storage": "Cloud Storage", "Data Transfer": "Network Egress",
              "Database": "Cloud SQL", "AI Accelerators": "GPU Accelerators",
              "Observability": "Cloud Logging", "Support & Other": "GCP Support & Misc"},
}
REGIONS = {"AWS": ["us-west-2", "us-east-1"], "Azure": ["eastus2", "westeurope"], "GCP": ["us-central1"]}

# unit, list price per unit (used to back out usage quantity)
UNITS = {"Compute": ("vCPU-hours", 0.042), "Storage": ("GB-days", 0.021 / 30),
         "Data Transfer": ("GB", 0.05), "Database": ("instance-hours", 0.90),
         "AI Accelerators": ("GPU-hours", 3.20), "Observability": ("GB ingested", 0.50),
         "Support & Other": ("USD", 1.0)}

NOISE = {"Compute": 0.05, "Storage": 0.015, "Data Transfer": 0.09, "Database": 0.03,
         "AI Accelerators": 0.10, "Observability": 0.06, "Support & Other": 0.03}

# ---------------------------------------------------------------------------
# Org hierarchy: team -> eng org -> product area. base = list $/day at START.
# ---------------------------------------------------------------------------
TEAMS = [
    # team, code, eng_org, product_area, vp_owner, cost_center, base_daily, monthly_growth, mix
    ("Query Engine", "qe", "Core Platform", "Data Warehouse", "VP, Core Platform", "CC-1010", 120_000, 0.022,
     {"Compute": .72, "Storage": .05, "Data Transfer": .06, "Database": .05, "Observability": .05, "Support & Other": .07}),
    ("Storage Layer", "sl", "Core Platform", "Data Lake & Storage", "VP, Core Platform", "CC-1020", 85_000, 0.026,
     {"Compute": .18, "Storage": .62, "Data Transfer": .10, "Database": .03, "Observability": .03, "Support & Other": .04}),
    ("Metadata Services", "md", "Core Platform", "Data Warehouse", "VP, Core Platform", "CC-1030", 30_000, 0.018,
     {"Compute": .30, "Storage": .08, "Data Transfer": .04, "Database": .48, "Observability": .05, "Support & Other": .05}),
    ("Streaming Ingest", "si", "Core Platform", "Data Lake & Storage", "VP, Core Platform", "CC-1040", 34_000, 0.028,
     {"Compute": .48, "Storage": .14, "Data Transfer": .26, "Database": .02, "Observability": .06, "Support & Other": .04}),
    ("ML Training", "mlt", "AI/ML Platform", "AI/ML", "VP, AI/ML Platform", "CC-2010", 25_000, 0.055,
     {"Compute": .14, "Storage": .10, "Data Transfer": .03, "AI Accelerators": .68, "Observability": .02, "Support & Other": .03}),
    ("AI Inference", "aii", "AI/ML Platform", "AI/ML", "VP, AI/ML Platform", "CC-2020", 18_000, 0.065,
     {"Compute": .28, "Storage": .05, "Data Transfer": .06, "AI Accelerators": .55, "Observability": .03, "Support & Other": .03}),
    ("Data Sharing", "ds", "Data Apps & Collaboration", "Collaboration & Sharing", "VP, Data Apps", "CC-3010", 40_000, 0.024,
     {"Compute": .30, "Storage": .18, "Data Transfer": .42, "Database": .03, "Observability": .03, "Support & Other": .04}),
    ("Native Apps", "na", "Data Apps & Collaboration", "Collaboration & Sharing", "VP, Data Apps", "CC-3020", 22_000, 0.030,
     {"Compute": .58, "Storage": .12, "Data Transfer": .08, "Database": .12, "Observability": .05, "Support & Other": .05}),
    ("Observability", "obs", "Infrastructure", "Shared Infrastructure", "VP, Infrastructure", "CC-4010", 28_000, 0.015,
     {"Compute": .22, "Storage": .20, "Data Transfer": .04, "Database": .06, "Observability": .44, "Support & Other": .04}),
    ("CI/CD & Dev Productivity", "cicd", "Infrastructure", "Shared Infrastructure", "VP, Infrastructure", "CC-4020", 26_000, 0.012,
     {"Compute": .74, "Storage": .12, "Data Transfer": .03, "Database": .03, "Observability": .04, "Support & Other": .04}),
    ("Security & Compliance", "sec", "Infrastructure", "Shared Infrastructure", "VP, Infrastructure", "CC-4030", 14_000, 0.010,
     {"Compute": .40, "Storage": .22, "Data Transfer": .05, "Database": .10, "Observability": .15, "Support & Other": .08}),
]

# Accounts per team: (provider, environment, share of team cost, launch date)
DEFAULT_ACCOUNTS = [("AWS", "prod", .58), ("Azure", "prod", .20), ("GCP", "prod", .12),
                    ("AWS", "dev", .07), ("AWS", "staging", .03)]
ACCOUNT_OVERRIDES = {
    "mlt":  [("AWS", "prod", .70), ("GCP", "prod", .20), ("AWS", "dev", .10)],
    "aii":  [("AWS", "prod", .80), ("Azure", "prod", .00), ("AWS", "dev", .12), ("AWS", "staging", .08)],
    "cicd": [("AWS", "dev", .60), ("AWS", "staging", .40)],
    "sec":  [("AWS", "prod", .65), ("Azure", "prod", .25), ("AWS", "dev", .10)],
    "obs":  [("AWS", "prod", .60), ("Azure", "prod", .18), ("GCP", "prod", .14), ("AWS", "dev", .08)],
}
# AI Inference launches an Azure region in May 2026 (a legitimate step-change, NOT an anomaly)
LAUNCH = {("aii", "Azure", "prod"): (pd.Timestamp("2026-05-01"), 9_000)}

# ---------------------------------------------------------------------------
# Injected anomalies (ground truth). multiplier applies to list cost of that series.
# ---------------------------------------------------------------------------
ANOMALIES = [
    dict(anomaly_id="GT-01", team_code="qe", provider="AWS", env="prod", category="Compute",
         start="2025-06-10", end="2025-06-13", multiplier=1.8,
         root_cause="Autoscaler regression after release kept warehouse clusters scaled out"),
    dict(anomaly_id="GT-02", team_code="cicd", provider="AWS", env="dev", category="Compute",
         start="2025-12-22", end="2026-01-02", multiplier=2.6,
         root_cause="Load-test cluster left running over the holiday freeze"),
    dict(anomaly_id="GT-03", team_code="obs", provider="GCP", env="prod", category="Observability",
         start="2026-03-05", end="2026-03-06", multiplier=6.0,
         root_cause="DEBUG-level logging enabled in production for a hotfix and not reverted"),
    dict(anomaly_id="GT-04", team_code="mlt", provider="AWS", env="prod", category="AI Accelerators",
         start="2026-08-11", end="2026-08-19", multiplier=2.4,
         root_cause="Orphaned GPU training cluster after a failed job-scheduler handoff"),
    dict(anomaly_id="GT-05", team_code="ds", provider="Azure", env="prod", category="Data Transfer",
         start="2026-09-14", end="2026-09-20", multiplier=4.0,
         root_cause="Misconfigured cross-region replication policy duplicating egress"),
    dict(anomaly_id="GT-06", team_code="sl", provider="AWS", env="prod", category="Storage",
         start="2026-10-20", end="2026-10-25", multiplier=1.7,
         root_cause="Request storm from a retry loop in a lifecycle-management job"),
]


def coverage_curve(dates: pd.DatetimeIndex, category: str) -> np.ndarray:
    """Share of usage covered by commitments (RIs / savings plans). Steps up on purchases."""
    if category == "Compute":
        return np.select([dates < "2025-08-01", dates < "2026-02-01"], [0.55, 0.62], 0.70)
    if category == "AI Accelerators":
        return np.select([dates < "2026-02-01"], [0.30], 0.42)
    return np.zeros(len(dates))


def weekly_factor(dates: pd.DatetimeIndex, env: str, category: str) -> np.ndarray:
    weekend = dates.dayofweek >= 5
    if category in ("Storage", "Support & Other"):
        return np.ones(len(dates))
    if env == "prod":
        drop = 0.85 if category == "Data Transfer" else 0.92
    else:
        drop = 0.50
    return np.where(weekend, drop, 1.0)


def holiday_factor(dates: pd.DatetimeIndex, env: str, category: str) -> np.ndarray:
    if category in ("Storage", "Support & Other"):
        return np.ones(len(dates))
    md = dates.month * 100 + dates.day
    holiday = (md >= 1224) | (md <= 101)
    return np.where(holiday, 0.35 if env != "prod" else 0.90, 1.0)


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)

    team_rows, account_rows = [], []
    billing_frames, baseline_frames = [], []
    months_plan = (PLAN_DATES - START).days.values / 30.44
    n_obs = len(DATES)

    for (team, code, org, area, vp, cc, base, growth, mix) in TEAMS:
        team_rows.append(dict(team=team, team_code=code, eng_org=org, product_area=area,
                              vp_owner=vp, cost_center=cc))
        for provider, env, share in ACCOUNT_OVERRIDES.get(code, DEFAULT_ACCOUNTS):
            region = REGIONS[provider][0] if env != "prod" or provider != "AWS" else \
                REGIONS[provider][RNG.integers(0, 2)]
            account_id = f"{provider.lower()}-{code}-{env}"
            launch, launch_base = LAUNCH.get((code, provider, env), (START, None))
            account_rows.append(dict(account_id=account_id,
                                     account_name=f"{team} - {provider} {env.title()}",
                                     cloud_provider=provider, region=region, environment=env,
                                     team=team, launch_date=launch.date()))

            for cat, w in mix.items():
                if launch_base is not None:
                    acct_base = launch_base * w
                    # launched account: grows from launch date
                    m = np.clip((PLAN_DATES - launch).days.values / 30.44, 0, None)
                else:
                    acct_base = base * share * w
                    m = months_plan
                g = growth * RNG.uniform(0.85, 1.15)
                if cat == "Storage":
                    g = max(g, 0.02)  # storage only ever accumulates
                trend = acct_base * (1 + g) ** m

                # legitimate structural change: big customer migration onto Storage Layer
                if code == "sl" and cat == "Storage":
                    ramp = np.clip((PLAN_DATES - pd.Timestamp("2025-09-01")).days.values / 14, 0, 1)
                    trend = trend * (1 + 0.25 * ramp)

                seasonal = weekly_factor(PLAN_DATES, env, cat) * holiday_factor(PLAN_DATES, env, cat)
                baseline_list = trend * seasonal
                active = PLAN_DATES >= launch
                baseline_list = np.where(active, baseline_list, 0.0)

                cov = coverage_curve(PLAN_DATES, cat) if env == "prod" else np.zeros(len(PLAN_DATES))
                baseline_net = baseline_list * (1 - ENTERPRISE_DISCOUNT) * (1 - cov * COMMIT_DISCOUNT)
                baseline_frames.append(pd.DataFrame({"date": PLAN_DATES, "team": team,
                                                     "product_area": area, "environment": env,
                                                     "baseline_net": baseline_net}))

                # ---- observed (actuals) ----
                obs_list = baseline_list[:n_obs] * RNG.lognormal(0, NOISE[cat], n_obs)
                excess_mult = np.ones(n_obs)
                for a in ANOMALIES:
                    if (a["team_code"], a["provider"], a["env"], a["category"]) == (code, provider, env, cat):
                        hit = (DATES >= a["start"]) & (DATES <= a["end"])
                        excess_mult[hit] = a["multiplier"]
                total_list = obs_list * excess_mult
                normal_list = obs_list
                cov_o = cov[:n_obs]
                committed_list = normal_list * cov_o            # commitments don't flex with spikes
                ondemand_list = total_list - committed_list     # all excess lands on on-demand

                svc = SERVICES[provider][cat]
                unit, unit_price = UNITS[cat]
                keep = active[:n_obs]
                for pricing, lst, disc in (("Committed", committed_list, COMMIT_DISCOUNT),
                                           ("On-Demand", ondemand_list, 0.0)):
                    if pricing == "Committed" and cov_o.max() == 0:
                        continue
                    net = lst * (1 - ENTERPRISE_DISCOUNT) * (1 - disc)
                    billing_frames.append(pd.DataFrame({
                        "usage_date": DATES[keep].date,
                        "cloud_provider": provider,
                        "account_id": account_id,
                        "region": region,
                        "service_category": cat,
                        "service_name": svc,
                        "pricing_model": pricing,
                        "usage_quantity": np.round(lst[keep] / unit_price, 2),
                        "usage_unit": unit,
                        "list_cost_usd": np.round(lst[keep], 2),
                        "net_cost_usd": np.round(net[keep], 2),
                    }))

    teams = pd.DataFrame(team_rows)
    accounts = pd.DataFrame(account_rows)
    billing = pd.concat(billing_frames, ignore_index=True)
    billing = billing[billing["list_cost_usd"] > 0].sort_values(
        ["usage_date", "account_id", "service_category", "pricing_model"]).reset_index(drop=True)
    billing.insert(0, "line_item_id", np.arange(1, len(billing) + 1))
    baseline = pd.concat(baseline_frames, ignore_index=True)

    # ---- budgets: set once per fiscal year (Feb-Jan) from the plan, with planning bias ----
    baseline["month_start"] = baseline["date"].dt.to_period("M").dt.to_timestamp()
    baseline["fiscal_year"] = baseline["date"].dt.year + (baseline["date"].dt.month >= 2).astype(int)
    monthly_plan = baseline.groupby(["month_start", "fiscal_year", "team"], as_index=False)["baseline_net"].sum()
    bias = {}
    for team, *_ in TEAMS:
        for fy in (2025, 2026, 2027):
            bias[(team, fy)] = RNG.normal(1.025, 0.03)
    # FY2027 plan under-called AI growth; CI/CD over-budgeted
    for t in ("ML Training", "AI Inference"):
        bias[(t, 2027)] = 0.88
    bias[("CI/CD & Dev Productivity", 2027)] = 1.08
    monthly_plan["budget_usd"] = (monthly_plan.apply(
        lambda r: r["baseline_net"] * bias[(r["team"], r["fiscal_year"])], axis=1) / 1000).round() * 1000
    budgets = monthly_plan[["month_start", "team", "budget_usd"]].rename(columns={"month_start": "budget_month"})
    budgets["budget_month"] = budgets["budget_month"].dt.date

    # ---- consumption revenue (credits) by product area ----
    obs_base = baseline[(baseline["date"] <= END) & (baseline["environment"] == "prod") &
                        (baseline["product_area"] != "Shared Infrastructure")]
    daily_area = obs_base.groupby(["date", "product_area"], as_index=False)["baseline_net"].sum()
    t = (daily_area["date"] - START).dt.days.values / (END - START).days
    ratio = 0.36 - 0.06 * t  # cloud cost as % of revenue improves over time (scale efficiencies)
    ratio = ratio * RNG.lognormal(0, 0.03, len(daily_area))
    weekend = daily_area["date"].dt.dayofweek >= 5
    revenue = daily_area["baseline_net"] / ratio * np.where(weekend, 0.86, 1.04)
    consumption = pd.DataFrame({
        "usage_date": daily_area["date"].dt.date,
        "product_area": daily_area["product_area"],
        "credits_consumed": np.round(revenue / PRICE_PER_CREDIT, 0),
        "consumption_revenue_usd": np.round(revenue, 2),
    })

    # ---- resource inventory snapshot (trailing 30 days) for optimization ----
    last30 = billing[pd.to_datetime(billing["usage_date"]) > END - pd.Timedelta(days=30)]
    acct_cat = last30.groupby(["account_id", "cloud_provider", "service_category", "service_name"],
                              as_index=False)["net_cost_usd"].sum()
    acct_cat = acct_cat.merge(accounts[["account_id", "environment", "team"]], on="account_id")
    inv_rows = []
    sizes = ["large", "xlarge", "2xlarge", "4xlarge", "8xlarge", "12xlarge", "16xlarge"]
    families = {"Compute": "general", "Database": "db", "AI Accelerators": "gpu"}
    rid = 0
    for r in acct_cat.itertuples(index=False):
        if r.service_category not in ("Compute", "Database", "AI Accelerators", "Storage"):
            continue
        n = int(np.clip(r.net_cost_usd / 30_000, 3, 60))
        costs = RNG.dirichlet(np.full(n, 0.8)) * r.net_cost_usd
        prod = r.environment == "prod"
        for c in costs:
            rid += 1
            row = dict(resource_id=f"res-{rid:05d}", account_id=r.account_id, cloud_provider=r.cloud_provider,
                       service_category=r.service_category, service_name=r.service_name,
                       environment=r.environment, team=r.team, monthly_cost_usd=round(c, 2),
                       owner_tag=None if RNG.random() < 0.06 else r.team)
            if r.service_category == "Storage":
                row.update(resource_type="object-bucket",
                           storage_tier="Standard" if RNG.random() > 0.15 else "Infrequent Access",
                           last_access_days=int(np.clip(RNG.lognormal(3.2, 1.1), 0, 900)),
                           avg_cpu_util_pct=None, p95_cpu_util_pct=None, runtime_hours_30d=None,
                           pricing_model=None)
            else:
                u = RNG.random()
                if u < (0.04 if prod else 0.08):
                    avg = RNG.uniform(0.5, 3.0)                  # idle
                elif u < (0.22 if prod else 0.38):
                    avg = RNG.beta(2, 12) * 100                  # under-utilized
                else:
                    avg = RNG.beta(4, 5) * 100                   # healthy
                p95 = min(100.0, avg * RNG.uniform(1.3, 2.2))
                runtime = 720 if (prod or RNG.random() < 0.7) else int(RNG.uniform(200, 400))
                covered = prod and RNG.random() < (0.70 if r.service_category == "Compute" else 0.42)
                row.update(resource_type=f"{families[r.service_category]}.{RNG.choice(sizes)}",
                           storage_tier=None, last_access_days=None,
                           avg_cpu_util_pct=round(avg, 1), p95_cpu_util_pct=round(p95, 1),
                           runtime_hours_30d=runtime,
                           pricing_model="Committed" if covered else "On-Demand")
            inv_rows.append(row)
    inventory = pd.DataFrame(inv_rows)

    # ---- ground truth ----
    code_to_team = {code: team for (team, code, *_) in TEAMS}
    gt = pd.DataFrame(ANOMALIES)
    gt["team"] = gt["team_code"].map(code_to_team)
    gt["account_id"] = gt["provider"].str.lower() + "-" + gt["team_code"] + "-" + gt["env"]
    gt = gt[["anomaly_id", "start", "end", "team", "account_id", "provider", "category", "multiplier", "root_cause"]]

    # ---- write ----
    billing.to_csv(RAW / "cloud_billing_line_items.csv", index=False)
    accounts.to_csv(RAW / "dim_account.csv", index=False)
    teams.to_csv(RAW / "dim_team.csv", index=False)
    budgets.to_csv(RAW / "team_budgets.csv", index=False)
    consumption.to_csv(RAW / "consumption_revenue.csv", index=False)
    inventory.to_csv(RAW / "resource_inventory.csv", index=False)
    gt.to_csv(RAW / "anomaly_ground_truth.csv", index=False)

    # ---- planned-change calendar (what Finance already knows about) ----
    pd.DataFrame([
        dict(event_id="EVT-01", start="2025-09-01", end="2025-09-30", team="Storage Layer", cloud_provider=None,
             service_category="Storage", event_type="Planned migration",
             description="Large customer data migration onto the storage layer (+25% stored data)"),
        dict(event_id="EVT-02", start="2026-05-01", end="2026-05-31", team="AI Inference", cloud_provider="Azure",
             service_category=None, event_type="Region launch",
             description="AI Inference launched on Azure"),
        dict(event_id="EVT-03", start="2026-02-01", end="2026-02-01", team=None, cloud_provider=None,
             service_category="Compute", event_type="Commitment purchase",
             description="New compute savings plan / reserved capacity took effect"),
    ]).to_csv(RAW / "known_events.csv", index=False)

    summary = {
        "billing_rows": len(billing),
        "accounts": len(accounts),
        "teams": len(teams),
        "date_range": [str(DATES.min().date()), str(DATES.max().date())],
        "total_net_cost_usd": round(billing["net_cost_usd"].sum(), 0),
        "resources": len(inventory),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

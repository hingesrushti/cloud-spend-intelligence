# Cloud Spend QBR - FY2027-Q3

**FY2027-Q3 cloud spend landed on budget at $62.1M, but AI/ML is over plan and will overrun again in FY2027-Q4; $38.7M of identified savings can fund it.**

| Metric | Value |
|---|---|
| Net cloud spend | $62.1M |
| QoQ / YoY | +10.5% / +43.8% |
| vs budget | +0.2% |
| Cloud COGS % revenue | 33.8% |
| Cost per 1K credits | $944 |
| Commitment coverage | 62.1% |

## Insights

**1. FY2027-Q3 spend $62.1M, on budget** _(Spend, owner: Product Finance)_  
Net cloud spend was $62.1M, +10.5% QoQ and +43.8% YoY, landing +0.2% vs a $62.0M budget. Growth is in line with consumption: revenue reached $157.8M.

**2. AI/ML Platform is running over budget** _(Budget, owner: VP, AI/ML Platform + Product Finance)_  
ML Training (+21.8%, $1.1M) and AI Inference (+13.6%, $751K) ran over plan. Underruns in 9 other teams offset it this quarter, so the total hides a structural AI/ML overrun.

**3. Compute, GPUs and storage drove the increase** _(Drivers, owner: Engineering cost owners)_  
Spend rose from $56.2M to $62.1M; Compute added $1.6M, AI Accelerators added $1.6M, Storage added $1.5M. Biggest single mover: Storage Layer Storage (+11.1%, $988K).

**4. 3 anomalies cost $795K extra** _(Anomalies, owner: Data Sharing, ML Training, Storage Layer)_  
The models flagged 3 material incidents in the last 120 days. Largest: ML Training AI Accelerators (2026-08-11 to 2026-08-19), $437K above expected; likely cause to be confirmed by ML Training.

**5. FY2027-Q4 lands near plan; AI/ML won't** _(Forecast, owner: Product Finance)_  
Total forecast is $66.3M (P10 $65.3M to P90 $67.4M) vs $66.8M budget, but AI/ML is forecast at $14.4M vs $12.5M (99.9% probability of overrun). The log-linear model's backtest error is 1.2% per quarter vs 5.9% for a run-rate forecast.

**6. $38.7M in annual savings identified** _(Optimization, owner: FinOps + engineering owners)_  
That is 15.3% of the $253.1M run-rate ($30.1M risk-adjusted). Largest levers: rightsizing $11.5M, commitment purchase $9.5M, nonprod scheduling $8.5M.

**7. Commitment coverage is slipping** _(Optimization, owner: Procurement + Product Finance)_  
Coverage of commit-eligible prod usage fell from 63.5% in FY2027-Q2 to 62.1% as GPU and compute growth landed on on-demand pricing; new commitments are worth $9.5M a year.

**8. Unit costs keep improving** _(Unit Economics, owner: CFO staff)_  
Cost per 1K credits fell from $1,049 in FY2026-Q3 to $944, and cloud COGS dropped from 37.2% to 33.8% of revenue: spend is growing slower than consumption.

**9. $1.0M a month has no owner tag** _(Governance, owner: Platform engineering)_  
41 resources lack an owner tag, so their cost cannot be charged back or acted on.

## Risks

- AI/ML overrun: 99.9% probability of exceeding the FY2027-Q4 budget.
- Committing before rightsizing locks in waste; sequence cleanup first.
- Anomalies that recur (GPU clusters, cross-region egress) need guardrails, not one-off fixes.

## Recommended actions

| Action | Owner | Est. annual savings | Due |
|---|---|---|---|
| Re-forecast the AI/ML budget for FY2027-Q4 or approve the overrun before quarter-end | Product Finance + AI/ML leadership | - | 30 days |
| Terminate the 22 idle resources after owner confirmation | Engineering cost owners | $5.3M | 30 days |
| Rightsizing sprint on the 71 flagged instances | Engineering cost owners | $11.5M | 60 days |
| After cleanup, buy 1-year commitments sized to the steady on-demand floor | Procurement | $9.5M | 90 days |
| Schedule dev and staging compute to business hours | Platform engineering | $8.5M | 30 days |
| Post-incident reviews for recent anomalies and budget alerts on GPU and egress spend | Affected teams + FinOps | - | 30 days |

---
_Generated 2026-12-17 16:10 by the insight agent (offline rules-based writer); 7 tool calls; grounding check: 47 figures checked, 0 unverified (score 100%)._

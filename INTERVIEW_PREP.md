# Interview Prep — Cloud Spend Intelligence

## Resume bullets (pick 3)

- Built an end-to-end cloud cost BI project on 220K rows of synthetic multi-cloud billing data: Snowflake-dialect SQL data model (raw → staging → marts, fiscal calendar, 11 automated data-quality tests) feeding five Tableau dashboards and a QBR story.
- Developed cost-anomaly detection (seasonal robust z-score + Isolation Forest) that caught 6/6 injected incidents on day one with 100% precision on material alerts, and suppressed planned-change false alarms with a known-events calendar.
- Built a backtested spend forecast (log-linear vs Holt-Winters vs run-rate) with 1.2% mean quarterly error vs 5.9% for a run-rate baseline, with P10–P90 bands and probability of landing over budget.
- Designed a rules-based optimization engine (rightsizing, scheduling, commitments, storage tiering) that surfaced $38.7M of annual savings ($30.1M risk-adjusted), each recommendation owner-assigned and priority-scored.
- Built a tool-using LLM agent that gathers data from governed SQL, writes the executive QBR brief, and verifies every dollar and percent against tool results before publishing (self-correcting on failure); shipped a Streamlit workbench with plain-English Q&A.

Say "synthetic data" up front. It's a strength: you designed the data to test your models, and you can prove recall because you know the ground truth.

---

## 5-minute demo script

1. **(30s) The problem.** "Product Finance needs to tell Engineering and the CFO where cloud spend landed, why, what's abnormal, where it's heading, and what to do. I built the system that answers those five questions every quarter."
2. **(60s) Executive dashboard.** On budget at $62.1M, +10.5% QoQ. Then: "The total hides something", and click Budget Variance: ML Training +21.8%, AI Inference +13.6%, offset by underruns elsewhere.
3. **(45s) Drivers.** Waterfall by service category, then switch the parameter to Team. Heatmap: ML Training GPUs +29.5%.
4. **(60s) Anomaly Monitor.** Click INC-001: an orphaned GPU cluster, $437K over 9 days, caught the first day. Mention the holiday case: spend that looked normal for a weekday was 2.6× normal for holiday week.
5. **(45s) Forecast.** AI/ML lands $14.4M vs $12.5M budget next quarter, ~99% likely. "I chose the model by backtest, not by preference."
6. **(45s) Optimization.** $38.7M identified; commitments ranked after cleanup so we don't commit to waste.
7. **(15s) AI brief.** Open `qbr_executive_brief.md`: "Every number in this was checked against the data. If the model invents one, it gets sent back."

---

## Questions you should expect

**Why separate data sources in Tableau instead of one big join?**
The marts have different grains (day × account, month × team, quarter). Joining them duplicates dollars. Each question gets the grain it needs; the shared fiscal calendar keeps them consistent.

**How do you keep the dashboard, the app and the AI brief from disagreeing?**
Definitions live once, in SQL (fiscal quarter, QoQ, coverage, COGS). Tableau formats; Python reads the same marts; the agent can only get numbers through tools that query them.

**Why a robust z-score instead of a plain one?**
Cloud costs have spikes; a standard deviation computed over spiky data inflates and hides the next spike. Median and MAD barely move when outliers appear. Same-weekday baselines handle the weekly cycle; the holiday factor handles year-end.

**Why add Isolation Forest?**
It scores combinations: a moderate z-score plus a jump in on-demand share plus a sharp day-over-day change. Alone, none would cross the threshold. I require both "statistically odd" and "financially material" so analysts aren't paged for $300.

**How did you measure the anomaly model?**
I injected six incidents with known dates and multipliers, then measured recall, precision and detection lag. Four early alerts were a real storage migration; I added a known-events calendar to suppress planned changes, which is what a team would do in practice.

**Why did log-linear beat Holt-Winters?**
Over 4 quarterly backtest folds, log-linear had 1.2% mean quarterly error vs 2.0%. Spend here grows at a steady compound rate with a weekly pattern, which log-linear captures directly; Holt-Winters' damped trend under-forecasts steady growth. On a different business I'd expect a different winner, which is why the choice is automated.

**How are the forecast intervals built?**
From the production model's own errors at 12 monthly origins. Errors compound across months like a random walk, so the band widens with horizon. Simulated paths are summed to months and quarters, which gives correct quarterly bands and a probability of overrun, unlike adding daily bands.

**Why not count the Storage Layer incident as savings?**
It had stopped. Annualizing a resolved six-day spike would claim $15.9M of "savings" that don't exist. It's reported as a one-time $261K impact plus a guardrail action.

**How do you stop the LLM from hallucinating numbers?**
Three layers: (1) the model can only get data through narrow tools over governed SQL; (2) the prompt forbids mental arithmetic and points to `run_sql` for derived figures; (3) a grounding check parses every $ and % in the draft and matches it to tool results within display rounding. Failures go back once for correction, then get flagged in the brief.

**How is `run_sql` made safe?**
Read-only connection, external file access disabled, single SELECT/WITH statement, keyword blocklist, 200-row cap. Errors go back to the model so it can fix its own SQL.

**How would you allocate shared infrastructure?**
Here by revenue share, which is simple and defensible for unit economics. Alternatives: by usage driver (compute hours, GB stored) when drivers exist, or fixed percentages agreed with Engineering. The right method is the one teams accept and can influence.

**How would you run this at Snowflake scale?**
Snowpipe for billing exports, Tasks for the SQL DAG, Snowpark for the Python models, Streamlit in Snowflake for the app, Tableau on a scheduled extract after the DAG completes, Slack alerts for Critical anomalies using the owner notice text.

**What's a weakness in your anomaly model?**
The baseline is the median of the same weekday over the previous 4 weeks, so for a few weeks after a long incident the "expected" cost is inflated by the spike itself (visible in the INC-001 drill-down). That makes a repeat incident right afterwards harder to catch. The fix is to drop already-flagged days from the baseline window before taking the median.

**What would you build next?**
Driver-based forecasting (cost per credit × consumption forecast) so Finance can run scenarios; commitment purchase optimization as a proper optimization problem; and a feedback loop where owners label alerts, so the model learns which ones matter.

---

## Your STAR story

- **Situation:** Quarterly cloud cost reporting was a manual pull, with overruns found after the quarter closed.
- **Task:** Build reporting that explains spend, catches waste early, and forecasts landing vs budget.
- **Action:** SQL data model with tests → Tableau QBR dashboards → anomaly detection, forecasting and optimization in Python → an agent that drafts the brief with verified numbers.
- **Result:** All injected incidents caught on day one; forecast error 1.2% vs 5.9% baseline; $38.7M of savings surfaced; QBR brief produced in seconds with every figure verified.

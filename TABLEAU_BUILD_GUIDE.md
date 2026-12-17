# Tableau Build Guide — Cloud Spend Intelligence

Build five dashboards and a QBR story on top of the extracts in `data/marts/`. Everything below works in **Tableau Public** (free) and **Tableau Desktop**. Budget 6–10 hours for the full build; the Executive Overview alone takes about 2.

> **Run the pipeline first.** `fct_daily_spend.csv` (53 MB) is too large for GitHub, so it isn't in the repo. `python src/run_pipeline.py` creates it in about 15 seconds, along with every other extract.

> **Field names.** Tableau tidies CSV headers when it connects: `net_cost_usd` appears as **Net Cost Usd**, `fiscal_quarter_label` as **Fiscal Quarter Label**. The formulas below use those display names. If your version keeps the raw names, swap them in.

---

## 0. Connect the data

1. Run `python src/run_pipeline.py` so `data/marts/` is fresh.
2. Tableau → **Connect → To a File → Text file** → open `fct_daily_spend.csv`. Rename the data source **Spend (daily)**.
3. Repeat for each file below, **one data source per file**. The marts are built at different grains on purpose; joining them would duplicate dollars.

| Data source name | File | Grain | Used on |
|---|---|---|---|
| Spend (daily) | `fct_daily_spend.csv` | day × account × service × pricing model | Drivers, heatmap, mix |
| QBR KPIs | `agg_quarterly_kpis.csv` | fiscal quarter | KPI tiles |
| Budget vs Actual | `agg_monthly_budget_vs_actual.csv` | month × team | Budget bars |
| QoQ Bridge | `agg_qoq_bridge.csv` | quarter × dimension × step | Waterfall |
| Forecast (monthly) | `ml_forecast_monthly.csv` | month × product area | Trend + forecast band |
| Forecast (quarterly) | `ml_forecast_quarterly.csv` | quarter × product area | Landing table |
| Forecast backtest | `ml_forecast_backtest.csv` | origin × model × area | Model accuracy |
| Anomaly incidents | `ml_anomaly_incidents.csv` | incident | Incident table |
| Anomaly timeline | `ml_anomaly_incident_timeline.csv` | incident × day | Drill-down chart |
| Recommendations | `ml_optimization_recommendations.csv` | recommendation | Optimization |
| Lever summary | `ml_optimization_lever_summary.csv` | lever | Optimization |
| Commitment coverage | `agg_commitment_coverage_monthly.csv` | month × provider × category | Coverage trend |
| Unit economics | `agg_unit_economics_monthly.csv` | month × product area | Unit cost |
| AI insights | `ai_insights.csv` | insight | Insights panel |
| AI actions | `ai_actions.csv` | action | Actions panel |

4. **Data types to check** (Data Source tab, click the type icon):
   - Date columns (`Usage Date`, `Month Start`, `Start Date`, `End Date`) → **Date**.
   - `Is Anomaly`, `In Incident`, `Is Weekend`, `Is Complete Quarter` → **Boolean**. If one arrives as text, change it, or compare to `"True"` in formulas.
   - `Fiscal Quarter Seq` → keep as a **Number (whole)**, set to **Dimension** (it's a sort key).
5. **Fiscal calendar.** For every data source with a date: right-click the date field → **Default Properties → Fiscal Year Start → February**. Tableau then labels Feb 2026–Jan 2027 as FY 2027, matching `Fiscal Quarter Label`. Use `Fiscal Quarter Label` for filters and titles (it's governed in SQL); use the date only for time axes.
6. Tableau Public saves extracts automatically. In Desktop, right-click each source → **Extract Data**. For Spend (daily), hide unused fields first (`Usage Quantity`, `Usage Unit`, `Region`, `Cost Center`) and tick **Aggregate data for visible dimensions** if you don't need line-item detail.

**Snowflake option (Desktop):** connect to `CLOUD_SPEND_BI.MARTS` / `ML` instead of CSVs, publish with a scheduled extract refresh after the pipeline runs. Same field names, same formulas.

---

## 1. Parameters (create once, reuse everywhere)

| Parameter | Type | Values | Default |
|---|---|---|---|
| **p_Quarter** | String | List → *Add values from* QBR KPIs › Fiscal Quarter Label | `FY2027-Q3` |
| **p_Bridge Dimension** | String | List: `Service Category`, `Team`, `Cloud Provider` | `Service Category` |
| **p_Product Area** | String | List: `All Product Areas` + values from Forecast (monthly) › Product Area | `All Product Areas` |
| **p_Top N** | Integer | Range 5–50, step 5 | 15 |

In Tableau 2020.1+ set p_Quarter's list to **When workbook opens → Fiscal Quarter Label** so new quarters appear without editing. Right-click each parameter → **Show Parameter** on the dashboards that use it.

---

## 2. Calculated fields

### QBR KPIs
```
// Is Selected Quarter
[Fiscal Quarter Label] = [p_Quarter]

// KPI | Spend $M            (format: Custom  $#,##0.0"M")
SUM([Net Cost Usd]) / 1e6

// KPI | QoQ Label
IF SUM([Qoq Growth Pct]) >= 0 THEN "▲ " ELSE "▼ " END
+ STR(ROUND(ABS(SUM([Qoq Growth Pct])) * 100, 1)) + "% QoQ"

// KPI | YoY Label
IF SUM([Yoy Growth Pct]) >= 0 THEN "▲ " ELSE "▼ " END
+ STR(ROUND(ABS(SUM([Yoy Growth Pct])) * 100, 1)) + "% YoY"

// KPI | Budget Status          (drives tile colour)
IF SUM([Budget Variance Pct]) > 0.02 THEN "Over plan"
ELSEIF SUM([Budget Variance Pct]) < -0.02 THEN "Under plan"
ELSE "On plan" END
```

### Spend (daily)
```
// Selected Qtr Seq   — the sort key of the chosen quarter, available on every row (LOD)
{ FIXED : MAX(IF [Fiscal Quarter Label] = [p_Quarter] THEN [Fiscal Quarter Seq] END) }

// Cur Qtr Net
SUM(IF [Fiscal Quarter Seq] = [Selected Qtr Seq] THEN [Net Cost Usd] END)

// Prior Qtr Net
SUM(IF [Fiscal Quarter Seq] = [Selected Qtr Seq] - 1 THEN [Net Cost Usd] END)

// QoQ Change $
[Cur Qtr Net] - [Prior Qtr Net]

// QoQ Change %          (format: Percentage, 1 decimal)
[Cur Qtr Net] / [Prior Qtr Net] - 1

// Share of Quarter      — share of the selected quarter (LOD, ignores the view's dimensions)
[Cur Qtr Net] / MAX({ FIXED : SUM(IF [Fiscal Quarter Seq] = [Selected Qtr Seq] THEN [Net Cost Usd] END) })

// On-Demand Share
SUM(IF [Pricing Model] = "On-Demand" THEN [Net Cost Usd] END) / SUM([Net Cost Usd])

// Last 30 Days          — for run-rate views
[Usage Date] > DATEADD('day', -30, { FIXED : MAX([Usage Date]) })

// Annualized Run-Rate $M
SUM(IF [Last 30 Days] THEN [Net Cost Usd] END) / 30 * 365 / 1e6
```

### Budget vs Actual
```
// Variance Colour
IF SUM([Variance Usd]) > 0 THEN "Over budget" ELSE "Under budget" END

// Actual (selected qtr)
SUM(IF [Fiscal Quarter Label] = [p_Quarter] THEN [Actual Net Cost Usd] END)

// Budget (selected qtr)
SUM(IF [Fiscal Quarter Label] = [p_Quarter] THEN [Budget Usd] END)

// Variance % (selected qtr)
[Actual (selected qtr)] / [Budget (selected qtr)] - 1
```

### QoQ Bridge (waterfall)
```
// Bar Size     — negative length so the Gantt bar hangs down from Bar End to Bar Start
[Bar Start] - [Bar End]

// Bridge Filter   — put on Filters, keep True
[Fiscal Quarter Label] = [p_Quarter] AND [Bridge Dimension] = [p_Bridge Dimension]
```

### Forecast (monthly)
```
// Band Size    — height of the P10–P90 band
[P90 Cost Usd] - [P10 Cost Usd]

// Area Filter  — put on Filters, keep True
[Product Area] = [p_Product Area]
```

### Anomaly timeline
```
// Anomaly Point   — only plots on flagged days
IF [Is Anomaly] THEN [Net Cost Usd] END

// Band Height
[Upper Band Usd] - [Expected Cost Usd]
```

### Recommendations
```
// Rank by Priority      (table calc, Compute Using: Table (down))
RANK(SUM([Priority Score]), 'desc')

// Top N Filter          (table calc on Filters, keep True)
[Rank by Priority] <= [p_Top N]

// Annual Savings $K
SUM([Est Annual Savings Usd]) / 1000
```

---

## 3. Worksheets

Colour rule used everywhere: **cost going up = orange (#E8590C), cost going down = blue (#1C7ED6), totals = grey (#868E96)**. Orange/blue is colour-blind safe, unlike red/green.

| # | Sheet | Data source | How to build |
|---|---|---|---|
| 1 | **KPI – Spend** | QBR KPIs | Filters: Is Selected Quarter = True. Text: KPI \| Spend $M (large, 28pt) + KPI \| QoQ Label + KPI \| YoY Label (11pt). Repeat as tiles for **Budget Variance Pct**, **Cloud Cogs Pct Revenue**, **Net Cost Per 1K Credits**, **Commitment Coverage Pct**, **Nonprod Share**. Colour the budget tile by KPI \| Budget Status. |
| 2 | **Spend Trend + Forecast** | Forecast (monthly) | Columns: MONTH(Month Start) continuous. Rows: **Measure Values** (keep only Cost Usd and Budget Usd) and **P10 Cost Usd**. Dual axis, Synchronize. Axis 1 mark = Line, Colour = Measure Names (Cost Usd dark grey, Budget Usd light grey), Path → Line Pattern = Measure Names so budget is dotted (Tableau 2023.2+; otherwise use a thinner line). `Cost Usd` already joins actuals and forecast into one unbroken line. Axis 2 mark = Gantt Bar, Size = Band Size, colour orange at 25% opacity: the P10–P90 band only exists for forecast months, so it marks where the forecast starts. Add a constant reference line on the date axis at 2026-11-01 labelled *Forecast →*. Filter: Area Filter = True. Title: `Monthly spend, forecast and budget — <p_Product Area>`. |
| 3 | **Budget Variance by Team** | Budget vs Actual | Rows: Team (sort by Variance % descending). Columns: Variance % (selected qtr). Mark = Bar, Colour = Variance Colour. Add a reference line at 0. Label = Variance % + `Actual (selected qtr)`. This is a diverging bar: overruns jump out on the right. |
| 4 | **QoQ Waterfall** | QoQ Bridge | Columns: Step Label (sort by Step Order ascending). Rows: **SUM(Bar End)**. Mark = Gantt Bar, Size = SUM(Bar Size), Colour = Step Type (Increase orange, Decrease blue, Total grey). Filters: Bridge Filter = True. Label = SUM(Amount) formatted `$#,##0.0,,"M"`. |
| 5 | **Mover Heatmap** | Spend (daily) | Rows: Team. Columns: Service Category. Colour: QoQ Change % (diverging orange–blue, centre 0). Label: QoQ Change $. Tooltip: Cur Qtr Net, Prior Qtr Net. Shows *where* in the team × service grid the change came from. |
| 6 | **Provider & Environment Mix** | Spend (daily) | Columns: Cloud Provider. Rows: Cur Qtr Net. Colour: Environment. Stacked bar, label with Share of Quarter. |
| 7 | **Incident Table** | Anomaly incidents | Rows: Incident Id, Severity, Team, Service Category, Start Date, End Date. Text: Excess Cost Usd, Peak Lift Pct, Detected By. Filter: Status = Open. Colour Severity (Critical dark orange → Low grey). Sort by Excess Cost Usd desc. |
| 8 | **Incident Drill-down** | Anomaly timeline | Columns: DAY(Usage Date) continuous. Rows: **Expected Cost Usd** and **Net Cost Usd**. Dual axis, Synchronize. Axis 1 mark = Gantt Bar, Size = Band Height, grey at 20% opacity: the band from expected to the alert threshold is "normal". Axis 2 mark = Line, Colour = In Incident (True orange, False dark grey), Markers = All so each day is a dot. Tooltip: Net Cost Usd, Expected Cost Usd, Is Anomaly. Anything orange above the band is the anomaly. |
| 9 | **Landing vs Budget** | Forecast (quarterly) | Rows: Fiscal Quarter Label, Product Area. Text: Forecast, P10, P90, Budget, Forecast Vs Budget Pct, Prob Over Budget. Colour Prob Over Budget (white → orange). This is the "where will we land" table the CFO reads. |
| 10 | **Model Accuracy** | Forecast backtest | Filter Product Area = TOTAL. Columns: Origin, Model. Rows: AVG(Qtr Ape). Bars, label as %. Shows the chosen model beats a run-rate forecast. |
| 11 | **Savings by Lever** | Lever summary | Rows: Lever (sort desc). Columns: Annual Savings Usd and Risk Adjusted Annual Usd (side-by-side bars via Measure Names). |
| 12 | **Recommendations** | Recommendations | Rows: Rec Id, Lever, Team, Account Id, Effort. Text: Est Annual Savings Usd, Confidence, Rationale. Filter: Top N Filter = True. Quick filters: Team, Lever, Environment. |
| 13 | **Commitment Coverage** | Commitment coverage | Columns: MONTH(Month Start). Rows: Coverage Pct (use SUM(Committed List Usd)/SUM(Eligible List Usd) as a calc so it aggregates correctly). Colour: Service Category. Reference line at the 70% target. |
| 14 | **Unit Cost Trend** | Unit economics | Columns: MONTH(Month Start). Rows: Cost Per 1K Credits (line) dual axis with Cloud Gross Margin Pct. Colour: Product Area. |
| 15 | **AI Insights** | AI insights | Rows: Rank, Title, Detail (Text table, hide headers, wrap Detail). Caption: Generated By + Grounding Score. |
| 16 | **AI Actions** | AI actions | Rows: Action, Owner, Due. Text: Est Annual Savings Usd. |

Ratios such as coverage and margin must be rebuilt as `SUM(numerator) / SUM(denominator)` whenever you aggregate above the mart's grain; averaging pre-computed percentages gives the wrong answer.

---

## 4. Dashboards

Use a **fixed size of 1366 × 900** (fits Tableau Public's viewer and a laptop screen). Put parameters in a slim top bar, title on the left, "Data through 2026-10-31 · synthetic data" caption on the right.

### D1 · Executive QBR Overview — *the one-page answer*
```
┌───────────────────────────────────────────────────────────────────────────────┐
│ Cloud Spend QBR · <p_Quarter>                              [p_Quarter ▼]     │
├────────┬────────┬────────┬────────┬────────┬────────┐                        │
│ Spend  │ vs Bud │ COGS % │ $/1K cr│ Commit │ NonProd│   ← sheet 1 tiles      │
├────────┴────────┴────────┴────────┴────────┴────────┴───────────────────────┤
│ Spend Trend + Forecast (sheet 2)                  │ AI Insights (sheet 15)   │
│                                                   │                          │
├───────────────────────────────────────────────────┤                          │
│ Budget Variance by Team (sheet 3)                 │                          │
└───────────────────────────────────────────────────┴──────────────────────────┘
```
Dynamic title on sheet 3: `Budget variance by team — <p_Quarter>`. Add a **Go to Sheet** button on each KPI tile to jump to the detail dashboard.

### D2 · Cost Drivers
QoQ Waterfall (4) on top with **p_Bridge Dimension**; Mover Heatmap (5) bottom-left; Provider & Environment Mix (6) bottom-right.
**Action:** Dashboard → Actions → *Highlight* from the heatmap on Team so the mix chart lights up the same team.

### D3 · Anomaly Monitor
Incident Table (7) on the left, Incident Drill-down (8) on the right, KPI strip on top: open incidents, total excess $, detection lag ("same day"), precision/recall from `outputs/model_metrics/anomaly_detection_eval.json` (type them as text, they're model metadata).
**Action:** Dashboard → Actions → **Filter**, source = Incident Table, target = Incident Drill-down, *Selected fields*: Incident Id → Incident Id. Set *Clearing the selection* → **Exclude all values** so the chart waits for a click. Add a text box: "Select an incident to see actual vs expected."

### D4 · Forecast & Budget
p_Product Area selector; Spend Trend + Forecast (2) large; Landing vs Budget (9) below; Model Accuracy (10) on the right with the caption *"Production model chosen by backtest: lowest mean quarterly error over 4 folds."*

### D5 · Optimization
KPI strip: total annual savings, risk-adjusted savings, % of run-rate, untagged $/month. Savings by Lever (11) left, Commitment Coverage (13) right, Recommendations (12) full width below with p_Top N and quick filters.
**Action:** *Filter* from Savings by Lever (Lever) → Recommendations.

### Optional · D6 Unit Economics
Unit Cost Trend (14) + a bar of Fully Loaded COGS by product area. Good closer for a CFO audience: spend is up, but cost per unit of consumption is down.

---

## 5. QBR Story

Story → New Story, size matching the dashboards. One point per decision:

1. **Where we landed** → D1, caption: *"FY2027-Q3 spend $62.1M, on budget overall."*
2. **What drove it** → D2 with Bridge = Team, caption: *"GPU growth in the AI/ML teams and storage drove most of the increase."*
3. **What went wrong** → D3 with INC-001 selected, caption: *"An orphaned GPU cluster cost $437K over 9 days."*
4. **Where we're heading** → D4 with AI/ML selected, caption: *"AI/ML will overrun FY2027-Q4 with ~99% probability."*
5. **What we'll do** → D5, caption: *"$38.7M of savings identified; commitments come after cleanup."*

Update the numbers in captions from `outputs/qbr_executive_brief.md` each quarter; they're the same figures the agent checked.

---

## 6. Polish checklist

- [ ] Every title states the takeaway, not just the metric ("AI/ML is 15% over Q4 budget", not "Budget by area").
- [ ] Number formats: `$#,##0.0,,"M"` for millions, `0.0%` for rates, `$#,##0` for unit costs.
- [ ] Tooltips rewritten in plain sentences: *"<Team> spent <Cur Qtr Net> in <p_Quarter>, <QoQ Change %> vs last quarter."*
- [ ] No more than ~6 colours per view; grey for context, colour for the point you're making.
- [ ] Each dashboard loads in under 3 seconds (Help → Settings and Performance → Start Performance Recording if not).
- [ ] Caption: "Synthetic data generated for a portfolio project; no real company data."
- [ ] Published to Tableau Public with **Allow workbook download** on, so reviewers can open it.

---

## 7. Talking points while you demo

- **Governed numbers.** Fiscal quarters, QoQ, YoY and budget variance are computed once in SQL; Tableau only formats them, so the dashboard, the Streamlit app and the AI brief can never disagree.
- **Right grain per question.** Separate data sources at their natural grain instead of one giant join that duplicates dollars.
- **LOD expressions** (`Selected Qtr Seq`, `Share of Quarter`) let one parameter drive every comparison without table-calc fragility.
- **ML in the BI layer.** Anomaly bands, forecast intervals and savings estimates are just columns in extracts; refreshing the pipeline refreshes the dashboards.
- **Pre-computed waterfall** (`bar_start` / `bar_end` in SQL) avoids a brittle running-total table calc and makes the bridge reconcile to the penny (it's a data-quality test).

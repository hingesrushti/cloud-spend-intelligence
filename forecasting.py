"""
forecasting.py
--------------
Forecasts daily cloud spend by product area for the next two fiscal quarters and
rolls it up to month / quarter "landing estimates" vs budget.

Pipeline
  1. Anomaly-adjusted history: flagged anomaly days are replaced with the anomaly
     model's expected cost, so one-off incidents don't get extrapolated.
  2. Holiday adjustment: the year-end holiday dip is learned from last year, removed
     before fitting, and put back on the forecast.
  3. Three candidate models, compared on a rolling-origin backtest (4 quarterly folds):
       - run_rate     : trailing-28-day average held flat (the "spreadsheet" baseline)
       - log_linear   : OLS on log(cost) ~ trend + day-of-week, last 365 days
       - holt_winters : damped additive trend + weekly seasonality on log(cost)
     The model with the lowest mean quarterly APE becomes the production model.
  4. Uncertainty: the production model is re-run from 12 monthly origins; its monthly
     log errors give a volatility that grows with horizon (random walk). 1,000 simulated
     paths turn that into P10 / P90 bands that aggregate correctly to month and quarter,
     plus the probability of landing over budget.
"""
from __future__ import annotations

import json
import warnings

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from common import MARTS, OUTPUTS, connect, df

warnings.filterwarnings("ignore")
RNG = np.random.default_rng(11)
FORECAST_START = pd.Timestamp("2026-11-01")
FORECAST_END = pd.Timestamp("2027-04-30")     # end of fiscal Q1 FY2028
BACKTEST_ORIGINS = ["2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31"]
N_PATHS = 1000


def fiscal_quarter_label(d: pd.Series) -> pd.Series:
    fy = d.dt.year + (d.dt.month >= 2).astype(int)
    fq = ((d.dt.month + 10) % 12) // 3 + 1
    return "FY" + fy.astype(str) + "-Q" + fq.astype(str)


def holiday_mask(idx: pd.DatetimeIndex) -> np.ndarray:
    md = idx.month * 100 + idx.day
    return np.asarray((md >= 1224) | (md <= 101))


def holiday_factor(y: pd.Series) -> float:
    """Ratio of holiday-period cost to the surrounding weeks, from the most recent year-end."""
    hol = y[holiday_mask(y.index)]
    if hol.empty:
        return 1.0
    last_end = hol.index.max()
    season = hol[hol.index > last_end - pd.Timedelta(days=15)]
    around = y[((y.index >= season.index.min() - pd.Timedelta(days=14)) & (y.index < season.index.min())) |
               ((y.index > season.index.max()) & (y.index <= season.index.max() + pd.Timedelta(days=14)))]
    if len(season) < 5 or len(around) < 10:
        return 1.0
    return float(season.mean() / around.mean())


# ---------------------------------------------------------------- models
def m_run_rate(y: pd.Series, horizon: pd.DatetimeIndex) -> np.ndarray:
    return np.full(len(horizon), y.iloc[-28:].mean())


def m_log_linear(y: pd.Series, horizon: pd.DatetimeIndex) -> np.ndarray:
    y = y.iloc[-365:]
    def X(idx, t0):
        t = (idx - t0).days.values.astype(float)
        dow = np.eye(7)[idx.dayofweek][:, 1:]
        return np.column_stack([np.ones(len(idx)), t, dow])
    t0 = y.index[0]
    beta, *_ = np.linalg.lstsq(X(y.index, t0), np.log(y.values), rcond=None)
    return np.exp(X(horizon, t0) @ beta)


def fit_hw(y: pd.Series):
    model = ExponentialSmoothing(np.log(y.values), trend="add", damped_trend=True,
                                 seasonal="add", seasonal_periods=7, initialization_method="estimated")
    return model.fit(optimized=True)


def m_holt_winters(y: pd.Series, horizon: pd.DatetimeIndex) -> np.ndarray:
    return np.exp(fit_hw(y).forecast(len(horizon)))


MODELS = {"run_rate": m_run_rate, "log_linear": m_log_linear, "holt_winters": m_holt_winters}


def forecast_series(y: pd.Series, horizon: pd.DatetimeIndex, model: str) -> np.ndarray:
    """Holiday-adjust, forecast, re-apply holiday effect."""
    hf = holiday_factor(y)
    y_adj = y.copy()
    y_adj[holiday_mask(y.index)] = y_adj[holiday_mask(y.index)] / hf
    fc = MODELS[model](y_adj, horizon)
    return np.where(holiday_mask(horizon), fc * hf, fc)


# ---------------------------------------------------------------- data
def load_history(con) -> pd.DataFrame:
    actual = df(con, """
        SELECT usage_date, product_area, SUM(net_cost_usd) AS net_cost_usd
        FROM marts.fct_daily_spend GROUP BY 1, 2""")
    excess = df(con, """
        SELECT usage_date, product_area, SUM(excess_cost_usd) AS anomaly_excess_usd
        FROM ml.anomaly_scores WHERE is_anomaly GROUP BY 1, 2""")
    h = actual.merge(excess, on=["usage_date", "product_area"], how="left").fillna({"anomaly_excess_usd": 0})
    h["adjusted_cost_usd"] = h["net_cost_usd"] - h["anomaly_excess_usd"].clip(lower=0)
    h["usage_date"] = pd.to_datetime(h["usage_date"])
    return h


def backtest(series: dict[str, pd.Series], raw: dict[str, pd.Series]) -> pd.DataFrame:
    rows = []
    for origin in map(pd.Timestamp, BACKTEST_ORIGINS):
        horizon = pd.date_range(origin + pd.Timedelta(days=1), periods=92, freq="D")
        for name in MODELS:
            tot_fc, tot_act = 0.0, 0.0
            for area, y in series.items():
                train = y[y.index <= origin]
                actual = raw[area].reindex(horizon)
                fc = forecast_series(train, horizon, name)
                tot_fc += fc.sum(); tot_act += actual.sum()
                rows.append(dict(origin=origin.date(), model=name, product_area=area,
                                 forecast_qtr=fc.sum(), actual_qtr=actual.sum(),
                                 qtr_ape=abs(fc.sum() / actual.sum() - 1),
                                 daily_mape=float(np.mean(np.abs(fc / actual.values - 1)))))
            rows.append(dict(origin=origin.date(), model=name, product_area="TOTAL",
                             forecast_qtr=tot_fc, actual_qtr=tot_act, qtr_ape=abs(tot_fc / tot_act - 1),
                             daily_mape=np.nan))
    return pd.DataFrame(rows)


def empirical_sigma(y: pd.Series, raw_y: pd.Series, model: str) -> float:
    """Monthly log-error volatility of the production model, from many rolling origins.

    Errors are treated as a random walk across forecast months (variance grows with
    horizon k), so sigma_1 = sqrt(mean(e_k^2 / k)).  Actuals include anomalies, so the
    band reflects real-world surprise, not just model noise.
    """
    sq = []
    for origin in pd.date_range("2025-10-31", "2026-09-30", freq="ME"):
        horizon = pd.date_range(origin + pd.Timedelta(days=1), min(origin + pd.Timedelta(days=181), raw_y.index.max()))
        fc = pd.Series(forecast_series(y[y.index <= origin], horizon, model), index=horizon)
        act = raw_y.reindex(horizon)
        fm, am = fc.resample("MS").sum(), act.resample("MS").sum()
        full = [m for m in fm.index if (m + pd.offsets.MonthEnd(0)) <= raw_y.index.max()]
        for k, m in enumerate(full, start=1):
            sq.append(np.log(am[m] / fm[m]) ** 2 / k)
    return max(float(np.sqrt(np.mean(sq))), 0.01)


def main() -> dict:
    con = connect()
    hist = load_history(con)
    areas = sorted(hist["product_area"].unique())
    series = {a: hist[hist.product_area == a].set_index("usage_date")["adjusted_cost_usd"].asfreq("D") for a in areas}
    raw = {a: hist[hist.product_area == a].set_index("usage_date")["net_cost_usd"].asfreq("D") for a in areas}
    TOTAL = "All Product Areas"

    bt = backtest(series, raw)
    summary = (bt[bt.product_area == "TOTAL"].groupby("model")["qtr_ape"].mean().sort_values())
    area_summary = bt[bt.product_area != "TOTAL"].groupby("model")[["qtr_ape", "daily_mape"]].mean()
    best = summary.index[0]
    print("  backtest mean quarterly APE (total):", {k: f"{v:.2%}" for k, v in summary.items()})
    print(f"  production model: {best}")

    # ---- production point forecast ----
    horizon = pd.date_range(FORECAST_START, FORECAST_END, freq="D")
    month_idx = horizon.to_period("M").to_timestamp()
    months = pd.unique(month_idx)
    point = {a: forecast_series(y, horizon, best) for a, y in series.items()}
    point[TOTAL] = sum(point[a] for a in areas)

    # ---- uncertainty: random-walk monthly multipliers with empirically estimated sigma ----
    total_y = sum(series[a] for a in areas)
    total_raw = sum(raw[a] for a in areas)
    sigmas = {a: empirical_sigma(series[a], raw[a], best) for a in areas}
    sigmas[TOTAL] = empirical_sigma(total_y, total_raw, best)
    steps = {a: RNG.normal(0, s, size=(N_PATHS, len(months))).cumsum(axis=1) for a, s in sigmas.items()}

    daily_rows, monthly_rows, quarterly_rows = [], [], []
    m_pos = {m: i for i, m in enumerate(months)}
    k_of_day = np.array([m_pos[m] for m in month_idx])
    q_of_month = fiscal_quarter_label(pd.Series(months)).values
    for a in [*areas, TOTAL]:
        mult = np.exp(steps[a])                                         # paths x months
        lo, hi = np.percentile(mult, 10, axis=0), np.percentile(mult, 90, axis=0)
        if a != TOTAL:
            daily_rows.append(pd.DataFrame({
                "forecast_date": horizon.date, "product_area": a, "forecast_cost_usd": point[a].round(2),
                "p10_cost_usd": (point[a] * lo[k_of_day]).round(2),
                "p90_cost_usd": (point[a] * hi[k_of_day]).round(2), "model": best}))
        pm = pd.Series(point[a], index=horizon).resample("MS").sum().reindex(months).values
        paths_m = pm[None, :] * mult                                     # paths x months, $
        for i, m in enumerate(months):
            monthly_rows.append(dict(month_start=m, product_area=a, forecast_cost_usd=round(pm[i], 0),
                                     p10_cost_usd=round(np.percentile(paths_m[:, i], 10), 0),
                                     p90_cost_usd=round(np.percentile(paths_m[:, i], 90), 0)))
        for q in pd.unique(q_of_month):
            sel = q_of_month == q
            qp = paths_m[:, sel].sum(axis=1)
            quarterly_rows.append(dict(fiscal_quarter_label=q, product_area=a,
                                       forecast_cost_usd=round(pm[sel].sum(), 0),
                                       p10_cost_usd=round(np.percentile(qp, 10), 0),
                                       p90_cost_usd=round(np.percentile(qp, 90), 0),
                                       sim_paths=qp))
    daily = pd.concat(daily_rows, ignore_index=True)
    monthly_fc = pd.DataFrame(monthly_rows)
    quarterly = pd.DataFrame(quarterly_rows)

    # ---- attach budgets + history for one continuous Tableau series ----
    bud = df(con, """SELECT month_start, product_area, SUM(budget_usd) AS budget_usd
                     FROM marts.agg_monthly_budget_vs_actual GROUP BY 1, 2""")
    bud["month_start"] = pd.to_datetime(bud["month_start"])
    bud = pd.concat([bud, bud.groupby("month_start", as_index=False)["budget_usd"].sum().assign(product_area=TOTAL)])

    act_m = hist.assign(month_start=hist.usage_date.dt.to_period("M").dt.to_timestamp()) \
        .groupby(["month_start", "product_area"], as_index=False)["net_cost_usd"].sum()
    act_m = pd.concat([act_m, act_m.groupby("month_start", as_index=False)["net_cost_usd"].sum().assign(product_area=TOTAL)])
    act_m = act_m.rename(columns={"net_cost_usd": "actual_cost_usd"}).assign(record_type="Actual")
    monthly_fc["record_type"] = "Forecast"
    monthly = pd.concat([act_m, monthly_fc], ignore_index=True).merge(bud, on=["month_start", "product_area"], how="left")
    monthly["fiscal_quarter_label"] = fiscal_quarter_label(monthly["month_start"])
    # "Actual + Forecast" column so Tableau can draw one continuous line
    monthly["cost_usd"] = monthly["actual_cost_usd"].fillna(monthly["forecast_cost_usd"])
    monthly["month_start"] = monthly["month_start"].dt.date

    bud_q = bud.assign(fiscal_quarter_label=fiscal_quarter_label(bud.month_start)) \
        .groupby(["fiscal_quarter_label", "product_area"], as_index=False)["budget_usd"].sum()
    quarterly = quarterly.merge(bud_q, on=["fiscal_quarter_label", "product_area"], how="left")
    quarterly["forecast_vs_budget_usd"] = quarterly["forecast_cost_usd"] - quarterly["budget_usd"]
    quarterly["forecast_vs_budget_pct"] = quarterly["forecast_cost_usd"] / quarterly["budget_usd"] - 1
    quarterly["prob_over_budget"] = [round(float((r.sim_paths > r.budget_usd).mean()), 3) if pd.notna(r.budget_usd) else None
                                     for r in quarterly.itertuples()]
    quarterly = quarterly.drop(columns="sim_paths")

    # ---- persist ----
    for name, frame in (("ml_forecast_daily", daily), ("ml_forecast_monthly", monthly),
                        ("ml_forecast_quarterly", quarterly), ("ml_forecast_backtest", bt)):
        frame.to_csv(MARTS / f"{name}.csv", index=False)
        con.register("tmp_df", frame)
        con.execute(f"CREATE OR REPLACE TABLE ml.{name.replace('ml_', '')} AS SELECT * FROM tmp_df")
        con.unregister("tmp_df")
    con.close()

    metrics = {
        "production_model": best,
        "backtest_folds": BACKTEST_ORIGINS,
        "mean_quarterly_ape_total": {k: round(v, 4) for k, v in summary.items()},
        "mean_by_area": area_summary.round(4).to_dict(),
        "improvement_vs_run_rate_pct_points": round((summary["run_rate"] - summary[best]) * 100, 2),
        "monthly_log_error_sigma": {k: round(v, 4) for k, v in sigmas.items()},
    }
    (OUTPUTS / "model_metrics").mkdir(parents=True, exist_ok=True)
    (OUTPUTS / "model_metrics" / "forecast_backtest.json").write_text(json.dumps(metrics, indent=2, default=str))
    for r in quarterly[quarterly.product_area == TOTAL].itertuples():
        bud_txt = f"budget ${r.budget_usd/1e6:,.1f}M, P(over) {r.prob_over_budget:.0%}" if pd.notna(r.budget_usd) else "no budget set yet"
        print(f"  {r.fiscal_quarter_label}: ${r.forecast_cost_usd/1e6:,.1f}M "
              f"(P10 ${r.p10_cost_usd/1e6:,.1f}M - P90 ${r.p90_cost_usd/1e6:,.1f}M) | {bud_txt}")
    return metrics


if __name__ == "__main__":
    main()

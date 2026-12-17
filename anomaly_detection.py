"""
anomaly_detection.py
--------------------
Daily cost-anomaly detection at account x service-category grain, scored the way it
would run in production: every day is judged only against data that came before it.

Two detectors, combined:
  1. Seasonal robust baseline (statistical)
     expected = median of the same weekday over the prior 4 weeks (holidays excluded),
     times a holiday factor learned from the same series last year.
     score    = robust z of the log residual, scaled by the trailing-90-day MAD.
  2. Isolation Forest (ML) over a feature vector per series-day:
     robust z, log residual, day-over-day change, on-demand-share shift vs trailing
     median ("commitment spillover"), log level.  Catches unusual combinations the
     z-score alone misses.

A day is flagged when the evidence and the dollars are both material. Consecutive
flagged days roll up into incidents with severity, excess $ and root-cause hints.
Incidents that overlap a known planned change (data/raw/known_events.csv) are
suppressed. If ground truth exists (synthetic data), precision / recall / detection
lag are reported.

Outputs (warehouse ml.* and data/marts/*.csv):
  ml_anomaly_scores             series-day scores with expected cost + upper band
  ml_anomaly_incidents          one row per incident (Tableau anomaly table, agent input)
  ml_anomaly_incident_timeline  each incident's series, for the Tableau drill-down
"""
from __future__ import annotations

import json
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from common import MARTS, OUTPUTS, RAW, connect, df

warnings.filterwarnings("ignore", category=RuntimeWarning)   # all-NaN medians at series start

Z_THRESHOLD = 4.0          # robust z needed on its own
Z_THRESHOLD_WITH_IF = 3.0  # lower bar when Isolation Forest agrees
MIN_EXCESS_USD = 1_500     # ignore statistically odd but immaterial days
MIN_LIFT = 0.25            # actual must be >= 25% above expected
IF_CONTAMINATION = 0.004
SEVERITY_TIERS = [(250_000, "Critical"), (50_000, "High"), (10_000, "Medium"), (0, "Low")]


def is_holiday(dates: pd.Series) -> pd.Series:
    md = dates.dt.month * 100 + dates.dt.day
    return (md >= 1224) | (md <= 101)


def score_series(g: pd.DataFrame) -> pd.DataFrame:
    g = g.sort_values("usage_date").copy()
    g = g[g["net_cost_usd"].cumsum() > 0]                 # drop pre-launch zeros
    y = g["net_cost_usd"].to_numpy(float)
    hol = is_holiday(g["usage_date"]).to_numpy()

    # 1) same-weekday median of prior 4 weeks, excluding holiday days
    y_clean = pd.Series(np.where(hol, np.nan, y))
    lags = np.column_stack([y_clean.shift(k).to_numpy() for k in (7, 14, 21, 28)])
    enough = (~np.isnan(lags)).sum(axis=1) >= 3
    base = np.where(enough, np.nanmedian(np.where(np.isnan(lags), np.nan, lags), axis=1), np.nan)

    # 2) holiday factor learned from the same series one year earlier
    ratio = pd.Series(y / base)
    ratio_ly = ratio.shift(364).to_numpy()
    hol_factor = np.ones(len(g))
    if hol.any():
        idx = np.where(hol)[0]
        for i in idx:
            window = ratio_ly[max(0, i - 4): i + 5]
            window = window[~np.isnan(window)]
            if len(window) >= 3:
                hol_factor[i] = np.median(window)
    expected = base * hol_factor

    resid = np.log1p(y) - np.log1p(expected)
    r = pd.Series(np.where(hol, np.nan, resid))
    mad = (r - r.rolling(90, min_periods=30).median()).abs().rolling(90, min_periods=30).median().shift(1)
    sigma = np.maximum(1.4826 * mad.to_numpy(), 0.02)
    z = resid / sigma

    od_share = pd.Series(np.where(y > 0, g["ondemand_net_cost_usd"].to_numpy() / np.maximum(y, 1e-9), 0))
    od_shift = od_share - od_share.rolling(28, min_periods=7).median().shift(1)

    g["expected_cost_usd"] = expected
    g["upper_band_usd"] = np.expm1(np.log1p(expected) + Z_THRESHOLD * sigma)
    g["excess_cost_usd"] = y - expected
    g["log_residual"] = resid
    g["robust_z"] = z
    g["dod_change"] = pd.Series(y).pct_change().to_numpy()
    g["ondemand_share_shift"] = od_shift.to_numpy()
    g["is_holiday"] = hol
    return g


def tier(excess: float) -> str:
    for floor, name in SEVERITY_TIERS:
        if excess >= floor:
            return name
    return "Low"


def build_incidents(scores: pd.DataFrame) -> pd.DataFrame:
    flagged = scores[scores["is_anomaly"]].sort_values(["account_id", "service_category", "usage_date"])
    rows = []
    for (acct, cat), g in flagged.groupby(["account_id", "service_category"]):
        gap = g["usage_date"].diff().dt.days.fillna(99)
        incident_no = (gap > 2).cumsum()
        for _, inc in g.groupby(incident_no):
            first = inc.iloc[0]
            od = inc["ondemand_share_shift"].mean()
            hints = [f"{first['service_category']} in {first['environment']} on {first['cloud_provider']}"]
            if od > 0.10:
                hints.append("spike landed on on-demand pricing (above committed baseline)")
            if inc["is_holiday"].any():
                hints.append("occurred during holiday low-usage period")
            if first["environment"] != "prod":
                hints.append("non-production environment")
            if len(inc) == 1:
                hints.append("single-day spike")
            excess = inc["excess_cost_usd"].clip(lower=0).sum()
            rows.append(dict(
                account_id=acct, service_category=cat, team=first["team"], product_area=first["product_area"],
                cloud_provider=first["cloud_provider"], environment=first["environment"],
                start_date=inc["usage_date"].min().date(), end_date=inc["usage_date"].max().date(),
                days_flagged=len(inc),
                actual_cost_usd=round(inc["net_cost_usd"].sum(), 2),
                expected_cost_usd=round(inc["expected_cost_usd"].sum(), 2),
                excess_cost_usd=round(excess, 2),
                peak_lift_pct=round((inc["net_cost_usd"] / inc["expected_cost_usd"]).max() - 1, 3),
                peak_robust_z=round(inc["robust_z"].max(), 1),
                detected_by=", ".join(sorted(set(inc["detected_by"]))),
                severity=tier(excess),
                root_cause_hints="; ".join(hints),
            ))
    inc = pd.DataFrame(rows).sort_values("excess_cost_usd", ascending=False).reset_index(drop=True)
    inc.insert(0, "incident_id", [f"INC-{i + 1:03d}" for i in range(len(inc))])

    # Suppress incidents explained by a known planned change (migration, launch, ...)
    inc["status"] = "Open"
    inc["known_event"] = None
    ev_path = RAW / "known_events.csv"
    if ev_path.exists():
        events = pd.read_csv(ev_path, parse_dates=["start", "end"])
        for i, r in inc.iterrows():
            s, e = pd.Timestamp(r["start_date"]), pd.Timestamp(r["end_date"])
            for ev in events.itertuples():
                team_ok = pd.isna(ev.team) or ev.team == r["team"]
                cat_ok = pd.isna(ev.service_category) or ev.service_category == r["service_category"]
                cloud_ok = pd.isna(ev.cloud_provider) or ev.cloud_provider == r["cloud_provider"]
                if team_ok and cat_ok and cloud_ok and s <= ev.end and e >= ev.start:
                    inc.at[i, "status"] = "Suppressed - planned change"
                    inc.at[i, "known_event"] = f"{ev.event_id}: {ev.description}"
    return inc


def evaluate(incidents: pd.DataFrame) -> dict:
    gt_path = RAW / "anomaly_ground_truth.csv"
    if not gt_path.exists():
        return {}
    gt = pd.read_csv(gt_path, parse_dates=["start", "end"])
    matched_inc, results = set(), []
    for a in gt.itertuples():
        hit = incidents[(incidents["account_id"] == a.account_id) &
                        (incidents["service_category"] == a.category) &
                        (pd.to_datetime(incidents["start_date"]) <= a.end) &
                        (pd.to_datetime(incidents["end_date"]) >= a.start)]
        if len(hit):
            matched_inc.update(hit["incident_id"])
            lag = (pd.to_datetime(hit["start_date"]).min() - a.start).days
        else:
            lag = None
        results.append(dict(anomaly_id=a.anomaly_id, detected=bool(len(hit)), detection_lag_days=lag))
    tp = sum(r["detected"] for r in results)
    open_inc = incidents[incidents["status"] == "Open"]
    material = open_inc[open_inc["severity"].isin(["Critical", "High", "Medium"])]
    return dict(
        ground_truth_anomalies=len(gt), detected=tp, recall=round(tp / len(gt), 3),
        incidents_total=len(incidents),
        incidents_suppressed_planned_change=int((incidents["status"] != "Open").sum()),
        open_incidents=len(open_inc),
        precision_open_incidents=round(len(set(open_inc["incident_id"]) & matched_inc) / max(len(open_inc), 1), 3),
        material_open_incidents=len(material),
        precision_material_open_incidents=round(len(set(material["incident_id"]) & matched_inc) / max(len(material), 1), 3),
        median_detection_lag_days=float(np.median([r["detection_lag_days"] for r in results if r["detected"]])),
        per_anomaly=results,
    )


def main() -> dict:
    con = connect()
    data = df(con, "SELECT * FROM marts.ml_daily_account_category")
    data["usage_date"] = pd.to_datetime(data["usage_date"])

    scores = pd.concat([score_series(g) for _, g in data.groupby(["account_id", "service_category"])],
                       ignore_index=True)
    scores = scores[scores["expected_cost_usd"].notna()].copy()

    feats = scores[["robust_z", "log_residual", "dod_change", "ondemand_share_shift"]].copy()
    feats["log_level"] = np.log1p(scores["net_cost_usd"])
    feats = feats.replace([np.inf, -np.inf], np.nan).fillna(0).clip(-50, 50)
    iso = IsolationForest(n_estimators=300, contamination=IF_CONTAMINATION, random_state=7)
    scores["iforest_score"] = -iso.fit(feats).score_samples(feats)     # higher = more anomalous
    scores["iforest_flag"] = iso.predict(feats) == -1

    material = (scores["excess_cost_usd"] >= MIN_EXCESS_USD) & \
               (scores["net_cost_usd"] >= scores["expected_cost_usd"] * (1 + MIN_LIFT))
    stat_flag = material & (scores["robust_z"] >= Z_THRESHOLD)
    ml_flag = material & scores["iforest_flag"] & (scores["robust_z"] >= Z_THRESHOLD_WITH_IF)
    scores["is_anomaly"] = stat_flag | ml_flag
    scores["detected_by"] = np.select([stat_flag & ml_flag, stat_flag, ml_flag],
                                      ["robust-z + isolation-forest", "robust-z", "isolation-forest"], "")

    incidents = build_incidents(scores)
    metrics = evaluate(incidents)

    out_cols = ["usage_date", "account_id", "cloud_provider", "environment", "team", "product_area",
                "service_category", "net_cost_usd", "expected_cost_usd", "upper_band_usd", "excess_cost_usd",
                "robust_z", "iforest_score", "is_anomaly", "detected_by"]
    scores_out = scores[out_cols].copy()
    scores_out["usage_date"] = scores_out["usage_date"].dt.date
    for c in ("expected_cost_usd", "upper_band_usd", "excess_cost_usd"):
        scores_out[c] = scores_out[c].round(2)
    scores_out["robust_z"] = scores_out["robust_z"].round(2)
    scores_out["iforest_score"] = scores_out["iforest_score"].round(4)

    con.register("scores_df", scores_out)
    con.register("incidents_df", incidents)
    con.execute("CREATE OR REPLACE TABLE ml.anomaly_scores AS SELECT * FROM scores_df")
    con.execute("CREATE OR REPLACE TABLE ml.anomaly_incidents AS SELECT * FROM incidents_df")
    con.close()

    MARTS.mkdir(parents=True, exist_ok=True)
    scores_out.to_csv(MARTS / "ml_anomaly_scores.csv", index=False)
    incidents.to_csv(MARTS / "ml_anomaly_incidents.csv", index=False)

    # Tableau-friendly drill-down: each incident's series from 45 days before to 21 days after,
    # keyed by incident_id so a dashboard filter action needs a single field.
    sc = scores_out.assign(usage_date=pd.to_datetime(scores_out["usage_date"]))
    timeline = []
    for r in incidents.itertuples():
        s = sc[(sc.account_id == r.account_id) & (sc.service_category == r.service_category) &
               (sc.usage_date >= pd.Timestamp(r.start_date) - pd.Timedelta(days=45)) &
               (sc.usage_date <= pd.Timestamp(r.end_date) + pd.Timedelta(days=21))]
        s = s[["usage_date", "net_cost_usd", "expected_cost_usd", "upper_band_usd", "is_anomaly"]].copy()
        s.insert(0, "incident_id", r.incident_id)
        s["in_incident"] = (s.usage_date >= pd.Timestamp(r.start_date)) & (s.usage_date <= pd.Timestamp(r.end_date))
        timeline.append(s)
    tl = pd.concat(timeline, ignore_index=True)
    tl["usage_date"] = tl["usage_date"].dt.date
    tl.to_csv(MARTS / "ml_anomaly_incident_timeline.csv", index=False)

    (OUTPUTS / "model_metrics").mkdir(parents=True, exist_ok=True)
    (OUTPUTS / "model_metrics" / "anomaly_detection_eval.json").write_text(json.dumps(metrics, indent=2, default=str))

    print(f"  incidents: {len(incidents)} ({metrics.get('incidents_suppressed_planned_change')} suppressed as planned changes)"
          f"  |  material open: {metrics.get('material_open_incidents')}")
    print(f"  recall {metrics.get('recall')}  |  precision (material, open) {metrics.get('precision_material_open_incidents')}"
          f"  |  precision (all open) {metrics.get('precision_open_incidents')}")
    return metrics


if __name__ == "__main__":
    main()

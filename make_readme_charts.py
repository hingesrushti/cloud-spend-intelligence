"""
make_readme_charts.py — renders the three preview charts shown in the README
(docs/images/*.png) from the Tableau extracts. Run after run_pipeline.py.

    python src/make_readme_charts.py
"""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from common import MARTS, ROOT  # noqa: E402

OUT = ROOT / "docs" / "images"
INK, QUIET, GRID = "#212529", "#6c757d", "#e9ecef"
UP, DOWN, ACCENT = "#E8590C", "#1C7ED6", "#E8590C"

plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": QUIET,
                     "xtick.color": QUIET, "ytick.color": QUIET, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
                     "figure.dpi": 150, "savefig.bbox": "tight"})
millions = FuncFormatter(lambda v, _: f"${v / 1e6:,.0f}M")
thousands = FuncFormatter(lambda v, _: f"${v / 1e3:,.0f}K")


def forecast_chart() -> None:
    m = pd.read_csv(MARTS / "ml_forecast_monthly.csv", parse_dates=["month_start"])
    m = m[m.product_area == "All Product Areas"].sort_values("month_start")
    act, fc = m[m.record_type == "Actual"], m[m.record_type == "Forecast"]
    fig, ax = plt.subplots(figsize=(10, 4.2))
    ax.fill_between(fc.month_start, fc.p10_cost_usd, fc.p90_cost_usd, color=ACCENT, alpha=0.15, lw=0,
                    label="Forecast P10–P90")
    ax.plot(m.month_start, m.budget_usd, color=QUIET, lw=1.2, ls=":", label="Budget")
    ax.plot(act.month_start, act.actual_cost_usd, color=INK, lw=2, label="Actual")
    joined = pd.concat([act.tail(1).assign(forecast_cost_usd=act.tail(1).actual_cost_usd), fc])
    ax.plot(joined.month_start, joined.forecast_cost_usd, color=ACCENT, lw=2, ls="--", label="Forecast")
    ax.yaxis.set_major_formatter(millions)
    ax.set_title("Monthly cloud spend: actuals, forecast and budget", loc="left", color=INK, fontweight="bold")
    ax.legend(frameon=False, ncol=4, loc="upper left")
    fig.savefig(OUT / "forecast.png")
    plt.close(fig)


def anomaly_chart(incident: str = "INC-001") -> None:
    tl = pd.read_csv(MARTS / "ml_anomaly_incident_timeline.csv", parse_dates=["usage_date"])
    inc = pd.read_csv(MARTS / "ml_anomaly_incidents.csv").set_index("incident_id").loc[incident]
    s = tl[tl.incident_id == incident]
    # show 30 days before to 4 days after; later days have a baseline still inflated by the spike
    s = s[(s.usage_date >= pd.Timestamp(inc.start_date) - pd.Timedelta(days=30)) &
          (s.usage_date <= pd.Timestamp(inc.end_date) + pd.Timedelta(days=4))]
    fig, ax = plt.subplots(figsize=(10, 4.2))
    ax.fill_between(s.usage_date, s.expected_cost_usd, s.upper_band_usd, color=QUIET, alpha=0.15, lw=0,
                    label="Normal range")
    ax.plot(s.usage_date, s.expected_cost_usd, color=QUIET, lw=1.2, ls="--", label="Expected")
    ax.plot(s.usage_date, s.net_cost_usd, color=INK, lw=1.8, label="Actual")
    flagged = s[s.is_anomaly]
    ax.scatter(flagged.usage_date, flagged.net_cost_usd, color=UP, s=36, zorder=3, label="Flagged day")
    ax.yaxis.set_major_formatter(thousands)
    ax.set_title(f"{incident}: {inc.team} {inc.service_category} ran ${inc.excess_cost_usd / 1e3:,.0f}K above "
                 f"expected over {inc.days_flagged} days", loc="left", color=INK, fontweight="bold")
    ax.legend(frameon=False, ncol=4, loc="upper left")
    fig.savefig(OUT / "anomaly.png")
    plt.close(fig)


def savings_chart() -> None:
    lev = pd.read_csv(MARTS / "ml_optimization_lever_summary.csv")
    lev = lev[lev.annual_savings_usd > 0].sort_values("annual_savings_usd")
    names = lev.lever.str.replace("_", " ").str.capitalize()
    fig, ax = plt.subplots(figsize=(10, 3.6))
    ax.barh(names, lev.annual_savings_usd, color=DOWN, alpha=0.25, label="Annual savings")
    ax.barh(names, lev.risk_adjusted_annual_usd, color=DOWN, height=0.4, label="Risk-adjusted")
    for y, v in enumerate(lev.annual_savings_usd):
        ax.text(v, y, f"  ${v / 1e6:,.1f}M", va="center", color=INK)
    ax.xaxis.set_major_formatter(millions)
    ax.grid(axis="y", visible=False)
    total = lev.annual_savings_usd.sum()
    ax.set_title(f"${total / 1e6:,.1f}M in annual savings identified, by lever", loc="left", color=INK,
                 fontweight="bold")
    ax.legend(frameon=False, loc="lower right")
    fig.savefig(OUT / "savings.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    forecast_chart()
    anomaly_chart()
    savings_chart()
    print(f"  charts written to {OUT}")


if __name__ == "__main__":
    main()

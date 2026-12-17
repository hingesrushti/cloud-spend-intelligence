"""
run_pipeline.py — one command, end to end.

    python src/run_pipeline.py            # offline agent (no API key needed)
    python src/run_pipeline.py --llm      # use the Claude agent if ANTHROPIC_API_KEY is set

Steps: synthetic data -> warehouse + DQ tests -> anomaly detection -> forecast ->
optimization -> insight agent.  All Tableau extracts land in data/marts/.
"""
from __future__ import annotations

import argparse
import time

import anomaly_detection
import build_warehouse
import forecasting
import generate_data
import insight_agent
import optimization
from common import MARTS


def step(name, fn, *args):
    t = time.time()
    print(f"\n> {name}")
    out = fn(*args)
    print(f"  done in {time.time() - t:.1f}s")
    return out


def main(use_llm: bool) -> None:
    step("1/6 Generate synthetic billing data", generate_data.main)
    step("2/6 Build warehouse (raw -> staging -> marts) + data-quality tests", build_warehouse.main)
    step("3/6 Detect cost anomalies", anomaly_detection.main)
    step("4/6 Forecast spend (backtested)", forecasting.main)
    step("5/6 Generate optimization recommendations", optimization.main)
    step("6/6 Insight agent writes the QBR brief", insight_agent.main, not use_llm)
    print(f"\nTableau extracts: {MARTS}")
    for f in sorted(MARTS.glob("*.csv")):
        print(f"  {f.name:<42} {f.stat().st_size / 1e6:6.1f} MB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="use the Claude agent (needs ANTHROPIC_API_KEY)")
    main(ap.parse_args().llm)

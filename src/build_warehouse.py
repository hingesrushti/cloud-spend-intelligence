"""
build_warehouse.py
------------------
Loads data/raw/*.csv into a local DuckDB warehouse and runs the same SQL you would
run in Snowflake (sql/01 -> 05): raw DDL, staging, marts, data-quality tests.
Then exports every mart to data/marts/ as a Tableau-ready CSV.
"""
from __future__ import annotations

import sys

from common import MARTS, RAW, SQL, WAREHOUSE, connect, df, run_sql_file, strip_comments

RAW_TABLES = ["cloud_billing_line_items", "dim_account", "dim_team", "team_budgets",
              "consumption_revenue", "resource_inventory"]
MART_TABLES = ["fct_daily_spend", "agg_monthly_budget_vs_actual", "agg_quarterly_kpis",
               "agg_qoq_bridge", "agg_unit_economics_monthly", "agg_commitment_coverage_monthly"]


def main() -> None:
    if WAREHOUSE.exists():
        WAREHOUSE.unlink()
    con = connect()
    for schema in ("raw", "staging", "marts", "ml"):
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")

    run_sql_file(con, "01_raw_ddl.sql")
    for t in RAW_TABLES:
        con.execute(f"INSERT INTO raw.{t} BY NAME SELECT * FROM read_csv_auto('{RAW / (t + '.csv')}', header=true)")
        n = con.execute(f"SELECT COUNT(*) FROM raw.{t}").fetchone()[0]
        print(f"  loaded raw.{t:<28} {n:>9,} rows")

    run_sql_file(con, "02_staging.sql")
    run_sql_file(con, "03_marts.sql")

    tests = df(con, strip_comments((SQL / "05_data_quality_tests.sql").read_text()).strip().rstrip(";"))
    print("\nData-quality tests")
    for r in tests.itertuples():
        print(f"  {'PASS' if r.failures == 0 else 'FAIL'}  {r.test_name} ({r.failures})")
    if (tests["failures"] > 0).any():
        sys.exit("Data-quality tests failed - marts not exported.")

    MARTS.mkdir(parents=True, exist_ok=True)
    for t in MART_TABLES:
        out = MARTS / f"{t}.csv"
        con.execute(f"COPY marts.{t} TO '{out}' (HEADER, DELIMITER ',')")
        print(f"  exported marts.{t}")
    con.close()


if __name__ == "__main__":
    main()

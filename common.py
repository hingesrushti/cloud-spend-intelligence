"""Shared paths, warehouse connection and SQL helpers."""
from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
MARTS = ROOT / "data" / "marts"          # Tableau-ready extracts
SQL = ROOT / "sql"
OUTPUTS = ROOT / "outputs"
PROMPTS = ROOT / "prompts"
WAREHOUSE = ROOT / "data" / "warehouse.duckdb"

# The SQL in /sql is written for Snowflake. DuckDB runs it locally with a couple of
# compatibility macros, so the same files work in both places.
DUCKDB_SHIMS = [
    "CREATE OR REPLACE MACRO DAYOFWEEKISO(d) AS isodow(d)",
]


def connect(read_only: bool = False) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(WAREHOUSE), read_only=read_only)
    if not read_only:
        for shim in DUCKDB_SHIMS:
            con.execute(shim)
    return con


def strip_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def split_statements(sql: str) -> list[str]:
    return [s.strip() for s in strip_comments(sql).split(";") if s.strip()]


def run_sql_file(con: duckdb.DuckDBPyConnection, name: str) -> None:
    for stmt in split_statements((SQL / name).read_text()):
        con.execute(stmt)


def named_queries(name: str) -> dict[str, str]:
    """Parse a file of `-- name: x` blocks into {x: sql}."""
    text = (SQL / name).read_text()
    out = {}
    for block in re.split(r"^-- name:\s*", text, flags=re.M)[1:]:
        qname, body = block.split("\n", 1)
        out[qname.strip()] = strip_comments(body).strip().rstrip(";")
    return out


def df(con: duckdb.DuckDBPyConnection, sql: str) -> pd.DataFrame:
    return con.execute(sql).df()

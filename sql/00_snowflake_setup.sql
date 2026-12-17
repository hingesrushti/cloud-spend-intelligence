-- =============================================================================
-- 00_snowflake_setup.sql   (run in Snowflake only — the local DuckDB build skips this)
-- Creates the database, schemas, warehouse and loads the raw CSVs from a stage.
-- Run 01 -> 05 afterwards; they are written to run unchanged in Snowflake.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS CLOUD_SPEND_BI;
USE DATABASE CLOUD_SPEND_BI;

CREATE SCHEMA IF NOT EXISTS RAW;      -- landed billing exports, untouched
CREATE SCHEMA IF NOT EXISTS STAGING;  -- cleaned, typed, tag-mapped
CREATE SCHEMA IF NOT EXISTS MARTS;    -- business-ready models that Tableau reads
CREATE SCHEMA IF NOT EXISTS ML;       -- model outputs written back by Python

CREATE WAREHOUSE IF NOT EXISTS BI_WH
  WAREHOUSE_SIZE = 'XSMALL' AUTO_SUSPEND = 60 AUTO_RESUME = TRUE;  -- practice what we preach on cost
USE WAREHOUSE BI_WH;

CREATE OR REPLACE FILE FORMAT RAW.CSV_FMT
  TYPE = CSV SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '"' NULL_IF = ('', 'NULL');

CREATE OR REPLACE STAGE RAW.LANDING FILE_FORMAT = RAW.CSV_FMT;
-- From SnowSQL:  PUT file://data/raw/*.csv @RAW.LANDING AUTO_COMPRESS=TRUE

-- After running 01_raw_ddl.sql:
-- COPY INTO RAW.CLOUD_BILLING_LINE_ITEMS FROM @RAW.LANDING/cloud_billing_line_items.csv.gz
-- COPY INTO RAW.DIM_ACCOUNT            FROM @RAW.LANDING/dim_account.csv.gz
-- COPY INTO RAW.DIM_TEAM               FROM @RAW.LANDING/dim_team.csv.gz
-- COPY INTO RAW.TEAM_BUDGETS           FROM @RAW.LANDING/team_budgets.csv.gz
-- COPY INTO RAW.CONSUMPTION_REVENUE    FROM @RAW.LANDING/consumption_revenue.csv.gz
-- COPY INTO RAW.RESOURCE_INVENTORY     FROM @RAW.LANDING/resource_inventory.csv.gz

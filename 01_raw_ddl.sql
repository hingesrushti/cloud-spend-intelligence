-- =============================================================================
-- 01_raw_ddl.sql — raw landing tables (one per source export)
-- =============================================================================

CREATE OR REPLACE TABLE raw.cloud_billing_line_items (
    line_item_id      BIGINT        NOT NULL,
    usage_date        DATE          NOT NULL,
    cloud_provider    VARCHAR(10)   NOT NULL,   -- AWS | Azure | GCP
    account_id        VARCHAR(40)   NOT NULL,
    region            VARCHAR(30),
    service_category  VARCHAR(30)   NOT NULL,   -- normalized across providers
    service_name      VARCHAR(60)   NOT NULL,   -- provider-native service name
    pricing_model     VARCHAR(20)   NOT NULL,   -- Committed | On-Demand
    usage_quantity    NUMERIC(18,2),
    usage_unit        VARCHAR(20),
    list_cost_usd     NUMERIC(18,2)  NOT NULL,
    net_cost_usd      NUMERIC(18,2)  NOT NULL    -- after enterprise + commitment discounts
);

CREATE OR REPLACE TABLE raw.dim_account (
    account_id      VARCHAR(40) NOT NULL,
    account_name    VARCHAR(100),
    cloud_provider  VARCHAR(10),
    region          VARCHAR(30),
    environment     VARCHAR(20),     -- prod | staging | dev
    team            VARCHAR(60),     -- owning team (from the account tagging policy)
    launch_date     DATE
);

CREATE OR REPLACE TABLE raw.dim_team (
    team          VARCHAR(60) NOT NULL,
    team_code     VARCHAR(10),
    eng_org       VARCHAR(60),
    product_area  VARCHAR(60),
    vp_owner      VARCHAR(60),
    cost_center   VARCHAR(20)
);

CREATE OR REPLACE TABLE raw.team_budgets (
    budget_month  DATE         NOT NULL,
    team          VARCHAR(60)  NOT NULL,
    budget_usd    NUMERIC(18,2) NOT NULL
);

CREATE OR REPLACE TABLE raw.consumption_revenue (
    usage_date               DATE        NOT NULL,
    product_area             VARCHAR(60) NOT NULL,
    credits_consumed         NUMERIC(18,0),
    consumption_revenue_usd  NUMERIC(18,2)
);

CREATE OR REPLACE TABLE raw.resource_inventory (
    resource_id        VARCHAR(20) NOT NULL,
    account_id         VARCHAR(40),
    cloud_provider     VARCHAR(10),
    service_category   VARCHAR(30),
    service_name       VARCHAR(60),
    environment        VARCHAR(20),
    team               VARCHAR(60),
    monthly_cost_usd   NUMERIC(18,2),
    owner_tag          VARCHAR(60),   -- NULL = untagged resource
    resource_type      VARCHAR(40),
    storage_tier       VARCHAR(30),
    last_access_days   INTEGER,
    avg_cpu_util_pct   NUMERIC(5,1),
    p95_cpu_util_pct   NUMERIC(5,1),
    runtime_hours_30d  INTEGER,
    pricing_model      VARCHAR(20)
);

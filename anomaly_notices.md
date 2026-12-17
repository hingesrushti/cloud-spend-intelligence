# Anomaly notices to cost owners

## INC-001 - ML Training (Critical)

AI Accelerators spend in `aws-mlt-prod` ran $437K above expected from 2026-08-11 to 2026-08-19 (9 days, peak 245.6% above normal). Possible causes to check: AI Accelerators in prod on AWS, spike landed on on-demand pricing (above committed baseline). Was this planned work? If not, please add a guardrail (budget alert, quota or auto-shutdown) so it can't recur.

## INC-002 - Storage Layer (Critical)

Storage spend in `aws-sl-prod` ran $261K above expected from 2026-10-20 to 2026-10-25 (6 days, peak 77.3% above normal). Possible causes to check: Storage in prod on AWS. Was this planned work? If not, please add a guardrail (budget alert, quota or auto-shutdown) so it can't recur.

## INC-005 - Data Sharing (High)

Data Transfer spend in `azure-ds-prod` ran $97K above expected from 2026-09-14 to 2026-09-20 (7 days, peak 400.4% above normal). Possible causes to check: Data Transfer in prod on Azure. Was this planned work? If not, please add a guardrail (budget alert, quota or auto-shutdown) so it can't recur.

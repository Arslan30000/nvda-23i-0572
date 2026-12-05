# NVDA Market Intelligence | 23i-0572

Autonomous MLOps service for estimating P(NVDA next trading-session close > latest completed close). Muhammad Arslan, Fall 2026 open lab. Research simulation; no investment advice or order execution.

## Current status
Stage 1 foundation is complete locally. This repository is being populated; training, replay integration, hosting, and Slack alert delivery are not yet claimed. The instructor provides central API credentials only for the later replay.

## Data and provenance
The locally supplied `all_stocks_5yr.csv` has 505 ticker symbols and an extra `Name` column, while the brief describes an NVDA-only six-column CSV. The development extractor selects `Name == NVDA` and writes `date,open,high,low,close,volume`: 1,259 sessions from 2013-02-08 through 2018-02-07. Its price adjustment policy is unverified. Confirm whether the instructor supplies a separate authoritative adjusted CSV before finalizing the model. Do not use this historical file as future replay truth.

## Design and stages
1. Foundation: inspect the brief and dataset, create isolated environment, plan, Git history, and secret-safe configuration.
2. Reproducible ML: validate OHLCV, DVC-version initial and changed data, build past-only features and next-session labels, compare a majority baseline to a CPU classifier with time-ordered tests; log parameters, data hashes, metrics, artifacts and promotions to MLflow.
3. Autonomous replay: FastAPI health/readiness/latest prediction/metrics/agent status; offline and replay modes; poll GET `/v1/session` and `/v1/bars`, verify identity, persist original snapshots and idempotent payload/receipt, submit predictions and agent evidence with deadline-aware retry; track delayed labels. Detect data/performance drift, automatically retrain, reject weak candidates, and retain fallback. Test with local API fixtures only during development.
4. Operations: Docker Compose persistent state; Prometheus, Grafana and Alertmanager with a verified real Slack alert; pytest and GitHub Actions tests/build/versioned GHCR image.
5. Deployment: run the complete stack on a suitable free host for at least seven days, verify external reachability and persistence, document evidence and final commit SHA, then freeze code and thresholds before replay.

## Guardrails
Binary UP means next close strictly exceeds current close; ties are DOWN. The latest visible row has no known label. `probability_up` is in [0,1], and direction is UP only when it exceeds 0.5. Do not mix adjusted and unadjusted bars; reject malformed values rather than fabricate data. Keep token and Slack webhook in untracked environment variables. No instructor API call is made during development.

[Assignment specification](https://github.com/hammadmajeed/mlops_fall_26_open_lab).

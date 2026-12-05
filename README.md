# NVDA Market Intelligence | 23i-0572

An unattended MLOps service for estimating the probability that NVIDIA's next trading-session close exceeds its latest completed close. Built by Muhammad Arslan for the Fall 2026 open lab.

## Status

Stages 1 and 2 are published. Stage 2 has two DVC dataset snapshots (`data-v1` with 1,000 rows and `data-v2` with 1,259), a real SQLite-backed MLflow run and an eligible model. Stage 3 implements the unattended offline/replay service, durable event ledger, local API mock, drift checks, retraining gate, and inspection endpoints. The local mock is development-only; instructor replay acceptance, deployed monitoring, Slack delivery and seven-day hosting still require evidence. Instructor credentials remain outside Git.

## Data provenance

The locally supplied `data/all_stocks_5yr.csv` contains 505 ticker symbols and a `Name` column, unlike the assignment's stated NVDA-only six-column input. `scripts/prepare_data.py` selects only `Name == NVDA`, writes `data/raw/nvda.csv` with `date,open,high,low,close,volume`, and prints its SHA-256. The source has 1,259 NVDA sessions dated 2013-02-08 through 2018-02-07. The original source file is excluded from Git. The derived snapshot is a development artifact.

## Development environment

The verified Stage 2 environment is WSL with Python 3.14.4, DVC 3.67.1 and MLflow 3.18.0. Install `requirements-mlops.txt` in an isolated environment; the Stage 3 service adds FastAPI and Uvicorn. `data/raw/nvda.csv` is recovered with `dvc pull`, and `scripts/train.py` writes `artifacts/model.json`, `evidence/stage2_metrics.json` and `evidence/model_manifest.json`. Set `DATA_MODE=offline` to inspect without any central API calls; `DATA_MODE=replay` requires `MARKET_API_URL`, `MARKET_API_TOKEN` and `SESSION_ID`. Never commit those values. Docker Compose is planned in Stage 4.

## Stage 2 experiment and decisions

- Validate exact columns, unique ascending ISO dates, finite positive OHLC within bounds and nonnegative integral volume. Holiday/weekend gaps are allowed. Reject invalid rows rather than silently repair them.
- Six causal features use completed bars only: one- and five-session return, intraday return, high/low range, current volume versus the prior 20 sessions, and 20-return volatility. The first 20 sessions are warm-up; the final row has features but no label. The label is `next_close > current_close`.
- Use chronological 70/15/15 train/validation/test portions with one boundary row dropped between partitions so a partition's last label cannot depend on a later partition's first bar. Fit scaling statistics on training rows only. Compare regularized logistic regression penalties 0.01, 0.1 and 1.0 on validation Brier; inspect test exactly once after selection.
- The baseline is a smoothed training UP rate. A candidate is eligible only if validation Brier is within 0.002 of baseline and validation log loss within 0.01. This tolerates a tiny finite-sample fluctuation but rejects material degradation. Serving promotion uses an additional incumbent comparison in Stage 3.
- On the supplied extract: 1,259 bars, 865 train / 185 validation / 186 test labeled rows, with two partition boundary labels deliberately unused. Selected L2 penalty 1.0. Validation Brier 0.24880 versus baseline 0.24877; test Brier 0.24497 versus baseline 0.24594. These small differences do not establish financial value or guarantee replay performance. See the machine-readable evidence for accuracy and log loss.
- DVC tracks an initial 1,000-row prefix and the full 1,259-row snapshot at the same path, tagged `data-v1` and `data-v2`. The `dvc-storage` cache is committed so a clean checkout can retrieve both versions; an independent clean-clone pull is still to be verified.
- MLflow 3.18 uses SQLite tracking (`mlflow.db`) because its file backend rejects new runs by default. The selected experiment run is `b255c18d7dcd46e2ab4997dbdd9161e9`, linked to DVC MD5 `a95bccd5b9b3a8fbc57db2766cf5979e`. The local database and artifact directory are bundled in `evidence/mlflow_tracking.tar.gz`.

## Stage 3 engineering decisions

- Use `DATA_MODE=offline` by default. Replay requires all three central API settings, polls the session and bars only in replay, and sends authenticated predictions and evidence. `tests/mock_market.py` implements a local contract simulator; its accepted receipts are not instructor acceptance.
- The SQLite ledger keys predictions by `(session_id, event_id)`, persists the complete JSON payload before posting, and reuses the exact bytes/values on retry and restart. A 200/201 response counts only when its receipt says `ACCEPTED`; permanent authorization, identity or schema errors stop submission retries. The latest prediction, receipt and attempt history remain inspectable in `evidence/`.
- Validate bar structure and temporal order before predicting; invalid or insufficient data yields an explicit abstention. Preserve each received snapshot, use only completed bars through `as_of`, and log validation/drift/submission decisions in JSONL. `/health`, `/ready`, `/prediction/latest`, `/agent/status` and `/metrics` provide local inspection.
- Flag distribution drift when the mean absolute return of the latest 20 intervals is outside 0.5–2.0 times the preceding 60; flag outcome drift after 20 matured predictions when Brier exceeds 0.35. These are explicit operational heuristics, not statistical significance claims. Candidate training starts after prediction submission in a background thread. A replacement must beat both smoothed baseline and serving incumbent on chronological validation within 0.002 Brier; otherwise retain the incumbent. Promotion writes a versioned model hash and manifest; a failed/rejected candidate leaves the incumbent serving.
- The retraining gate and mock behavior need runtime verification on WSL. A local replay does not prove seven-day operation, live central receipts, or delivered Slack alerts.

## Stage 3 WSL verification results

On 2026-12-05 the WSL run passed all 7 unit tests. The local mock replay returned a `PREDICTED` result for `mock-event-001`, HTTP 201 and accepted receipt `local-1`; `/health`, `/ready`, `/prediction/latest`, `/agent/status` and `/metrics` all returned successfully. Later `POLL_FAILED` log rows appeared after the local mock was stopped while the poller was still running. This validates the local mock flow, not live instructor acceptance.

## Stage 4 operations

Compose provides the FastAPI agent, Prometheus, Grafana and Alertmanager, with named persistent volumes. Prometheus scrapes service metrics and alerts on service unavailability, submission failures and drift. Alertmanager uses a private webhook file to send alerts to `#mlops-alerts`. GitHub Actions runs tests and compilation on pushes and pull requests, then builds and publishes the `main` image to GHCR if tests pass. Real Slack delivery requires setting `monitoring/slack_webhook` locally; neither delivery nor public hosting is claimed until verified.

## Stage 4 verification results

On 2026-12-05 the full Docker Compose stack (`app`, `prometheus`, `alertmanager`, `grafana`) built and started cleanly on WSL (`nvda-23i-0572-app-1` healthy on `:8000`, `prometheus` on `:9090`, `alertmanager` on `:9093`, `grafana` on `:3000`). Prometheus actively scraped `GET /metrics` (`200 OK`). `/health` returned `{"status":"ok","roll_no":"23i-0572"}`, `/ready` returned `{"ready":true,"model_version":null}`, `/agent/status` returned `WAITING` with `drift_detected: false`, and `/metrics` exposed `nvda_predictions_total`, `nvda_data_validation_failures_total`, `nvda_drift_detected`, and `nvda_model_retrains_total`. Live Slack delivery was verified via `POST /alerts/test`, delivering `"Stage 4 test alert: NVDA MLOps service is reachable."` to `#mlops-alerts`.

## Stage 5 deployment

The containerized FastAPI service is deployed on Render (`Dockerfile` builds from GitHub, pulls `data/raw/nvda.csv` from `dvc-storage` via `dvc config core.no_scm true && dvc pull`, and trains the initial model on startup if `artifacts/model.json` is absent).

- **Live URL:** `<your-render-url>`
- **Health check:** `<your-render-url>/health`
- **Status & Metrics:** `<your-render-url>/agent/status`, `<your-render-url>/metrics`

## Development roadmap

1. **Foundation:** record requirements and design choices, inspect/derive NVDA data, create isolated Python environment and Git repository.
2. **Data and model:** validate OHLCV, version initial and changed snapshots with DVC, build time-respecting features and labels, compare baseline and calibrated classifier, log MLflow runs and promotion decisions.
3. **Autonomous service:** implement offline and replay modes, persistent event ledger, local contract mock, polling/retries/receipts, drift detection, retraining and candidate rejection/fallback, FastAPI endpoints and tests.
4. **Operations:** containerize with Compose; add Prometheus, Grafana, Alertmanager and Slack delivery; GitHub Actions tests, image build and versioned GHCR publication.
5. **Deployment and evidence:** deploy the full Compose stack to a free eligible always-on host for at least seven days, verify external reachability and persistent state, document dashboard/alert evidence, freeze commit and submit URL/SHA; replay only when credentials are issued.

## Initial engineering decisions to verify experimentally

- Predict `P(next close > current close)` using only information available at the current close; equal closes count as DOWN. The last visible row never receives a label.
- Prefer a CPU-friendly, interpretable model and time-ordered validation. Report accuracy alongside log loss, Brier score, and a majority-class baseline; never claim profitable trading from classification accuracy alone.
- Treat malformed OHLCV as data-quality failure, distinct from distribution or outcome drift. Keep immutable received snapshots and a durable event ledger for idempotent submission.
- Make thresholds and promotion policy explicit in code before replay. Retraining must not block polling or replace a serving model unless the candidate passes fixed gates.
- Keep all API tokens and Slack webhook URLs in runtime environment variables or untracked `.env`; publish only placeholder examples.

## Assignment source

[Instructor specification](https://github.com/hammadmajeed/mlops_fall_26_open_lab). The instructor's central API must not be contacted during development.

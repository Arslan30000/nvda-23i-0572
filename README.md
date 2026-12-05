# NVDA Market Intelligence | 23i-0572

An unattended MLOps service for estimating the probability that NVIDIA's next trading-session close exceeds its latest completed close. Built by Muhammad Arslan for the Fall 2026 open lab.

## Status

Stage 1 is published. Stage 2 has a runnable offline model and validation evidence. DVC and MLflow execution remain pending on a machine with package access; no replay submission, deployed service, or Slack delivery is claimed. The instructor's replay credentials arrive later and must remain outside Git.

## Data provenance

The locally supplied `data/all_stocks_5yr.csv` contains 505 ticker symbols and a `Name` column, unlike the assignment's stated NVDA-only six-column input. `scripts/prepare_data.py` selects only `Name == NVDA`, writes `data/raw/nvda.csv` with `date,open,high,low,close,volume`, and prints its SHA-256. The source has 1,259 NVDA sessions dated 2013-02-08 through 2018-02-07. The original source file is excluded from Git. The derived snapshot is a development artifact.

## Start locally (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe scripts/prepare_data.py
```

Run Stage 2 without optional packages: `python -m unittest discover -s tests -v` and `python scripts/train.py`. Outputs are `artifacts/model.json`, `evidence/stage2_metrics.json`, and `evidence/model_manifest.json`. Install `requirements-mlops.txt` and rerun to create genuine MLflow runs. Docker Compose is required for final deployment; Docker is currently unavailable in this shell.

## Stage 2 experiment and decisions

- Validate exact columns, unique ascending ISO dates, finite positive OHLC within bounds and nonnegative integral volume. Holiday/weekend gaps are allowed. Reject invalid rows rather than silently repair them.
- Six causal features use completed bars only: one- and five-session return, intraday return, high/low range, current volume versus the prior 20 sessions, and 20-return volatility. The first 20 sessions are warm-up; the final row has features but no label. The label is `next_close > current_close`.
- Use chronological 70/15/15 train/validation/test portions with one boundary row dropped between partitions so a partition's last label cannot depend on a later partition's first bar. Fit scaling statistics on training rows only. Compare regularized logistic regression penalties 0.01, 0.1 and 1.0 on validation Brier; inspect test exactly once after selection.
- The baseline is a smoothed training UP rate. A candidate is eligible only if validation Brier is within 0.002 of baseline and validation log loss within 0.01. This tolerates a tiny finite-sample fluctuation but rejects material degradation. Eligibility is not yet service deployment; serving promotion/fallback will be implemented in Stage 3.
- On the supplied extract: 1,259 bars, 865 train / 185 validation / 186 test labeled rows, with two partition boundary labels deliberately unused. Selected L2 penalty 1.0. Validation Brier 0.24880 versus baseline 0.24877; test Brier 0.24497 versus baseline 0.24594. These small differences do not establish financial value or guarantee replay performance. See the machine-readable evidence for accuracy and log loss.
- DVC must capture an initial 1,000-row prefix and the full changed 1,259-row snapshot on the same `data/raw/nvda.csv` path. The source CSV is retained locally. A packaged DVC cache in the Git repository makes both versions retrievable; no DVC claim is made until the commands in `DECISIONS.md` execute and a clean clone passes `dvc pull`.
- MLflow logging is optional at import time so this bare-Python environment can test the model. With MLflow installed, every penalty gets a real run with parameters, validation metrics, dataset hash and label cutoff. The selected run logs the serialized model artifact. `mlflow: not_logged` in evidence means there is no run yet; rerun after installation and export evidence.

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

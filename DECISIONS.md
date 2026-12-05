# Engineering decisions | 23i-0572

## Stage 1 and 2

- The supplied local CSV has 505 tickers and a `Name` column. Select only NVDA and retain the six required OHLCV columns. Keep the 29 MB source out of Git. The derived 1,259-row extract is a development input.
- Reject duplicate/nonchronological dates, invalid ISO dates, nonfinite or nonpositive prices, OHLC bounds violations and negative/fractional volume. Weekend and holiday gaps are normal. Invalid observations should trigger a data-quality response, not be silently repaired.
- At the close of session t use only bars through t. Label UP iff the next visible close strictly exceeds close(t); ties are DOWN. Exclude the final row from supervised labels.
- Use completed-session one- and five-day return, intraday return, high/low range, current/prior-20 volume ratio and 20-return volatility. Twenty bars are a warm-up. This small, interpretable feature set is CPU-friendly and avoids future-derived inputs.
- Use chronological 70/15/15 train/validation/test partitions with one unused boundary label between partitions. Fit feature means and scales only on training rows. Compare three L2 strengths (0.01, 0.1, 1.0) by validation Brier, then evaluate test once. Compare to smoothed training UP prevalence.
- Choose standardized logistic regression for a reloadable JSON model and probability output. Candidate eligibility requires validation Brier <= baseline + 0.002 and log loss <= baseline + 0.01. Eligibility is not a serving promotion; Stage 3 implements actual deployment and fallback.
- Local measured result: 865 train, 185 validation, 186 test rows; penalty 1.0. Validation Brier 0.248798 versus baseline 0.248766; test Brier 0.244967 versus baseline 0.245939. The narrow difference is not evidence of trading value. See `evidence/stage2_metrics.json` and `evidence/model_manifest.json`.
- WSL executed DVC 3.67.1 and MLflow 3.18.0. `data-v1` and `data-v2` contain 1,000 and 1,259 rows respectively, and packaged DVC storage holds both. SQLite MLflow run `b255c18d7dcd46e2ab4997dbdd9161e9` is linked to full-data DVC MD5 `a95bccd5b9b3a8fbc57db2766cf5979e`; tracking evidence is packaged. Clean-clone DVC pull remains an independent verification step.
- Source and experiment policy will be frozen before replay. The service must never call the instructor API during development. Secrets stay in untracked environment variables.

## Risks and pending decisions

- Repository renamed to `nvda-23i-0572` to match the instructor's naming convention. Update all future clone and submission URLs to the canonical path.
- Stage 3 uses a SQLite event ledger keyed by session and event. Persist the exact payload before posting and record every attempt and accepted receipt. Invalid bars cause abstention; data drift is a 20/60 absolute-return ratio outside [0.5, 2.0], and outcome drift is Brier > 0.35 after 20 matured predictions. A background candidate must pass chronological baseline and incumbent Brier gates, retaining the incumbent on rejection or failure. The local mock validates this contract without contacting instructor systems. Full runtime verification and instructor receipts remain pending.
- Stage 4 must prove Compose, CI, monitoring and real Slack alert delivery. Stage 5 must prove seven-day hosting and external reachability.

## Stage 4

- Containerized the FastAPI agent, Prometheus, Alertmanager, and Grafana with Docker Compose using named persistent volumes (`evidence`, `prometheus`, `grafana`) and read-only monitoring configs.
- Configured Alertmanager to read the Slack incoming webhook from `SLACK_WEBHOOK_FILE` (`./monitoring/slack_webhook`, untracked) and `/alerts/test` in `src/service.py` to read `SLACK_WEBHOOK_URL` from `.env` (untracked), keeping all secrets out of Git.
- Verified local Compose startup, Prometheus scraping of `/metrics`, and live Slack delivery via `POST /alerts/test` to `#mlops-alerts` on 2026-12-05.
- GitHub Actions (`.github/workflows/ci.yml`) runs tests and builds/publishes versioned images to GHCR on `main`.

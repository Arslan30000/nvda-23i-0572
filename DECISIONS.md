# Engineering decisions | 23i-0572

## Stage 1 and 2

- The supplied local CSV has 505 tickers and a `Name` column. Select only NVDA and retain the six required OHLCV columns. Keep the 29 MB source out of Git. The derived 1,259-row extract is a development input.
- Reject duplicate/nonchronological dates, invalid ISO dates, nonfinite or nonpositive prices, OHLC bounds violations and negative/fractional volume. Weekend and holiday gaps are normal. Invalid observations should trigger a data-quality response, not be silently repaired.
- At the close of session t use only bars through t. Label UP iff the next visible close strictly exceeds close(t); ties are DOWN. Exclude the final row from supervised labels.
- Use completed-session one- and five-day return, intraday return, high/low range, current/prior-20 volume ratio and 20-return volatility. Twenty bars are a warm-up. This small, interpretable feature set is CPU-friendly and avoids future-derived inputs.
- Use chronological 70/15/15 train/validation/test partitions with one unused boundary label between partitions. Fit feature means and scales only on training rows. Compare three L2 strengths (0.01, 0.1, 1.0) by validation Brier, then evaluate test once. Compare to smoothed training UP prevalence.
- Choose standardized logistic regression for a reloadable JSON model and probability output. Candidate eligibility requires validation Brier <= baseline + 0.002 and log loss <= baseline + 0.01. Eligibility is not a serving promotion; Stage 3 implements actual deployment and fallback.
- Local measured result: 865 train, 185 validation, 186 test rows; penalty 1.0. Validation Brier 0.248798 versus baseline 0.248766; test Brier 0.244967 versus baseline 0.245939. The narrow difference is not evidence of trading value. See `evidence/stage2_metrics.json` and `evidence/model_manifest.json`.
- DVC is required for initial and changed snapshots, with an accessible remote or packaged cache. MLflow is required for genuine runs and artifacts. Neither tool ran in the current shell because package download failed (PyPI DNS), so run IDs and DVC revision are null. Do not claim completion from configuration alone.
- Source and experiment policy will be frozen before replay. The service must never call the instructor API during development. Secrets stay in untracked environment variables.

## Risks and pending decisions

- The repository name differs from the specification's `nvda-<ROLL_NO>` convention. Resolve before final submission while preserving the repository URL history.
- Stage 3 must prove durable event identity, accepted receipts, drift-triggered retraining, candidate rejection/promotion and fallback. Stage 4 must prove Compose, CI, monitoring, and real Slack alert delivery. Hosting for seven days is still pending.

"""Leakage-safe, dependency-free reference model for completed NVDA sessions."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from datetime import date
from pathlib import Path
from statistics import fmean, pstdev

FIELDS = ("date", "open", "high", "low", "close", "volume")
FEATURES = ("return_1", "return_5", "intraday", "range", "volume_ratio_20", "volatility_20")
WARMUP = 20


def load_bars(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(FIELDS):
            raise ValueError(f"Expected exactly {FIELDS}; got {reader.fieldnames}")
        raw = list(reader)
    if len(raw) < WARMUP + 3:
        raise ValueError("Insufficient historical sessions")
    bars: list[dict] = []
    previous: str | None = None
    for number, row in enumerate(raw, start=2):
        day = row["date"]
        try:
            if date.fromisoformat(day).isoformat() != day or (previous and day <= previous):
                raise ValueError("Invalid, duplicate or nonchronological date")
            values = {key: float(row[key]) for key in FIELDS[1:5]}
            if any(not math.isfinite(v) or v <= 0 for v in values.values()):
                raise ValueError("Prices must be finite and positive")
            low, high = values["low"], values["high"]
            if low > high or any(not low <= values[key] <= high for key in ("open", "close")):
                raise ValueError("OHLC bounds violated")
            volume_text = row["volume"]
            if not volume_text.isdecimal():
                raise ValueError("Volume must be a nonnegative integer")
            bars.append({"date": day, **values, "volume": int(volume_text)})
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Row {number} ({day}): {exc}") from exc
        previous = day
    return bars


def feature_at(bars: list[dict], index: int) -> list[float]:
    """Use only bars up to and including index, which is the completed as_of session."""
    if index < WARMUP or index >= len(bars):
        raise ValueError("Need 20 prior sessions and one current completed session")
    current = bars[index]
    previous = bars[index - 1]
    recent_returns = [bars[j]["close"] / bars[j - 1]["close"] - 1 for j in range(index - 19, index + 1)]
    prior_volume = fmean(b["volume"] for b in bars[index - 20:index])
    return [
        current["close"] / previous["close"] - 1,
        current["close"] / bars[index - 5]["close"] - 1,
        current["close"] / current["open"] - 1,
        current["high"] / current["low"] - 1,
        current["volume"] / prior_volume - 1 if prior_volume else 0.0,
        pstdev(recent_returns),
    ]


def labeled_rows(bars: list[dict]) -> list[dict]:
    return [
        {"as_of": bars[i]["date"], "label_date": bars[i + 1]["date"],
         "x": feature_at(bars, i), "y": int(bars[i + 1]["close"] > bars[i]["close"])}
        for i in range(WARMUP, len(bars) - 1)
    ]


def split(rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    n = len(rows)
    first, second = int(n * .70), int(n * .85)
    if first < 30 or second == first or second == n:
        raise ValueError("Insufficient observations for chronological splits")
    # The last training label belongs to the next session, which can be the
    # first validation as_of. Drop the two boundary rows to keep cutoffs distinct.
    return rows[:first - 1], rows[first:second - 1], rows[second:]


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1 / (1 + z)
    z = math.exp(value)
    return z / (1 + z)


def train(rows: list[dict], penalty: float = 0.1, epochs: int = 800) -> dict:
    means = [fmean(row["x"][j] for row in rows) for j in range(len(FEATURES))]
    scales = [max(pstdev(row["x"][j] for row in rows), 1e-12) for j in range(len(FEATURES))]
    x = [[(v - means[j]) / scales[j] for j, v in enumerate(row["x"])] for row in rows]
    y = [row["y"] for row in rows]
    weights = [0.0] * len(FEATURES)
    intercept = math.log((sum(y) + .5) / (len(y) - sum(y) + .5))
    for _ in range(epochs):
        errors = [_sigmoid(intercept + sum(a * b for a, b in zip(weights, sample))) - target
                  for sample, target in zip(x, y)]
        intercept -= .1 * fmean(errors)
        for j in range(len(weights)):
            weights[j] -= .1 * (fmean(e * sample[j] for e, sample in zip(errors, x)) + penalty * weights[j])
    return {"family": "standardized_logistic_regression", "features": FEATURES,
            "means": means, "scales": scales, "weights": weights, "intercept": intercept,
            "penalty": penalty, "epochs": epochs, "trained_through": rows[-1]["label_date"]}


def predict(model: dict, vector: list[float]) -> float:
    z = model["intercept"] + sum(w * (v - m) / s for w, v, m, s in
                                  zip(model["weights"], vector, model["means"], model["scales"]))
    return _sigmoid(z)


def metrics(rows: list[dict], probabilities: list[float]) -> dict:
    if len(rows) != len(probabilities) or not rows:
        raise ValueError("Metrics require a nonempty matched set")
    y = [row["y"] for row in rows]
    p = [min(max(value, 1e-12), 1 - 1e-12) for value in probabilities]
    return {"n": len(rows), "up_rate": fmean(y),
            "accuracy": fmean(int((value > .5) == bool(target)) for value, target in zip(p, y)),
            "brier": fmean((value - target) ** 2 for value, target in zip(p, y)),
            "log_loss": fmean(-(target * math.log(value) + (1 - target) * math.log1p(-value))
                              for value, target in zip(p, y))}


def canonical_sha256(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()

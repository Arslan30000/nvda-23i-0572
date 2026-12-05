"""Chronological offline experiment. Optional MLflow logging when installed."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.nvda_ml import feature_at, labeled_rows, load_bars, metrics, predict, split, train


def main() -> None:
    dataset = ROOT / "data" / "raw" / "nvda.csv"
    bars = load_bars(dataset)
    training, validation, test = split(labeled_rows(bars))
    baseline_p = (sum(row["y"] for row in training) + .5) / (len(training) + 1)
    baseline = {part: metrics(rows, [baseline_p] * len(rows))
                for part, rows in (("validation", validation), ("test", test))}
    candidates = []
    for penalty in (0.01, 0.1, 1.0):
        model = train(training, penalty=penalty)
        score = metrics(validation, [predict(model, row["x"]) for row in validation])
        candidates.append((score["brier"], penalty, model, score))
    candidates.sort(key=lambda item: item[0])
    _, penalty, model, validation_score = candidates[0]
    # Test is evaluated once after model and hyperparameter selection on validation.
    test_score = metrics(test, [predict(model, row["x"]) for row in test])
    model_path = ROOT / "artifacts" / "model.json"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model_bytes = (json.dumps(model, sort_keys=True, separators=(",", ":")) + "\n").encode()
    model_path.write_bytes(model_bytes)
    model_sha = hashlib.sha256(model_bytes).hexdigest()
    data_sha = hashlib.sha256(dataset.read_bytes()).hexdigest()
    pointer = dataset.with_suffix(dataset.suffix + ".dvc")
    pointer_text = pointer.read_text(encoding="utf-8") if pointer.exists() else ""
    match = re.search(r"^\s*-?\s*md5:\s+([0-9a-f]{32})\s*$", pointer_text, re.MULTILINE)
    dvc_revision = match.group(1) if match else None
    report = {
        "dataset": "data/raw/nvda.csv", "dataset_sha256": data_sha,
        "dvc_revision": dvc_revision,
        "rows": len(bars), "labeled_rows": len(training) + len(validation) + len(test),
        "split": {"train": [training[0]["as_of"], training[-1]["as_of"], len(training)],
                  "validation": [validation[0]["as_of"], validation[-1]["as_of"], len(validation)],
                  "test": [test[0]["as_of"], test[-1]["as_of"], len(test)]},
        "training_label_cutoff": training[-1]["label_date"],
        "selected_penalty": penalty,
        "candidates": [{"penalty": item[1], "validation": item[3]} for item in candidates],
        "baseline": baseline,
        "model": {"validation": validation_score, "test": test_score},
        "model_sha256": model_sha,
        "next_session_probability_up": predict(model, feature_at(bars, len(bars) - 1)),
    }
    report["promotion"] = {
        "decision": "eligible" if validation_score["brier"] <= baseline["validation"]["brier"] + .002
        and validation_score["log_loss"] <= baseline["validation"]["log_loss"] + .01 else "reject",
        "rule": "validation Brier <= training-prevalence baseline + 0.002 and log loss <= baseline + 0.01",
        "note": "Eligibility is a development gate; service deployment and fallback are Stage 3.",
    }
    # MLflow is an explicit requirement. This local environment has no package
    # access, so absent MLflow is reported rather than simulated as a real run.
    try:
        import mlflow
    except ImportError:
        report["mlflow"] = "not_logged: install requirements and rerun"
    else:
        mlflow.set_tracking_uri("sqlite:///" + str(ROOT / "mlflow.db"))
        mlflow.set_experiment("nvda-direction-offline")
        run_ids = []
        for _, candidate_penalty, candidate, candidate_score in candidates:
            with mlflow.start_run(run_name=f"logistic-l2-{candidate_penalty}") as run:
                mlflow.log_params({"penalty": candidate_penalty, "epochs": candidate["epochs"],
                                   "features": ",".join(candidate["features"]), "split": "70-15-15 chronological"})
                mlflow.log_metrics({f"validation_{k}": v for k, v in candidate_score.items()})
                mlflow.set_tags({"dataset_sha256": data_sha, "dvc_revision": dvc_revision or "untracked",
                                 "training_label_cutoff": training[-1]["label_date"]})
                mlflow.log_artifact(str(model_path)) if candidate_penalty == penalty else None
                run_ids.append({"penalty": candidate_penalty, "run_id": run.info.run_id})
        report["mlflow"] = {"runs": run_ids, "selected_run_id": next(
            r["run_id"] for r in run_ids if r["penalty"] == penalty)}
    report_path = ROOT / "evidence" / "stage2_metrics.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    manifest = {"model_version": f"nvda-logistic-{model_sha[:12]}", "model_path": "artifacts/model.json",
                "model_sha256": model_sha, "trained_through": model["trained_through"],
                "data_sha256": data_sha, "dvc_revision": dvc_revision,
                "mlflow_run_id": report["mlflow"].get("selected_run_id") if isinstance(report["mlflow"], dict) else None,
                "validation_metrics": validation_score, "promotion": report["promotion"]}
    (report_path.parent / "model_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

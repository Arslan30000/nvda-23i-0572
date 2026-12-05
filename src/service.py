"""Inspection API and unattended polling process."""
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Thread

from fastapi import FastAPI, HTTPException, Response
from src.agent import Agent

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="NVDA Market Intelligence", version="0.3.0")
agent: Agent | None = None


@app.on_event("startup")
def startup() -> None:
    global agent
    config = dict(os.environ)
    if not (ROOT / "artifacts" / "model.json").exists() and (ROOT / "data" / "raw" / "nvda.csv").exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "train.py")], check=True, cwd=ROOT)
    agent = Agent(ROOT, config)
    if agent.mode == "replay":
        Thread(target=agent.run, name="nvda-replay-poller", daemon=True).start()


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "roll_no": os.getenv("ROLL_NO", "23i-0572")}


@app.get("/ready")
def ready(response: Response) -> dict:
    available = agent is not None and agent.model is not None
    if not available:
        response.status_code = 503
    return {"ready": available, "model_version": agent.manifest.get("model_version") if agent else None}


@app.get("/prediction/latest")
def latest() -> dict:
    result = agent.latest() if agent else None
    if result is None:
        raise HTTPException(404, "No prediction attempted")
    return result


@app.get("/agent/status")
def status() -> dict:
    return agent.status() if agent else {"roll_no": os.getenv("ROLL_NO", "23i-0572"),
                                        "last_event_id": None, "state": "STARTING", "last_action": None,
                                        "model_version": None, "drift_detected": False, "last_receipt_id": None}


@app.get("/metrics", response_class=Response)
def metrics() -> Response:
    if not agent:
        return Response("", media_type="text/plain")
    rows = agent.db.execute("SELECT payload,receipt FROM events").fetchall()
    counts = {"PREDICTED": 0, "ABSTAINED": 0}
    for payload, receipt in rows:
        if receipt:
            counts[json.loads(payload)["status"]] += 1
    lines = [
        f'nvda_predictions_total{{status="{key}"}} {value}' for key, value in counts.items()
    ] + [
        f"nvda_data_validation_failures_total {agent.failures}",
        f"nvda_drift_detected {int(agent.drift)}",
        *(f'nvda_model_retrains_total{{outcome="{key}"}} {value}' for key, value in agent.retrains.items()),
        f"nvda_submission_failures_total {agent.submission_failures}",
    ]
    for threshold in (.5, 1, 2, 5, 10, float("inf")):
        label = "+Inf" if threshold == float("inf") else str(threshold)
        lines.append(f'nvda_prediction_latency_seconds_bucket{{le="{label}"}} {sum(v <= threshold for v in agent.latencies)}')
    lines.extend((f"nvda_prediction_latency_seconds_sum {sum(agent.latencies)}",
                  f"nvda_prediction_latency_seconds_count {len(agent.latencies)}"))
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@app.post("/alerts/test")
def test_alert() -> dict:
    """Send a deliberate test alert to the configured Slack incoming webhook."""
    import urllib.request
    webhook = os.getenv("SLACK_WEBHOOK_URL")
    if not webhook:
        raise HTTPException(503, "SLACK_WEBHOOK_URL is not configured")
    body = json.dumps({"text": "Stage 4 test alert: NVDA MLOps service is reachable."}).encode()
    request = urllib.request.Request(webhook, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as result:
            if result.status != 200:
                raise HTTPException(502, "Slack webhook rejected test alert")
    except Exception as exc:
        raise HTTPException(502, f"Slack delivery failed: {exc}") from exc
    return {"sent": True}

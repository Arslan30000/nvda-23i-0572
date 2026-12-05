"""Durable offline/replay policy. Never contacts the central API in offline mode."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread

from src.nvda_ml import FIELDS, WARMUP, canonical_sha256, feature_at, labeled_rows, metrics, predict, split, train


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_snapshot(raw: list, as_of: str) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("Empty bars")
    bars = []
    previous = ""
    for row in raw:
        if not isinstance(row, dict) or set(row) != set(FIELDS):
            raise ValueError("Invalid bar fields")
        from datetime import date
        day = row["date"]
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day or day <= previous:
            raise ValueError("Invalid, duplicate or unordered date")
        values = {k: row[k] for k in FIELDS[1:5]}
        if any(isinstance(v, bool) or not isinstance(v, (float, int)) or
               not math.isfinite(v) or v <= 0 for v in values.values()):
            raise ValueError("Invalid price")
        if values["low"] > values["high"] or any(not values["low"] <= values[k] <= values["high"] for k in ("open", "close")):
            raise ValueError("Invalid OHLC bounds")
        if isinstance(row["volume"], bool) or not isinstance(row["volume"], int) or row["volume"] < 0:
            raise ValueError("Invalid volume")
        bars.append(row)
        previous = day
    if previous != as_of:
        raise ValueError("Snapshot latest date disagrees with session")
    return bars


class Agent:
    def __init__(self, root: Path, config: dict):
        self.root, self.config = root, config
        self.mode = config.get("DATA_MODE", "offline")
        if self.mode not in ("offline", "replay"):
            raise ValueError("DATA_MODE must be offline or replay")
        if self.mode == "replay" and any(not config.get(k) for k in ("MARKET_API_URL", "MARKET_API_TOKEN", "SESSION_ID")):
            raise ValueError("Replay requires MARKET_API_URL, MARKET_API_TOKEN and SESSION_ID")
        self.evidence = Path(config.get("EVIDENCE_PATH", str(root / "evidence")))
        self.evidence.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.evidence / "events.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS events (session TEXT, event TEXT, payload TEXT NOT NULL, receipt TEXT, attempts INTEGER DEFAULT 0, terminal INTEGER DEFAULT 0, PRIMARY KEY(session,event))")
        self.db.execute("CREATE TABLE IF NOT EXISTS evidence (id TEXT PRIMARY KEY, payload TEXT NOT NULL, receipt TEXT)")
        self.db.commit()
        self.model_path = root / "artifacts" / "model.json"
        self.manifest_path = root / "evidence" / "model_manifest.json"
        self.model = json.loads(self.model_path.read_text()) if self.model_path.exists() else None
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else {}
        self.state = "WAITING"
        self.last_action = None
        self.last_event_id = None
        self.drift = False
        self.failures = 0
        self.submission_failures = 0
        self.retrains = {"promoted": 0, "rejected": 0, "failed": 0}
        self.poll_interval = max(1, int(config.get("POLL_SECONDS", "5")))
        self.latencies: list[float] = []
        self.pending_retrain: tuple[list[dict], str] | None = None
        self.retraining = False

    def log(self, action: str, outcome: str, event: str | None, details: dict | None = None) -> None:
        self.last_action = action
        entry = {"timestamp_utc": utc_now(), "roll_no": self.config.get("ROLL_NO", "23i-0572"),
                 "session_id": self.config.get("SESSION_ID") or "offline", "event_id": event,
                 "action": action, "outcome": outcome, "model_version": self.manifest.get("model_version"),
                 "details": details or {}}
        with (self.evidence / "agent_events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, allow_nan=False) + "\n")
        if self.mode == "replay" and action in {"VALIDATE", "DRIFT_CHECK", "RETRAIN_REQUESTED", "TRAIN", "QUALITY_CHECK", "PROMOTE", "REJECT", "ERROR", "ABSTAIN"}:
            central = {"schema_version": "1.0", **entry, "evidence_id": uuid.uuid4().hex}
            self.db.execute("INSERT INTO evidence(id,payload) VALUES(?,?)",
                            (central["evidence_id"], json.dumps(central, allow_nan=False)))
            self.db.commit()

    def request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        url = self.config["MARKET_API_URL"].rstrip("/") + path
        data = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + self.config["MARKET_API_TOKEN"],
            "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                body = json.load(exc)
            except (ValueError, TypeError):
                body = {"error_code": "HTTP_ERROR", "message": str(exc)}
            return exc.code, body

    def _record_attempt(self, payload: dict, status: int | None, receipt: dict | None, error: str | None, attempt: int) -> None:
        entry = {"timestamp_utc": utc_now(), "roll_no": payload["roll_no"], "session_id": payload["session_id"],
                 "event_id": payload["event_id"], "attempt_no": attempt,
                 "payload": payload, "http_status": status, "receipt": receipt, "error": error}
        with (self.evidence / "predictions.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, allow_nan=False) + "\n")

    def flush_evidence(self) -> None:
        if self.mode != "replay":
            return
        for evidence_id, serialized in self.db.execute("SELECT id,payload FROM evidence WHERE receipt IS NULL LIMIT 20").fetchall():
            payload = json.loads(serialized)
            try:
                status, response = self.request("POST", "/v1/agent-events", payload)
                error = None if status in (200, 201) else response.get("error_code")
            except (OSError, ValueError) as exc:
                status, response, error = None, None, str(exc)
            receipt = response if status in (200, 201) and response and response.get("status") == "ACCEPTED" else None
            with (self.evidence / "agent_receipts.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"payload": payload, "http_status": status, "receipt": receipt,
                                         "timestamp_utc": utc_now(), "error": error}, allow_nan=False) + "\n")
            if receipt:
                self.db.execute("UPDATE evidence SET receipt=? WHERE id=?", (json.dumps(receipt), evidence_id))
                self.db.commit()
            elif status in (401, 403, 409, 413, 422):
                break

    def _drift_stat(self, bars: list[dict]) -> float:
        if len(bars) < 81:
            return 0.0
        returns = [abs(bars[i]["close"] / bars[i - 1]["close"] - 1) for i in range(1, len(bars))]
        recent = sum(returns[-20:]) / 20
        reference = sum(returns[-80:-20]) / 60
        return recent / max(reference, 1e-6)

    def _performance_stat(self, bars: list[dict]) -> tuple[int, float]:
        by_date = {b["date"]: b["close"] for b in bars}
        losses = []
        for (serialized,) in self.db.execute("SELECT payload FROM events ORDER BY rowid DESC LIMIT 40"):
            previous = json.loads(serialized)
            if previous["status"] != "PREDICTED" or previous["as_of"] not in by_date or previous["target_date"] not in by_date:
                continue
            actual = int(by_date[previous["target_date"]] > by_date[previous["as_of"]])
            losses.append((previous["probability_up"] - actual) ** 2)
            if len(losses) == 20:
                break
        return len(losses), sum(losses) / len(losses) if losses else 0.0

    def _retrain(self, bars: list[dict], event: str) -> None:
        try:
            self.log("TRAIN", "STARTED", event, {"labeled_rows": len(labeled_rows(bars))})
            training, validation, _ = split(labeled_rows(bars))
            candidate = train(training, penalty=1.0)
            score = metrics(validation, [predict(candidate, r["x"]) for r in validation])
            baseline_p = (sum(r["y"] for r in training) + .5) / (len(training) + 1)
            baseline = metrics(validation, [baseline_p] * len(validation))
            incumbent = metrics(validation, [predict(self.model, r["x"]) for r in validation]) if self.model else baseline
            accepted = score["brier"] <= baseline["brier"] + .002 and score["brier"] <= incumbent["brier"] + .002
            self.log("QUALITY_CHECK", "PASS" if accepted else "FAIL", event,
                     {"candidate_brier": score["brier"], "baseline_brier": baseline["brier"],
                      "incumbent_brier": incumbent["brier"], "tolerance": .002})
            if not accepted:
                self.retrains["rejected"] += 1
                self.log("REJECT", "INCUMBENT_RETAINED", event)
                return
            candidate = train(labeled_rows(bars), penalty=1.0)
            serialized = (json.dumps(candidate, sort_keys=True, separators=(",", ":")) + "\n").encode()
            digest = hashlib.sha256(serialized).hexdigest()
            temp = self.model_path.with_suffix(".tmp")
            temp.parent.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(serialized)
            temp.replace(self.model_path)
            previous = self.manifest.get("model_version")
            self.model = candidate
            self.manifest = {"model_version": "nvda-logistic-" + digest[:12], "model_sha256": digest,
                             "trained_through": candidate["trained_through"], "validation_metrics": score}
            self.manifest_path.write_text(json.dumps(self.manifest, indent=2) + "\n")
            self.retrains["promoted"] += 1
            self.log("PROMOTE", "SERVING", event, {"old": previous, "new": self.manifest["model_version"]})
        except (ValueError, OSError) as exc:
            self.retrains["failed"] += 1
            self.log("ERROR", "RETRAIN_FAILED", event, {"reason": str(exc)})

    def process(self, session: dict, snapshot: dict) -> dict:
        event = session["event_id"]
        self.last_event_id = event
        if any(snapshot.get(k) != session.get(k) for k in ("session_id", "event_id", "as_of")):
            raise ValueError("Event identity changed between session and bars")
        existing = self.db.execute("SELECT payload,receipt FROM events WHERE session=? AND event=?",
                                   (session["session_id"], event)).fetchone()
        if existing:
            return json.loads(existing[0])
        raw = snapshot["bars"]
        try:
            digest = canonical_sha256(sorted(raw, key=lambda row: row["date"]))
        except (ValueError, TypeError, KeyError):
            digest = None
        reason = None
        bars = []
        try:
            bars = validate_snapshot(raw, session["as_of"])
            if len(bars) < WARMUP + 1:
                reason = "INSUFFICIENT_DATA"
        except (ValueError, TypeError) as exc:
            self.failures += 1
            reason = "INVALID_DATA"
            self.log("VALIDATE", "FAILED", event, {"reason": str(exc)})
        self.log("VALIDATE", "OK" if not reason else reason, event)
        snapshot_path = self.evidence / "snapshots"
        snapshot_path.mkdir(exist_ok=True)
        (snapshot_path / (hashlib.sha256((session["session_id"] + event).encode()).hexdigest() + ".json")).write_text(
            json.dumps(snapshot, sort_keys=True) + "\n", encoding="utf-8")
        stat = self._drift_stat(bars) if bars else 0.0
        n_outcomes, performance_brier = self._performance_stat(bars) if bars else (0, 0.0)
        self.drift = bool(bars and (stat > 2.0 or stat < .5 or (n_outcomes >= 20 and performance_brier > .35)))
        self.log("DRIFT_CHECK", "DETECTED" if self.drift else "NORMAL", event,
                 {"volatility_ratio": stat, "threshold_upper": 2.0, "threshold_lower": .5,
                  "outcome_count": n_outcomes, "outcome_brier": performance_brier,
                  "outcome_brier_threshold": .35, "window": 20})
        if self.drift:
            self.log("RETRAIN_REQUESTED", "DATA_DRIFT", event, {"data_sha256": digest})
            if not self.retraining:
                self.pending_retrain = (bars, event)
        if not self.model and not reason:
            reason = "MODEL_UNAVAILABLE"
        probability = predict(self.model, feature_at(bars, len(bars) - 1)) if not reason else None
        payload = {"schema_version": "1.0", "roll_no": self.config.get("ROLL_NO", "23i-0572"),
                   "session_id": session["session_id"], "event_id": event, "symbol": "NVDA",
                   "as_of": session["as_of"], "target_date": session["next_session"],
                   "status": "ABSTAINED" if reason else "PREDICTED",
                   "direction": None if reason else ("UP" if probability > .5 else "DOWN"),
                   "probability_up": probability, "model_version": self.manifest.get("model_version"),
                   "model_sha256": self.manifest.get("model_sha256"),
                   "trained_through": self.manifest.get("trained_through"),
                   "data_sha256": digest, "drift_detected": self.drift, "reason_code": reason or "OK"}
        self.db.execute("INSERT INTO events(session,event,payload) VALUES(?,?,?)",
                        (session["session_id"], event, json.dumps(payload, allow_nan=False)))
        self.db.commit()
        self.log("ABSTAIN" if reason else "PREDICT", reason or "OK", event)
        return payload

    def poll_once(self) -> None:
        if self.mode != "replay":
            return
        status, session = self.request("GET", "/v1/session")
        if status != 200 or session.get("session_id") != self.config["SESSION_ID"] or session.get("symbol") != "NVDA" or session.get("mode") != "REPLAY":
            self.log("ERROR", "SESSION_ERROR", None, {"http_status": status})
            return
        self.state = session["phase"]
        self.poll_interval = max(1, int(session.get("poll_seconds") or self.config.get("POLL_SECONDS", "5")))
        if self.state != "OPEN":
            self.flush_evidence()
            return
        event = session["event_id"]
        status, snapshot = self.request("GET", "/v1/bars?limit=" + str(self.config.get("BARS_LIMIT", "750")))
        if status != 200:
            self.log("ERROR", "BARS_ERROR", event, {"http_status": status})
            return
        try:
            payload = self.process(session, snapshot)
        except (ValueError, KeyError) as exc:
            self.log("ERROR", "EVENT_CHANGED", event, {"reason": str(exc)})
            return
        record = self.db.execute("SELECT receipt,attempts,terminal FROM events WHERE session=? AND event=?",
                                 (session["session_id"], event)).fetchone()
        if record[0] or record[2]:
            self.flush_evidence()
            return
        deadline = datetime.fromisoformat(session["deadline_utc"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) >= deadline:
            self.log("ERROR", "DEADLINE_PASSED", event)
            self.flush_evidence()
            return
        attempt = record[1] + 1
        self.db.execute("UPDATE events SET attempts=? WHERE session=? AND event=?",
                        (attempt, session["session_id"], event))
        self.db.commit()
        started = time.monotonic()
        try:
            status, result = self.request("POST", "/v1/predictions", payload)
            error = None if status in (200, 201) else result.get("error_code", "HTTP_ERROR")
        except (OSError, ValueError) as exc:
            status, result, error = None, None, str(exc)
        receipt = result if status in (200, 201) and result and result.get("status") == "ACCEPTED" else None
        self._record_attempt(payload, status, receipt, error, attempt)
        self.latencies.append(time.monotonic() - started)
        if receipt:
            self.db.execute("UPDATE events SET receipt=? WHERE session=? AND event=?",
                            (json.dumps(receipt), session["session_id"], event))
            self.db.commit()
            self.log("SUBMIT", "ACCEPTED", event, {"receipt_id": receipt["receipt_id"]})
        else:
            self.submission_failures += 1
            self.log("SUBMIT", "FAILED", event, {"http_status": status, "error": error})
            if status in (401, 403, 409, 422):
                self.db.execute("UPDATE events SET terminal=1 WHERE session=? AND event=?", (session["session_id"], event))
                self.db.commit()
        self.flush_evidence()
        if self.pending_retrain and not self.retraining:
            bars_to_train, trigger = self.pending_retrain
            self.pending_retrain = None
            self.retraining = True
            def train_background() -> None:
                try:
                    self._retrain(bars_to_train, trigger)
                finally:
                    self.retraining = False
            Thread(target=train_background, daemon=True).start()

    def run(self) -> None:
        while True:
            try:
                self.poll_once()
            except Exception as exc:
                self.log("ERROR", "POLL_FAILED", self.last_event_id, {"reason": str(exc)})
            time.sleep(self.poll_interval)

    def latest(self) -> dict | None:
        row = self.db.execute("SELECT payload FROM events ORDER BY rowid DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    def status(self) -> dict:
        row = self.db.execute("SELECT receipt FROM events ORDER BY rowid DESC LIMIT 1").fetchone()
        receipt = json.loads(row[0]) if row and row[0] else None
        return {"roll_no": self.config.get("ROLL_NO", "23i-0572"), "last_event_id": self.last_event_id,
                "state": self.state, "last_action": self.last_action,
                "model_version": self.manifest.get("model_version"), "drift_detected": self.drift,
                "last_receipt_id": receipt.get("receipt_id") if receipt else None}

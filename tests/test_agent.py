import json
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path
from datetime import date, timedelta

from src.agent import Agent


def bars(count=100):
    start = date(2020, 1, 1)
    return [{"date": (start + timedelta(days=i)).isoformat(), "open": 10.0,
             "high": 11.0, "low": 9.0, "close": 10.0 + (i % 3) * .1,
             "volume": 1000} for i in range(count)]


class AgentContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "artifacts").mkdir()
        (self.root / "evidence").mkdir()
        model = {"intercept": 0., "weights": [0.] * 6, "means": [0.] * 6, "scales": [1.] * 6}
        (self.root / "artifacts" / "model.json").write_text(json.dumps(model))
        (self.root / "evidence" / "model_manifest.json").write_text(json.dumps({
            "model_version": "test-v1", "model_sha256": "a" * 64, "trained_through": "2019-12-31"}))
        self.agent = Agent(self.root, {"DATA_MODE": "offline", "EVIDENCE_PATH": str(self.root / "evidence")})

    def tearDown(self):
        self.agent.db.close()
        self.temp.cleanup()

    def test_duplicate_event_persists_exact_payload_across_restart(self):
        observed = bars()
        session = {"session_id": "s1", "event_id": "e1", "as_of": observed[-1]["date"],
                   "next_session": "2020-04-15"}
        snapshot = {"session_id": "s1", "event_id": "e1", "as_of": session["as_of"], "bars": observed}
        first = self.agent.process(session, snapshot)
        self.assertEqual(first["status"], "PREDICTED")
        self.agent.db.close()
        restarted = Agent(self.root, {"DATA_MODE": "offline", "EVIDENCE_PATH": str(self.root / "evidence")})
        try:
            self.assertEqual(first, restarted.process(session, snapshot))
            self.assertEqual(restarted.db.execute("SELECT count(*) FROM events").fetchone()[0], 1)
        finally:
            restarted.db.close()

    def test_invalid_snapshot_abstains_and_does_not_predict(self):
        observed = bars()
        observed[-1]["volume"] = -1
        session = {"session_id": "s1", "event_id": "e2", "as_of": observed[-1]["date"],
                   "next_session": "2020-04-15"}
        payload = self.agent.process(session, {"session_id": "s1", "event_id": "e2",
                                               "as_of": session["as_of"], "bars": observed})
        self.assertEqual((payload["status"], payload["reason_code"], payload["probability_up"]),
                         ("ABSTAINED", "INVALID_DATA", None))

    def test_mismatched_event_not_persisted(self):
        with self.assertRaisesRegex(ValueError, "identity"):
            self.agent.process({"session_id": "s1", "event_id": "e1", "as_of": "2020-01-01"},
                               {"session_id": "s1", "event_id": "e2", "as_of": "2020-01-01", "bars": bars()})
        self.assertEqual(self.agent.db.execute("SELECT count(*) FROM events").fetchone()[0], 0)

    def test_transient_timeout_retries_identical_envelope_then_stores_receipt(self):
        observed = bars()
        event = {"session_id": "s1", "event_id": "e3", "symbol": "NVDA", "mode": "REPLAY",
                 "phase": "OPEN", "as_of": observed[-1]["date"], "next_session": "2020-04-15",
                 "deadline_utc": "2099-01-01T00:00:00Z", "poll_seconds": 1}
        snapshot = {"session_id": "s1", "event_id": "e3", "as_of": event["as_of"], "bars": observed}
        submitted = []
        def fake_request(method, path, payload=None):
            if path == "/v1/session":
                return 200, event
            if path.startswith("/v1/bars"):
                return 200, snapshot
            if path == "/v1/predictions":
                submitted.append(payload)
                if len(submitted) == 1:
                    raise OSError("simulated lost response")
                return 201, {"status": "ACCEPTED", "receipt_id": "receipt-1"}
            return 201, {"status": "ACCEPTED", "receipt_id": "evidence-1"}
        self.agent.mode = "replay"
        self.agent.config.update({"SESSION_ID": "s1", "MARKET_API_URL": "http://local.invalid",
                                  "MARKET_API_TOKEN": "test-token"})
        self.agent.request = fake_request
        self.agent.poll_once()
        self.agent.poll_once()
        self.assertEqual(submitted[0], submitted[1])
        self.assertEqual(self.agent.status()["last_receipt_id"], "receipt-1")
        self.assertEqual(self.agent.db.execute("SELECT attempts FROM events").fetchone()[0], 2)

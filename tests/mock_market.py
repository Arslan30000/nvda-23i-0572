"""Development-only local contract mock; no connection to instructor services."""
import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    records = {}
    evidence = {}
    event_id = "mock-event-001"
    session_id = "local-session"
    invalid = False

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        with (ROOT / "data" / "raw" / "nvda.csv").open(newline="") as handle:
            all_rows = list(csv.DictReader(handle))
            rows = all_rows[900:1000]
        as_of = rows[-1]["date"]
        if self.path == "/v1/session":
            self.reply(200, {"session_id": self.session_id, "symbol": "NVDA", "mode": "REPLAY",
                             "phase": "OPEN", "event_id": self.event_id, "as_of": as_of,
                             "next_session": all_rows[1000]["date"], "poll_seconds": 2,
                             "deadline_utc": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()})
        elif self.path.startswith("/v1/bars"):
            bars = [{"date": row["date"], **{k: float(row[k]) for k in ("open", "high", "low", "close")},
                     "volume": int(row["volume"])} for row in rows]
            if self.invalid:
                bars[-1]["volume"] = -1
            self.reply(200, {"session_id": self.session_id, "event_id": self.event_id,
                             "as_of": as_of, "bars": bars})
        else:
            self.reply(404, {"error_code": "NOT_FOUND"})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer local-test-token":
            self.reply(401, {"error_code": "UNAUTHORIZED"})
            return
        if self.path == "/v1/predictions":
            store, key = self.records, (payload["session_id"], payload["event_id"])
        elif self.path == "/v1/agent-events":
            store, key = self.evidence, payload["evidence_id"]
        else:
            self.reply(404, {"error_code": "NOT_FOUND"})
            return
        if key in store:
            previous, receipt = store[key]
            if previous != payload:
                self.reply(409, {"error_code": "CONFLICT"})
            else:
                self.reply(200, receipt)
            return
        receipt = {"receipt_id": "local-" + str(len(store) + 1), "status": "ACCEPTED",
                   "accepted_at": datetime.now(timezone.utc).isoformat()}
        store[key] = (payload, receipt)
        self.reply(201, receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--invalid", action="store_true")
    parser.add_argument("--event-id", default="mock-event-001")
    args = parser.parse_args()
    Handler.invalid, Handler.event_id = args.invalid, args.event_id
    print("Local mock on http://127.0.0.1:9000; Ctrl+C to stop", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 9000), Handler).serve_forever()

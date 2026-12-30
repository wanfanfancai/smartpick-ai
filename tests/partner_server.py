"""Loopback-only synthetic partner. Start in a separate process for contract tests."""

import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

OBSERVED = int(time.time())
EVENTS = {}
POSTS = []
failure = "healthy"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def allowed(self):
        if self.headers.get("Authorization") != "Bearer synthetic" or not self.path.startswith(
            "/v1/acme/north/"
        ):
            self.reply({}, 401)
        elif failure == "offline":
            self.reply({}, 503)
        else:
            return True

    def do_GET(self):
        global failure
        if self.path.startswith("/simulate/"):
            failure = self.path.split("/")[-1]
            return self.reply(dict(posts=POSTS, events=EVENTS))
        if not self.allowed():
            return
        if self.path.endswith("/offers"):
            return self.reply(
                dict(
                    tenant="acme",
                    branch="north",
                    event_id="feed1",
                    revision=1,
                    observed=OBSERVED,
                    currency="CNY",
                    products=[
                        dict(sku=f"x{i}", base_fen=650000 + i * 100, discount_fen=10000, stock=5)
                        for i in reversed(range(6))
                    ],
                )
            )
        visit, seq, key = self.path.split("/")[-3:]
        self.reply(
            dict(
                tenant="acme",
                branch="north",
                visit=visit,
                seq=int(seq),
                event_id=key,
                result="applied" if key in EVENTS else "absent",
            )
        )

    def do_POST(self):
        global failure
        if not self.allowed():
            return
        event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        key = event["event_id"]
        if self.headers.get("Idempotency-Key") != key or EVENTS.get(key, event) != event:
            return self.reply({}, 409)
        POSTS.append(key)
        EVENTS[key] = event
        if failure == "drop":
            failure = "healthy"
            self.close_connection = True
            return
        receipt = {k: event[k] for k in ("event_id", "tenant", "branch", "visit", "seq")}
        if failure == "mismatch":
            receipt["branch"] = "south"
        self.reply(dict(**receipt, result="applied"))


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        print(server.server_port, flush=True)
        server.serve_forever()

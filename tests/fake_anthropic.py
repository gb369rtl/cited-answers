"""A fake Anthropic API for tests: canned replies, no network, no cost.

The key decides what it does, so a test can drive each case:
- `...invalid...`: 401 authentication_error on everything
- `...ratelimited...`: 429 rate_limit_error on everything
- `...nocredit...`: the model list works, a message gets 400 "Your credit balance is too low ..."
- `...overloaded...`: the model list works, a message gets 529 overloaded_error
- `...reject...`: the support judge says no
- anything else: the model list, and answers that quote the first sentence of the first passage

Every request is recorded (method, path, headers, body), so a test can check where the key went.

    python tests/fake_anthropic.py --port 8069      # for a manual check against the container
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CREDIT = "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits."


def error(kind: str, message: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": message}}


def answer_for(prompt: str) -> dict:
    """Quote the first sentence of the first passage, as a model following the answer contract would."""
    m = re.search(r"^P1 \(.*\)(?: \[[^\]\n]*\])?:\n(.+)$", prompt, re.MULTILINE)
    if not m:
        return {"answerable": False, "sentences": []}
    first = re.split(r"(?<=[.!?])\s", m.group(1).strip(), maxsplit=1)[0]
    return {"answerable": True, "sentences": [{"text": first, "quote": first, "passage": "P1"}]}


class Fake:
    def __init__(self, port: int = 0, host: str = "127.0.0.1"):
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def reply(self, status: int, body: dict, extra: dict | None = None) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.send_header("request-id", "req_fake")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def key(self) -> str:
                h = {k.lower(): v for k, v in self.headers.items()}
                return h.get("x-api-key") or h.get("authorization", "").removeprefix("Bearer ")

            def record(self, body: bytes = b"") -> str:
                fake.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers.items()),
                                      "body": body.decode("utf-8", "replace")})
                return self.key()

            def do_GET(self):
                key = self.record()
                if not self.path.startswith("/v1/models"):
                    return self.reply(404, error("not_found_error", "not found"))
                if "invalid" in key:
                    return self.reply(401, error("authentication_error", "invalid x-api-key"))
                if "ratelimited" in key:
                    return self.reply(429, error("rate_limit_error", "rate limited"), {"retry-after": "0"})
                self.reply(200, {"data": [{"type": "model", "id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5",
                                           "created_at": "2026-10-01T00:00:00Z"}], "has_more": False,
                                 "first_id": "claude-haiku-5-5", "last_id": "claude-haiku-5-5"})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                key = self.record(raw)
                if not self.path.startswith("/v1/messages"):
                    return self.reply(404, error("not_found_error", "not found"))
                if "invalid" in key:
                    return self.reply(401, error("authentication_error", "invalid x-api-key"))
                if "ratelimited" in key:
                    return self.reply(429, error("rate_limit_error", "rate limited"), {"retry-after": "0"})
                if "nocredit" in key:
                    return self.reply(400, error("invalid_request_error", CREDIT))
                if "overloaded" in key:
                    return self.reply(529, error("overloaded_error", "Overloaded"), {"retry-after": "0"})
                body = json.loads(raw)
                system = "".join(b.get("text", "") for b in body.get("system", [])) if isinstance(body.get("system"), list) else str(body.get("system", ""))
                prompt = "".join(m["content"] if isinstance(m["content"], str) else "" for m in body["messages"])
                if system.startswith("You check one citation"):
                    text = json.dumps({"supported": "reject" not in key})
                else:
                    text = json.dumps(answer_for(prompt))
                self.reply(200, {"id": "msg_fake", "type": "message", "role": "assistant", "model": body["model"],
                                 "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
                                 "usage": {"input_tokens": (len(system) + len(prompt)) // 4, "output_tokens": 120,
                                           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}})

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.url = f"http://{host}:{self.server.server_address[1]}"

    def start(self) -> Fake:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8069)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    f = Fake(a.port, a.host)
    print(f"fake Anthropic API on {f.url}", flush=True)
    f.server.serve_forever()

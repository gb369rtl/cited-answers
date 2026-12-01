"""A fake OpenAI-compatible server (the API that Ollama, LM Studio, llama.cpp and vLLM serve) for tests of the
`local:` provider: GET /v1/models and POST /v1/chat/completions, answering by the answer contract (the first sentence of
the first passage) and the support check (yes), as fake_anthropic.py does. No key, no network, no model."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fake_anthropic import answer_for

MODELS = ("qwen3:8b", "llama3.2:latest")


class Fake:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.requests.append({"path": self.path})
                if self.path != "/v1/models":
                    return self.send(404, {"error": {"message": "not found"}})
                self.send(200, {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "library"} for m in MODELS]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "body": body})
                if body["model"] not in MODELS and f'{body["model"]}:latest' not in MODELS:  # Ollama's alias, as Ollama allows
                    return self.send(404, {"error": {"message": f'model "{body["model"]}" not found, try pulling it first'}})
                system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
                prompt = "".join(m["content"] for m in body["messages"] if m["role"] == "user")
                text = json.dumps({"supported": True} if system.startswith("You check one citation") else answer_for(prompt))
                self.send(200, {"id": "chatcmpl-fake", "object": "chat.completion", "created": 0, "model": body["model"],
                                "choices": [{"index": 0, "finish_reason": "stop",
                                             "message": {"role": "assistant", "content": text}}],
                                "usage": {"prompt_tokens": len(prompt) // 4, "completion_tokens": 60, "total_tokens": 0}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def start(self) -> Fake:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

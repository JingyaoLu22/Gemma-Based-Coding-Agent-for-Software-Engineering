"""Local OpenAI-compatible proxy that lets the SWE harness talk to hosted Gemma.

The harness builds requests for its own vLLM server. This proxy renames the
competition model, drops the vLLM-only fields the hosted endpoint rejects, and
retries while the hosted model is overloaded.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
HOSTED_MODEL = "gemma-4-31b-it"
VLLM_ONLY_FIELDS = ("chat_template_kwargs", "thinking_token_budget", "top_k")
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS_SECONDS = (2, 4, 8, 16, 30, 30)
REQUEST_TIMEOUT_SECONDS = 180


def forward(payload: dict, api_key: str) -> tuple[int, bytes]:
    payload = {key: value for key, value in payload.items() if key not in VLLM_ONLY_FIELDS}
    payload["model"] = HOSTED_MODEL
    request = urllib.request.Request(
        UPSTREAM_URL,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    for delay in (*RETRY_DELAYS_SECONDS, None):
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, error.read()
        except (urllib.error.URLError, TimeoutError) as error:
            status, body = 504, json.dumps({"error": {"message": str(error)}}).encode()
        if status not in RETRY_STATUSES or delay is None:
            return status, body
        time.sleep(delay)
    raise AssertionError("unreachable")


class Handler(BaseHTTPRequestHandler):
    api_key = ""

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status, body = forward(payload, self.api_key)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    Handler.api_key = os.environ["GEMINI_API_KEY"]
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

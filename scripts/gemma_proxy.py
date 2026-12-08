"""Local OpenAI-compatible proxy that lets the SWE harness talk to hosted Gemma.

The harness builds requests for its own vLLM server. This proxy renames the
competition model, drops the vLLM-only fields the hosted endpoint rejects, and
retries while the hosted model is overloaded.

Several runs can share one proxy: with --tpm it paces all of them within one per-minute token
quota, and with --log-dir a run that uses the base URL http://HOST:PORT/runs/<agent>/<task>/v1
has its calls logged to <log-dir>/<agent>/<task>/calls.jsonl.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import threading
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
PATIENT_RETRY_SECONDS = 15
MAX_QUOTA_REJECTIONS = 4


class Pacer:
    """Keeps the input tokens sent in any 60 seconds within a per-minute quota, first come first served.

    Runs that share a proxy share its quota. Unpaced, they all retry when the quota renews, most are
    rejected again, and after MAX_QUOTA_REJECTIONS a request that would fit is given up as too large.
    A request's size is estimated from its bytes until the reply gives the real token count.
    """

    def __init__(self, tokens_per_minute: int) -> None:
        self.limit = tokens_per_minute
        self.bytes_per_token = 3.0  # low at first, so early estimates err on the large side
        self.sent: list[list[float]] = []  # [time sent, tokens] of the last minute
        self.waiting: collections.deque[object] = collections.deque()
        self.cond = threading.Condition()

    def acquire(self, size: int) -> list[float]:
        ticket = object()
        with self.cond:
            tokens = min(size / self.bytes_per_token, self.limit)
            self.waiting.append(ticket)
            while True:
                now = time.monotonic()
                self.sent = [entry for entry in self.sent if now - entry[0] < 60]
                if self.waiting[0] is not ticket:
                    self.cond.wait()
                elif sum(entry[1] for entry in self.sent) + tokens <= self.limit:
                    self.waiting.popleft()
                    entry = [now, tokens]
                    self.sent.append(entry)
                    self.cond.notify_all()
                    return entry
                else:
                    self.cond.wait(60.5 - (now - self.sent[0][0]))

    def settle(self, entry: list[float], size: int, status: int, body: bytes) -> None:
        """Replaces the estimate by the real count; a rejected request used no quota."""
        tokens = 0
        if status == 200:
            try:
                tokens = json.loads(body)["usage"]["prompt_tokens"]
            except (ValueError, KeyError, TypeError):
                tokens = entry[1]
        with self.cond:
            if status == 200 and tokens:
                self.bytes_per_token = 0.8 * self.bytes_per_token + 0.2 * size / tokens
            entry[1] = tokens
            self.cond.notify_all()


PACER: Pacer | None = None


def send(request: urllib.request.Request) -> tuple[int, bytes]:
    if PACER is None:
        return post(request)
    size = len(request.data or b"")
    entry = PACER.acquire(size)
    status, body = post(request)
    PACER.settle(entry, size, status, body)
    return status, body


def post(request: urllib.request.Request) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return 504, json.dumps({"error": {"message": str(error)}}).encode()


def forward(payload: dict, api_key: str, max_wait: float = 0) -> tuple[int, bytes]:
    payload = {key: value for key, value in payload.items() if key not in VLLM_ONLY_FIELDS}
    payload["model"] = HOSTED_MODEL
    request = urllib.request.Request(
        UPSTREAM_URL,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    if max_wait:
        return send_patiently(request, max_wait)
    for delay in (*RETRY_DELAYS_SECONDS, None):
        status, body = send(request)
        if status not in RETRY_STATUSES or delay is None:
            return status, body
        time.sleep(delay)
    raise AssertionError("unreachable")


def send_patiently(request: urllib.request.Request, max_wait: float) -> tuple[int, bytes]:
    """Retry for up to max_wait seconds, waiting out the per-minute quota of the free tier.

    A request that is rejected for quota several times in a row, each time after the quota was
    renewed, is larger than the quota itself. It gets status 400, which the harness does not retry.
    """
    deadline = time.monotonic() + max_wait
    quota_rejections = 0
    while True:
        status, body = send(request)
        if status not in RETRY_STATUSES or time.monotonic() > deadline:
            return status, body
        delay = PATIENT_RETRY_SECONDS
        if status == 429:
            quota_rejections += 1
            if quota_rejections >= MAX_QUOTA_REJECTIONS:
                message = "PROXY_REQUEST_EXCEEDS_QUOTA: " + body.decode(errors="replace")[:500]
                return 400, json.dumps({"error": {"message": message, "code": 400}}).encode()
            match = re.search(rb"retry in ([\d.]+)(ms|s)", body)
            delay = 60 if match is None else float(match[1]) / (1000 if match[2] == b"ms" else 1) + 2
        else:
            quota_rejections = 0
        time.sleep(delay)


class Handler(BaseHTTPRequestHandler):
    api_key = ""
    max_wait = 0.0
    log_path = None
    log_dir = None
    log_lock = threading.Lock()

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        start = time.monotonic()
        status, body = forward(payload, self.api_key, self.max_wait)
        log_path = self.log_path
        run = re.fullmatch(r"/runs/([\w-][\w.-]*)/([\w-][\w.-]*)/v1/chat/completions", self.path)
        if run and self.log_dir:
            log_path = os.path.join(self.log_dir, run[1], run[2], "calls.jsonl")
        if log_path:
            self.log_call(log_path, status, body, time.monotonic() - start)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_call(self, log_path: str, status: int, body: bytes, seconds: float) -> None:
        entry = {"time": time.time(), "status": status, "seconds": round(seconds, 1)}
        try:
            reply = json.loads(body)
            entry["usage" if status == 200 else "error"] = reply.get("usage") if status == 200 else str(reply)[:300]
        except (ValueError, AttributeError):
            entry["error"] = body[:300].decode(errors="replace")
        with self.log_lock:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            with open(log_path, "a") as log:
                log.write(json.dumps(entry) + "\n")

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--max-wait", type=float, default=0, help="keep retrying a call for this many seconds")
    parser.add_argument("--log", help="append the status, duration and token usage of every call to this file")
    parser.add_argument("--log-dir", help="log calls to /runs/<agent>/<task>/v1 under <log-dir>/<agent>/<task>/calls.jsonl")
    parser.add_argument("--tpm", type=int, default=0, help="pace all calls within this many input tokens per minute")
    args = parser.parse_args()
    global PACER
    PACER = Pacer(args.tpm) if args.tpm else None
    Handler.max_wait, Handler.log_path, Handler.log_dir = args.max_wait, args.log, args.log_dir
    Handler.api_key = os.environ["GEMINI_API_KEY"]
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

"""Local OpenAI-compatible proxy that lets the SWE harness talk to hosted Gemma.

The harness builds requests for its own vLLM server. This proxy renames the
competition model, adapts the vLLM-only fields to the hosted API, and retries
while the hosted model is overloaded. It uses OpenRouter when OPENROUTER_API_KEY
is set and the Gemini API (GEMINI_API_KEY) otherwise; --upstream overrides that.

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

VLLM_ONLY_FIELDS = ("chat_template_kwargs", "thinking_token_budget", "top_k")
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
RETRY_DELAYS_SECONDS = (2, 4, 8, 16, 30, 30)
REQUEST_TIMEOUT_SECONDS = 300
# OpenRouter has no endpoint with the competition's W4A16 QAT checkpoint. fp8 is the closest
# precision: QAT keeps the 4-bit model close to the full-precision one, while the fp4 endpoints
# quantize the full-precision model after training. One provider first, so that every baseline
# runs on the same backend; other fp8 endpoints only stand in when it fails.
OPENROUTER_PROVIDER = {"order": ["makora/fp8"], "quantizations": ["fp8"], "require_parameters": True}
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


def for_gemini(payload: dict) -> dict:
    """The Gemini API serves Gemma 4 on its free tier only and rejects the vLLM-only fields."""
    payload = {key: value for key, value in payload.items() if key not in VLLM_ONLY_FIELDS}
    payload["model"] = "gemma-4-31b-it"
    return payload


def for_openrouter(payload: dict) -> dict:
    """OpenRouter takes thinking as its reasoning field, and max_tokens for max_completion_tokens.

    Only fp8 providers that support every field get the request, so tools, top_k and the thinking
    budget are never dropped silently. The reply includes the cost of the call.
    """
    payload = dict(payload)
    thinking = (payload.pop("chat_template_kwargs", None) or {}).get("enable_thinking")
    budget = payload.pop("thinking_token_budget", None)
    if thinking is not None:
        payload["reasoning"] = {"max_tokens": int(budget)} if thinking and budget else {"enabled": bool(thinking)}
    if "max_completion_tokens" in payload:
        payload["max_tokens"] = payload.pop("max_completion_tokens")
    if "top_k" in payload:
        payload["top_k"] = int(payload["top_k"])
    payload.update(model="google/gemma-4-31b-it", provider=OPENROUTER_PROVIDER, usage={"include": True})
    return payload


LOST_CALL_ATTEMPTS = 5
UPSTREAMS = {
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY", for_openrouter),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY", for_gemini),
}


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
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return 504, json.dumps({"error": {"message": str(error)}}).encode()
    try:
        failed = status == 200 and "choices" not in json.loads(body)
    except (ValueError, TypeError):
        failed = True
    return (502 if failed else status), body


def forward(payload: dict, upstream: str, api_key: str, max_wait: float = 0, provider: dict | None = None) -> tuple[int, bytes]:
    url, _, adapt = UPSTREAMS[upstream]
    adapted = adapt(payload)
    if provider and "provider" in adapted:
        adapted["provider"] = adapted["provider"] | provider
    request = urllib.request.Request(
        url,
        data=json.dumps(adapted).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    if max_wait:
        return send_patiently(request, max_wait, quota_limited=upstream == "gemini")
    for delay in (*RETRY_DELAYS_SECONDS, None):
        status, body = send(request)
        if status not in RETRY_STATUSES or delay is None:
            return status, body
        time.sleep(delay)
    raise AssertionError("unreachable")


def send_patiently(request: urllib.request.Request, max_wait: float, quota_limited: bool) -> tuple[int, bytes]:
    """Retry for up to max_wait seconds, waiting out the per-minute quota of the Gemini free tier.

    With quota_limited, a request that is rejected for quota several times in a row, each time
    after the quota was renewed, is larger than the quota itself. It gets status 400, which the
    harness does not retry.
    """
    deadline = time.monotonic() + max_wait
    quota_rejections = 0
    while True:
        status, body = send(request)
        if status not in RETRY_STATUSES or time.monotonic() > deadline:
            return status, body
        delay = PATIENT_RETRY_SECONDS
        if status == 429 and quota_limited:
            quota_rejections += 1
            if quota_rejections >= MAX_QUOTA_REJECTIONS:
                message = "PROXY_REQUEST_EXCEEDS_QUOTA: " + body.decode(errors="replace")[:500]
                return 400, json.dumps({"error": {"message": message, "code": 400}}).encode()
            match = re.search(rb"retry in ([\d.]+)(ms|s)", body)
            delay = 60 if match is None else float(match[1]) / (1000 if match[2] == b"ms" else 1) + 2
        else:
            quota_rejections = 0
        time.sleep(delay)


def lost_call(status: int, body: bytes) -> bool:
    """A finished reply with billed tokens that are in neither its content nor its tool calls.

    Seen on Makora in December 2026: the tool call was generated and charged but not returned,
    which the harness takes for the end of the agent's turn.
    """
    try:
        reply = json.loads(body)
        message, usage = reply["choices"][0]["message"], reply["usage"]
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        return (status == 200 and not message.get("tool_calls") and not (message.get("content") or "").strip()
                and usage["completion_tokens"] - reasoning > 8)
    except (ValueError, KeyError, IndexError, TypeError):
        return False


class Handler(BaseHTTPRequestHandler):
    upstream = "gemini"
    api_key = ""
    max_wait = 0.0
    log_path = None
    log_dir = None
    log_lock = threading.Lock()

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        start = time.monotonic()
        log_path = self.log_path
        run = re.fullmatch(r"/runs/([\w-][\w.-]*)/([\w-][\w.-]*)/v1/chat/completions", self.path)
        if run and self.log_dir:
            log_path = os.path.join(self.log_dir, run[1], run[2], "calls.jsonl")
        for attempt in range(1, LOST_CALL_ATTEMPTS + 1):
            # The last attempts go to the other fp8 providers.
            avoid = {"ignore": ["makora"]} if attempt > LOST_CALL_ATTEMPTS - 2 else {}
            status, body = forward(payload, self.upstream, self.api_key, self.max_wait, avoid)
            lost = lost_call(status, body)
            if log_path:
                self.log_call(log_path, status, body, time.monotonic() - start, lost)
            if not lost:
                break
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_call(self, log_path: str, status: int, body: bytes, seconds: float, lost: bool) -> None:
        entry = {"time": time.time(), "status": status, "seconds": round(seconds, 1)}
        if lost:
            entry["lost_call"] = True
        try:
            reply = json.loads(body)
            entry["usage" if status == 200 else "error"] = reply.get("usage") if status == 200 else str(reply)[:300]
            if reply.get("provider"):
                entry["provider"] = reply["provider"]
            choice = (reply.get("choices") or [{}])[0]
            if status == 200 and not (choice.get("message") or {}).get("tool_calls"):
                entry["reply_without_call"] = choice  # Tells a finished turn from a lost tool call.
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
    parser.add_argument("--upstream", choices=UPSTREAMS,
                        default="openrouter" if os.environ.get("OPENROUTER_API_KEY") else "gemini")
    parser.add_argument("--max-wait", type=float, default=0, help="keep retrying a call for this many seconds")
    parser.add_argument("--log", help="append the status, duration and token usage of every call to this file")
    parser.add_argument("--log-dir", help="log calls to /runs/<agent>/<task>/v1 under <log-dir>/<agent>/<task>/calls.jsonl")
    parser.add_argument("--tpm", type=int, default=0, help="pace all calls within this many input tokens per minute")
    args = parser.parse_args()
    global PACER
    PACER = Pacer(args.tpm) if args.tpm else None
    Handler.max_wait, Handler.log_path, Handler.log_dir = args.max_wait, args.log, args.log_dir
    Handler.upstream, Handler.api_key = args.upstream, os.environ[UPSTREAMS[args.upstream][1]]
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

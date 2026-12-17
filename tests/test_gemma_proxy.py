"""A tool call that the provider bills but does not return is retried, and every attempt is logged."""
import importlib.util
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
import urllib.request

spec = importlib.util.spec_from_file_location("gemma_proxy", Path(__file__).resolve().parents[1] / "scripts/gemma_proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def reply(content, calls, tokens, reasoning):
    message = {"content": content, "tool_calls": calls}
    usage = {"completion_tokens": tokens, "cost": 0.001, "completion_tokens_details": {"reasoning_tokens": reasoning}}
    return 200, json.dumps({"choices": [{"message": message}], "usage": usage}).encode()


LOST, CALL, DONE = reply(None, None, 228, 203), reply(None, [{"id": "1"}], 60, 30), reply("Done.", None, 18, 15)


def run(monkeypatch, tmp_path, replies):
    sent, queue = [], list(replies)
    monkeypatch.setattr(proxy, "post", lambda request: (sent.append(json.loads(request.data)), queue.pop(0))[1])
    handler = type("H", (proxy.Handler,), {"upstream": "openrouter", "api_key": "k", "log_path": str(tmp_path / "calls.jsonl")})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/v1/chat/completions", data=b"{}")
    body = json.load(urllib.request.urlopen(request))
    server.shutdown()
    return body, sent, [json.loads(line) for line in (tmp_path / "calls.jsonl").open()]


def test_normal_replies_are_not_retried(monkeypatch, tmp_path):
    for answer in (CALL, DONE):
        assert len(run(monkeypatch, tmp_path, [answer])[1]) == 1


def test_lost_call_is_retried_and_charged(monkeypatch, tmp_path):
    body, sent, log = run(monkeypatch, tmp_path, [LOST, LOST, LOST, CALL])
    assert body["choices"][0]["message"]["tool_calls"]
    assert [entry.get("lost_call", False) for entry in log] == [True, True, True, False]
    assert sum(entry["usage"]["cost"] for entry in log) == 0.004
    assert ["ignore" in request["provider"] for request in sent] == [False, False, False, True]


def test_gives_up_after_a_fixed_number(monkeypatch, tmp_path):
    assert len(run(monkeypatch, tmp_path, [LOST] * 9)[1]) == proxy.LOST_CALL_ATTEMPTS

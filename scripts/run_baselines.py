"""Run every baseline, or the agent in agent/, on every gradable public task against hosted Gemma, several runs at a time.

  scripts/run_baselines.py run OUT [--workers 6] [--minutes 30] [--tpm N] [--baselines NAME ...] [--tasks ID ...] [--max-cost DOLLARS]
  scripts/run_baselines.py report OUT

Each run is scripts/local_eval.sh on one task, on the data built by scripts/local_env
(.cache/local-data, image swebench-sandbox:local), with its call log in OUT/<baseline>/<task>.
Without --tpm every run starts its own proxy. With --tpm, as on the Gemini free tier, all runs share
one proxy that paces them within that many input tokens per minute.

The first `run` copies baselines/ into OUT/agents and records the commit and the uncommitted diff,
so edits made while a batch runs do not change it. `--baselines agent` runs the agent in agent/,
copied the same way into OUT/agents/agent with OUT/agent.version and OUT/agent.diff. `--source DIR` runs the agents in DIR instead,
for example the variants written by research/configs/build_variants.py; use a separate OUT for them.
Runs that already have a result are skipped,
so an interrupted batch resumes where it stopped. Tasks are taken in an order that mixes the
repositories in proportion, and every baseline runs a task before the next task starts, so the
tasks finished at any point are a fair sample that all baselines share.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/local_env"))
from check_tasks import graded  # noqa: E402
BASELINES = ["mini-swe-agent", "pi", "swe-agent", "openhands", "auto-code-rover", "agentless"]
AGENTS = BASELINES + ["agent"]
GRADABLE_FROM = ROOT / "results/env-check"
# Typical OpenRouter rates for Gemma 4 31B, dollars per million tokens, for calls whose reply has no cost.
PRICE_IN, PRICE_OUT = 0.14, 0.40
# Dollars set aside for a run in progress under --max-cost. The dearest of 128 measured runs cost 0.037.
RUN_RESERVE = 0.05


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open()] if path.exists() else []


def gradable_tasks() -> list[str]:
    """Tasks that the reference patch resolves and an empty patch, graded, does not."""
    gold = {r["id"]: r for r in rows(GRADABLE_FROM / "gold.jsonl")}
    empty = {r["id"]: r for r in rows(GRADABLE_FROM / "empty.jsonl")}
    return sorted(i for i, g in gold.items()
                  if g["resolved"] and i in empty and graded(empty[i]) and not empty[i]["resolved"])


def mixed_order(tasks: list[str], seed: int = 0) -> list[str]:
    """Shuffles each repository's tasks and spreads them evenly, so every prefix keeps the proportions."""
    rng = random.Random(seed)
    by_repo = defaultdict(list)
    for task in sorted(tasks):
        by_repo[task.rsplit("_", 1)[0]].append(task)
    keyed = []
    for ids in by_repo.values():
        rng.shuffle(ids)
        keyed += [((i + rng.random()) / len(ids), task) for i, task in enumerate(ids)]
    return [task for _, task in sorted(keyed)]


class SharedProxy:
    """One proxy for all runs, restarted if it dies."""

    def __init__(self, out: Path, port: int, tpm: int, max_wait: int) -> None:
        self.args = [str(ROOT / ".venv-harness/bin/python"), "scripts/gemma_proxy.py", "--port", str(port),
                     "--tpm", str(tpm), "--max-wait", str(max_wait), "--log-dir", str(out)]
        self.port, self.out, self.lock, self.process = port, out, threading.Lock(), None
        self.env = dict(os.environ)
        env_file = ROOT / ".env"
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                key, sep, value = line.strip().partition("=")
                if sep and not key.startswith("#"):
                    self.env.setdefault(key.removeprefix("export ").strip(), value.strip().strip("'\""))

    def ensure(self) -> None:
        with self.lock:
            if self.process and self.process.poll() is None:
                return
            log = (self.out / "proxy.log").open("a")
            self.process = subprocess.Popen(self.args, cwd=ROOT, env=self.env, stdout=log, stderr=subprocess.STDOUT)
            time.sleep(1)
            if self.process.poll() is not None:
                raise SystemExit(f"the shared proxy did not start; is port {self.port} in use? See {self.out / 'proxy.log'}")

    def base_url(self, baseline: str, task: str) -> str:
        return f"http://127.0.0.1:{self.port}/runs/{baseline}/{task}/v1"

    def stop(self) -> None:
        if self.process:
            self.process.terminate()


def cost_of(usage: dict) -> float:
    """Dollars for one call: what OpenRouter charged, or else an estimate from the token counts."""
    if "cost" in usage:
        return usage["cost"]
    return (usage.get("prompt_tokens", 0) * PRICE_IN + usage.get("completion_tokens", 0) * PRICE_OUT) / 1e6


def result(out: Path, baseline: str, task: str) -> dict | None:
    found = rows(out / baseline / task / "task_results.jsonl")
    return found[0] if found else None


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def snapshot_agents(out: Path, names: list[str], source: Path) -> None:
    agents = out / "agents"
    if not agents.exists():
        shutil.copytree(source, agents)
        (out / "agents.version").write_text(git("rev-parse", "HEAD"))
        (out / "agents.diff").write_text(git("diff", "HEAD", "--", "baselines"))
    if missing := [n for n in names if n != "agent" and not (agents / n).is_dir()]:
        raise SystemExit(f"{missing} not in {agents}; a new agent needs a new OUT")
    if "agent" in names and not (agents / "agent").exists():
        shutil.copytree(ROOT / "agent", agents / "agent")
        (out / "agent.version").write_text(git("rev-parse", "HEAD"))
        (out / "agent.diff").write_text(git("diff", "HEAD", "--", "agent"))


def run(args) -> None:
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    args.baselines = args.baselines or (sorted(p.name for p in args.source.iterdir() if p.is_dir()) if args.source else BASELINES)
    snapshot_agents(out, args.baselines, args.source or ROOT / "baselines")
    tasks = args.tasks or mixed_order(gradable_tasks())
    if not tasks:
        raise SystemExit(f"no gradable tasks in {GRADABLE_FROM}")
    shared = SharedProxy(out, args.first_port + args.workers, args.tpm, args.max_wait) if args.tpm else None
    jobs = []
    for i, task in enumerate(tasks):
        order = args.baselines[i % len(args.baselines):] + args.baselines[: i % len(args.baselines)]
        jobs += [(b, task) for b in order if not result(out, b, task)]
    print(f"{len(jobs)} runs to do on {len(tasks)} tasks with {args.workers} workers", flush=True)

    ports: queue.Queue[int] = queue.Queue()
    for slot in range(args.workers):
        ports.put(args.first_port + slot)
    print_lock = threading.Lock()

    active: set[tuple[str, str]] = set()

    def affordable(job: tuple[str, str]) -> bool:
        """Claims a run if all logged spending in OUT, plus a reserve for every run in progress, stays within the cap."""
        with print_lock:
            if args.max_cost:
                logs = [p for p in out.glob("*/*/calls.jsonl") if (p.parent.parent.name, p.parent.name) not in active]
                spent = sum(cost_of(c.get("usage") or {}) for p in logs for c in rows(p))
                if spent + RUN_RESERVE * (len(active) + 1) > args.max_cost:
                    print(job[1], job[0], f"SKIPPED: ${spent:.2f} spent in finished runs, cap ${args.max_cost:.2f}", flush=True)
                    return False
            active.add(job)
            return True

    def one(job: tuple[str, str]) -> None:
        if not affordable(job):
            return
        try:
            execute(job)
        finally:
            with print_lock:
                active.discard(job)

    def execute(job: tuple[str, str]) -> None:
        baseline, task = job
        target = out / baseline / task
        target.mkdir(parents=True, exist_ok=True)
        port = ports.get()
        try:
            env = dict(os.environ, DATA_DIR=".cache/local-data", IMAGE="swebench-sandbox:local", PROXY_PORT=str(port),
                       PROXY_ARGS=f"--max-wait {args.max_wait} --log {target / 'calls.jsonl'}")
            if shared:
                shared.ensure()
                env["PROXY_BASE_URL"] = shared.base_url(baseline, task)
            with (target / "console.log").open("a") as log:
                code = subprocess.run(
                    ["scripts/local_eval.sh", str(out / "agents" / baseline), str(target),
                     "--task-ids", task, "--max-time-minutes", str(args.minutes)],
                    cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT).returncode
        finally:
            ports.put(port)
        r = result(out, baseline, task)
        summary = {k: r.get(k) for k in ("resolved", "tool_calls", "duration_seconds", "error")} if r else "NO RESULT"
        with print_lock:
            print(task, baseline, "exit", code, summary, flush=True)

    try:
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(one, jobs))
    finally:
        if shared:
            shared.stop()


def report(args) -> None:
    out = args.out.resolve()
    tasks = sorted({p.parent.name for p in out.glob("*/*/task_results.jsonl")})
    ran = {p.parent.parent.name for p in out.glob("*/*/task_results.jsonl")}
    present = [b for b in AGENTS if b in ran] + sorted(ran - set(AGENTS))
    complete = [t for t in tasks if all(result(out, b, t) for b in present)]
    print(f"tasks with a result for every agent: {len(complete)}")
    print(f"{'baseline':22} {'done':>4} {'resolved':>8} {'rate':>6} {'on common':>9}  "
          f"{'fastapi':>9} {'rich':>9} {'requests':>9}  {'tools':>5} {'min':>5} {'errors':>6} {'bad calls':>9} {'Mtok in':>7} {'$':>6}")
    for baseline in present:
        res = {t: r for t in tasks if (r := result(out, baseline, t))}
        if not res:
            continue
        by_repo = defaultdict(lambda: [0, 0])
        for t, r in res.items():
            by_repo[t.rsplit("_", 1)[0]][0] += r["resolved"]
            by_repo[t.rsplit("_", 1)[0]][1] += 1
        calls = [c for t in res for c in rows(out / baseline / t / "calls.jsonl")]
        tok_in = sum((c.get("usage") or {}).get("prompt_tokens", 0) for c in calls)
        cost = sum(cost_of(c.get("usage") or {}) for c in calls)
        solved = sum(r["resolved"] for r in res.values())
        common = sum(res[t]["resolved"] for t in complete)
        repo = {name: f"{done}/{total}" for name, (done, total) in by_repo.items()}
        print(f"{baseline:22} {len(res):4} {solved:8} {solved / len(res):6.1%} {common:9}  "
              f"{repo.get('fastapi', '-'):>9} {repo.get('rich', '-'):>9} {repo.get('requests', '-'):>9}  "
              f"{sum(r['tool_calls'] for r in res.values()) / len(res):5.1f} "
              f"{sum(r['duration_seconds'] for r in res.values()) / len(res) / 60:5.1f} "
              f"{sum(1 for r in res.values() if r['error']):6} {sum(1 for c in calls if c['status'] != 200):9} "
              f"{tok_in / 1e6:7.1f} {cost:6.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run")
    p.add_argument("out", type=Path)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--minutes", type=int, default=30, help="time limit per task; the tool-call cap stays as in eval_config.yaml")
    p.add_argument("--max-wait", type=int, default=600, help="seconds the proxy keeps retrying an overloaded call")
    p.add_argument("--tpm", type=int, default=0, help="share one proxy that paces all runs within this many input tokens per minute")
    p.add_argument("--first-port", type=int, default=8100)
    p.add_argument("--baselines", nargs="+", metavar="NAME", help=f"agents to run, from {', '.join(AGENTS)}")
    p.add_argument("--source", type=Path, help="directory of agents to use instead of baselines/")
    p.add_argument("--tasks", nargs="+")
    p.add_argument("--max-cost", type=float, default=0, help="start no run that could take the spending logged in OUT above this many dollars")
    p.set_defaults(func=run)
    p = sub.add_parser("report")
    p.add_argument("out", type=Path)
    p.set_defaults(func=report)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

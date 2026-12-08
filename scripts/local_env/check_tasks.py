"""Check which public tasks can be graded: the reference patch must pass and an empty patch must fail.

Each task is graded with the harness's own verify_task, once with the reference patch ("gold")
and once with no patch ("empty"). No model is called. Results are appended to OUT as JSON lines,
and tasks already graded in OUT are skipped, so an interrupted run can be resumed; a task that
hit a setup error before pytest ran is checked again.

Usage:
  .venv-harness/bin/python scripts/local_env/check_tasks.py OUT.jsonl [--mode gold|empty]
      [--data-dir .cache/local-data] [--image swebench-sandbox:local] [--workers 4] [TASK_ID ...]
  .venv-harness/bin/python scripts/local_env/check_tasks.py --summary GOLD.jsonl EMPTY.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# verify_task errors raised before pytest runs (swegemma/harness/verification.py)
SETUP_ERRORS = ("Failed to apply", "Evaluation error", "Missing test specification")


def temp_dir(data: Path) -> Path:
    path = ROOT / ".cache/tmp" / data.name
    path.mkdir(parents=True, exist_ok=True)
    return path


def rows(path: Path) -> list[dict]:
    """The rows of OUT; when a task was checked again after a setup error, the last row counts."""
    found = {}
    for line in path.open() if path.exists() else []:
        row = json.loads(line)
        found[row["id"]] = row
    return list(found.values())


def graded(row: dict) -> bool:
    """Whether pytest ran on the task. A setup error says nothing about the patch."""
    error = row.get("error") or ""
    return row["exit"] is not None and row["exit"] >= 0 and not error.startswith(SETUP_ERRORS)


def summary(gold_path: Path, empty_path: Path) -> None:
    gold = {r["id"]: r for r in rows(gold_path)}
    empty = {r["id"]: r for r in rows(empty_path)}
    verdicts = Counter()
    for task_id in sorted(gold):
        g, e = gold[task_id], empty.get(task_id)
        if not graded(g) or (e is not None and not graded(e)):
            verdict = "setup error"
        elif not g["resolved"]:
            verdict = "reference patch fails"
        elif e is None:
            verdict = "empty patch not checked"
        elif e["resolved"]:
            verdict = "empty patch passes"
        else:
            verdict = "gradable"
        verdicts[(task_id.rsplit("_", 1)[0], verdict)] += 1
    for (repo, verdict), count in sorted(verdicts.items()):
        print(f"{repo:9} {verdict:24} {count}")
    print("gradable:", sum(c for (_, v), c in verdicts.items() if v == "gradable"), "of", len(gold))


async def check(args) -> None:
    from adk_submission import ModelRegistry
    from swegemma.config import EvalConfig
    from swegemma.evaluate import Evaluator
    from swegemma.harness.verification import verify_task
    from swegemma.models.task import load_tasks

    data = (ROOT / args.data_dir).resolve()
    # The harness caches the unpacked wheels under the temp directory by a fixed name, whatever
    # the wheels directory, so each data directory needs its own temp directory.
    os.environ["TMPDIR"] = str(temp_dir(data))
    tempfile.tempdir = None
    done = {r["id"] for r in rows(args.out) if graded(r)}
    all_tasks = load_tasks(data / "tasks.jsonl")
    unknown = sorted(set(args.ids) - {t.instance_id for t in all_tasks})
    if unknown:
        raise SystemExit(f"unknown task ids: {unknown}")
    tasks = [t for t in all_tasks if (not args.ids or t.instance_id in args.ids) and t.instance_id not in done]
    config = EvalConfig(
        tasks_path=data / "tasks.jsonl", snapshots_dir=data / "snapshots", results_dir=Path(tempfile.mkdtemp()),
        # EvalConfig needs a submission directory; verify_task does not use it.
        submission_dir=ROOT / "agent", models=ModelRegistry(), sandbox="docker", image=args.image,
        timeout_seconds=180,
    )
    docker = Evaluator(config).docker
    semaphore = asyncio.Semaphore(args.workers)

    async def one(task) -> None:
        async with semaphore:
            start = time.perf_counter()
            patch = task.patch if args.mode == "gold" else ""
            try:
                res = await verify_task(docker, config, task, data / "snapshots" / f"{task.instance_id}.tgz", agent_patch=patch, start_time=start)
                row = dict(id=task.instance_id, resolved=res.resolved, exit=res.test_exit_code, error=res.error,
                           sec=round(time.perf_counter() - start, 1), tail=(res.test_output or "")[-3000:])
            except Exception as exc:  # noqa: BLE001
                row = dict(id=task.instance_id, resolved=False, exit=None, error=repr(exc), sec=round(time.perf_counter() - start, 1), tail="")
            with args.out.open("a") as out:
                out.write(json.dumps(row) + "\n")
            print(task.instance_id, args.mode, "resolved" if row["resolved"] else f"not resolved (exit {row['exit']})", row["sec"], flush=True)

    await asyncio.gather(*(one(t) for t in tasks))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, nargs="?")
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--mode", choices=["gold", "empty"], default="gold")
    parser.add_argument("--data-dir", default=".cache/local-data")
    parser.add_argument("--image", default="swebench-sandbox:local")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--summary", nargs=2, type=Path, metavar=("GOLD", "EMPTY"))
    args = parser.parse_args()
    if args.summary:
        summary(*args.summary)
    else:
        asyncio.run(check(args))


if __name__ == "__main__":
    main()

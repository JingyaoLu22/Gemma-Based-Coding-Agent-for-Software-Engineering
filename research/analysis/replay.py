"""Replays the edits of finished runs and grades every intermediate patch with the public tests. Makes no model calls.

  .venv-harness/bin/python research/analysis/replay.py RUN_DIR/AGENT AGENT_DIR OUT.jsonl [--workers 3] [--all] [TASK ...]

It answers one question: had a run already reached a correct patch that a later edit destroyed? Unresolved runs only,
unless --all is given. The hidden tests are used for analysis after the fact; nothing here reaches an agent.
Model-written commands run only inside sandbox containers.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/local_env"), str(ROOT / "research/analysis")]
from check_tasks import temp_dir  # noqa: E402
from trajectories import HELPER, SHELL_WRITE, steps  # noqa: E402

CHANGES = re.compile(r"\bgit\s+(?:checkout|restore|stash|apply|reset|revert|clean)\b|\brm\s|\bmv\s|swe_agent\.py\s+(?:edit|restore|check)")
DIFF = "cd /workspace && git add -A && git diff --binary --cached HEAD; git reset -q"


async def prepare(docker, config, box: str, task, snapshot: Path) -> None:
    """The workspace as an agent finds it, with a baseline commit."""
    from swegemma.harness import container_setup as setup

    for step in (lambda: setup.setup_container_wheels(docker, box, config),
                 lambda: setup.extract_snapshot(docker, box, snapshot),
                 lambda: setup.setup_git_exclude(docker, box),
                 lambda: setup.install_editable_package(docker, box),
                 lambda: setup.install_test_dependencies(docker, box, task.repo, config=config),
                 lambda: setup.setup_workspace_test_config(docker, box, repo=task.repo),
                 lambda: setup.setup_baseline_commit(docker, box, "baseline")):
        await asyncio.to_thread(step)


async def install(docker, box: str, agent: Path) -> None:
    from swegemma.sandbox import sandbox_exec

    await sandbox_exec(docker, box, "mkdir -p /tmp/repo-tools")
    for script in ("setup.py", "repo_tools.py"):
        await asyncio.to_thread(docker.copy_to, box, agent / "skills/repo-tools/scripts" / script, "/tmp/repo-tools/")
    installed = await sandbox_exec(docker, box, "cd /workspace && python /tmp/repo-tools/setup.py", timeout=60)
    if installed.exit_code:
        raise RuntimeError(f"helper not installed: {installed.stderr or installed.stdout}")


def harness() -> tuple:
    """The sandbox manager, its configuration and the tasks, as check_tasks.py sets them up."""
    from adk_submission import ModelRegistry
    from swegemma.config import EvalConfig
    from swegemma.evaluate import Evaluator
    from swegemma.models.task import load_tasks

    data = ROOT / ".cache/local-data"
    os.environ["TMPDIR"] = str(temp_dir(data))
    tempfile.tempdir = None
    config = EvalConfig(tasks_path=data / "tasks.jsonl", snapshots_dir=data / "snapshots", results_dir=Path(tempfile.mkdtemp()),
                        submission_dir=ROOT / "agent", models=ModelRegistry(), sandbox="docker",
                        image="swebench-sandbox:local", timeout_seconds=180)
    return Evaluator(config).docker, config, {t.instance_id: t for t in load_tasks(data / "tasks.jsonl")}


async def states(docker, config, task, snapshot: Path, trace: dict, agent: Path) -> list[tuple[int, str]]:
    """The patch after every step that changed the source, as (counted call, patch)."""
    from swegemma.harness.verification import strip_protected_files_from_patch
    from swegemma.sandbox import sandbox_exec, sandbox_start, sandbox_stop
    from swegemma.tools import workspace

    box = await sandbox_start(docker)
    try:
        await prepare(docker, config, box, task, snapshot)
        ctx = SimpleNamespace(docker=docker, container_id=box, harness=SimpleNamespace(max_stdout_chars=None))
        edit = getattr(workspace.edit_file, "__wrapped__", workspace.edit_file)
        write = getattr(workspace.write_file, "__wrapped__", workspace.write_file)
        found, counted, last = [], 0, ""
        for tool, args, output, ok in steps(trace):
            counted += tool not in {"submit_patch", "get_status", "list_skills", "load_skill"}
            command = str(args.get("command", ""))
            if tool == "run_skill_script" and ok:
                await install(docker, box, agent)
                continue
            if tool == "edit_file" and ok:
                await asyncio.to_thread(edit, ctx, args.get("filepath"), args.get("old_string"), args.get("new_string"),
                                        args.get("allow_multiple", False))
            elif tool == "write_file" and ok:
                await asyncio.to_thread(write, ctx, args.get("filepath"), args.get("content"))
            elif command and (SHELL_WRITE.search(command) or CHANGES.search(command)):
                await sandbox_exec(docker, box, f"cd /workspace && {command}", timeout=90)
            else:
                continue
            patch = strip_protected_files_from_patch((await sandbox_exec(docker, box, DIFF)).stdout or "")
            if patch != last:
                found.append((counted, patch))
                last = patch
        return found
    finally:
        await sandbox_stop(docker, box)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path)
    parser.add_argument("agent", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    from swegemma.harness.verification import verify_task

    docker, config, tasks = harness()
    data = ROOT / ".cache/local-data"
    done = {json.loads(line)["task"] for line in args.out.open()} if args.out.exists() else set()
    gate = asyncio.Semaphore(args.workers)

    async def one(run: Path) -> None:
        name = run.name
        resolved = json.loads((run / "task_results.jsonl").read_text().splitlines()[0])["resolved"]
        if name in done or args.ids and name not in args.ids or resolved and not args.all:
            return
        async with gate:
            start = time.perf_counter()
            trace = json.loads((run / f"traces/trace_{name}.json").read_text())
            submitted = run / f"patches/{name}.patch"
            submitted = submitted.read_text() if submitted.exists() else ""
            snapshot = data / "snapshots" / f"{name}.tgz"
            try:
                found = await states(docker, config, tasks[name], snapshot, trace, args.agent)
                grades = []
                for call, patch in found:
                    res = await verify_task(docker, config, tasks[name], snapshot, agent_patch=patch) if patch.strip() else None
                    grades.append({"call": call, "size": len(patch), "resolved": bool(res and res.resolved),
                                   "summary": ((res.test_output if res else "") or "").strip().splitlines()[-3:]})
                body = lambda p: [l for l in p.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]
                row = {"task": name, "resolved": resolved, "states": grades,
                       "faithful": body(found[-1][1] if found else "") == body(submitted)}
            except Exception as exc:  # noqa: BLE001
                row = {"task": name, "resolved": resolved, "error": repr(exc)}
            with args.out.open("a") as out:
                out.write(json.dumps(row) + "\n")
            print(name, [s["resolved"] for s in row.get("states", [])], "faithful" if row.get("faithful") else row.get("error", "differs"),
                  f"{time.perf_counter() - start:.0f}s", flush=True)

    await asyncio.gather(*(one(p.parent) for p in sorted(args.runs.glob("*/task_results.jsonl"))))


if __name__ == "__main__":
    asyncio.run(main())

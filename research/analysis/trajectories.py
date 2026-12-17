"""Offline statistics from saved traces: how each agent spent its calls. Makes no model calls.

  python research/analysis/trajectories.py RUN_DIR [--agents NAME ...] [--json OUT]
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import re
import statistics

HELPER = ".git/swe_agent.py"
SHELL_WRITE = re.compile(r"sed -i|write_text\(|open\([^)]*['\"][wa]['\"]|git apply|patch -p|(?:cat|tee)\b[^|\n]*>{1,2}\s*(?!/tmp|/dev)\S+")
FREE = {"submit_patch", "get_status"}


def steps(trace: dict):
    """Yields (tool, arguments, observation text, succeeded) for every tool call, in order."""
    for step in trace["steps"]:
        calls = step.get("tool_calls") or []
        content = (step.get("observation") or {}).get("content") or ""
        content = content if isinstance(content, str) else json.dumps(content)
        for call in calls:
            args = call.get("arguments") or {}
            yield call["function_name"], args, content, '"status": "error"' not in content[:200]


def files_in(patch: str) -> set[str]:
    return set(re.findall(r"^\+\+\+ b/(\S+)", patch, re.M)) | set(re.findall(r"^--- a/(\S+)", patch, re.M))


def analyse(run: Path, gold: set[str]) -> dict:
    task = run.name
    result = json.loads((run / "task_results.jsonl").read_text().splitlines()[0])
    trace = json.loads((run / f"traces/trace_{task}.json").read_text())
    patch_file = run / f"patches/{task}.patch"
    patch = patch_file.read_text() if patch_file.exists() else ""
    row = collections.Counter()
    seen, first_edit, counted, installed = set(), None, 0, False
    ops = collections.Counter()
    for tool, args, output, ok in steps(trace):
        counted += tool not in FREE
        key = (tool, json.dumps(args, sort_keys=True))
        row["repeated"] += key in seen
        seen.add(key)
        command = str(args.get("command", ""))
        if tool in ("load_skill", "run_skill_script"):
            row["skill_calls"] += 1
            installed |= tool == "run_skill_script" and ok and "swe_agent" in output
        if HELPER in command:
            op = re.search(r"swe_agent\.py\s+(\S+)", command)
            ops[op.group(1) if op else "?"] += 1
            row["helper_missing"] += "No such file" in output or "can't open file" in output
        is_edit = tool in ("edit_file", "write_file") or f"{HELPER} edit" in command or bool(SHELL_WRITE.search(command))
        if is_edit:
            row["edits"] += 1
            row["failed_edits"] += not ok
            if ok and first_edit is None:
                first_edit = counted
        row["truncated"] += '\\"truncated\\": true' in output or "[truncated" in output
    metrics = trace.get("final_metrics") or {}
    changed = files_in(patch)
    return {"task": task, "resolved": result["resolved"], "tool_calls": result["tool_calls"],
            "minutes": result["duration_seconds"] / 60, "error": result.get("error"), "installed": installed,
            "helper_ops": dict(ops), "first_edit": first_edit, "empty_patch": not patch.strip(),
            "gold_files": len(gold), "gold_files_changed": len(gold & changed), "metrics": metrics, **row}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--agents", nargs="+")
    parser.add_argument("--tasks-file", type=Path, default=Path(".cache/local-data/tasks.jsonl"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    gold = {}
    for line in args.tasks_file.open():
        task = json.loads(line)
        gold[task["instance_id"]] = files_in(task["patch"]) - {"/dev/null"}
    table = {}
    for agent in args.agents or sorted(p.name for p in args.run_dir.iterdir() if p.is_dir() and p.name != "agents"):
        table[agent] = [analyse(p.parent, gold[p.parent.name])
                        for p in sorted((args.run_dir / agent).glob("*/task_results.jsonl"))]
    total = lambda rows, key: sum(r.get(key, 0) or 0 for r in rows)
    print(f"{'agent':16}{'n':>4}{'resolved':>9}{'empty':>6}{'any gold file':>14}{'1st edit':>9}{'edits':>6}{'failed':>7}"
          f"{'repeat':>7}{'calls/resolved':>15}{'at cap':>7}")
    for agent, rows in table.items():
        first = [r["first_edit"] for r in rows if r["first_edit"]]
        solved = total(rows, "resolved")
        print(f"{agent:16}{len(rows):4}{solved:9}{total(rows, 'empty_patch'):6}"
              f"{sum(r['gold_files_changed'] > 0 for r in rows):14}{statistics.median(first) if first else 0:9}"
              f"{total(rows, 'edits'):6}{total(rows, 'failed_edits') / max(1, total(rows, 'edits')):7.0%}"
              f"{total(rows, 'repeated'):7}{total(rows, 'tool_calls') / max(1, solved):15.1f}"
              f"{sum(r['tool_calls'] >= 28 for r in rows):7}")
    if args.json:
        args.json.write_text(json.dumps(table, indent=1))


if __name__ == "__main__":
    main()

"""Compares finished runs task by task. Offline: reads results, traces and call logs, makes no model calls.

  python research/analysis/compare.py --arm E0=results/openrouter-fp8/agent --arm E5=results/ablation/E5-direct-setup \
      --pair E0:E5 [--pair ...] [--matrix OUT.csv] [--json OUT.json]

Only tasks finished in both arms enter a pair. A run counts as verified when, after its last successful edit,
a command that executes code (a test file, a Python script or `check` with a test target) succeeded.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
from math import comb, sqrt
from pathlib import Path
import random
import re
import statistics

from trajectories import FREE, HELPER, SHELL_WRITE, files_in, steps

LIMIT = 28
EXECUTES = re.compile(r"\bpytest\b|\bpython3?\s+(?:-c|-\s|<<|-m\s+(?:pytest|unittest|rich|fastapi|requests|httpx)|[\w./-]+\.py)")
TEST_FAILED = re.compile(r"\b\d+ (?:failed|errors?)\b|no tests ran|Traceback \(most recent call last\)")
SCRATCH = re.compile(r"(^|/)(tests?/|tmp/|test_|repro|reproduce|debug|verify|check_|demo|scratch)")


def inner(output: str) -> dict:
    """The helper's JSON inside a run_command observation."""
    try:
        return json.loads(json.loads(output)["stdout"])
    except (ValueError, KeyError, TypeError):
        return {}


def verification(command: str, output: str, ok: bool) -> bool | None:
    """True or False if the command executed code to test behaviour, None if it did not."""
    if HELPER in command:
        if not re.search(r"swe_agent\.py\s+check\s+\S", command):
            return None
        tests = inner(output).get("tests") or {}
        kind = tests.get("classification", "not_run")
        return None if kind == "not_run" else kind == "passed"
    if not EXECUTES.search(command) or SHELL_WRITE.search(command) and "pytest" not in command:
        return None
    return ok and not TEST_FAILED.search(output)


def edited_path(tool: str, args: dict, command: str) -> str:
    if tool in ("edit_file", "write_file"):
        return str(args.get("filepath") or args.get("path") or args.get("file_path") or "")
    found = re.search(r"swe_agent\.py\s+edit\s+(\S+)", command)
    return found.group(1) if found else command


def analyse(run: Path, gold: set[str]) -> dict:
    task = run.name
    result = json.loads((run / "task_results.jsonl").read_text().splitlines()[0])
    trace_file = run / f"traces/trace_{task}.json"
    trace = json.loads(trace_file.read_text()) if trace_file.exists() else {"steps": []}
    patch_file = run / f"patches/{task}.patch"
    patch = patch_file.read_text() if patch_file.exists() else ""
    counted, first, first_source, installed, install_tries, early_helper = 0, None, None, False, 0, False
    edits = failed = repeated_failures = 0
    last_failed, checks, plain_checks, ops = None, [], 0, collections.Counter()
    for tool, args, output, ok in steps(trace):
        counted += tool not in FREE | {"list_skills", "load_skill"}
        command = str(args.get("command", ""))
        if tool == "run_skill_script":
            install_tries += 1
            installed |= ok and "swe_agent" in output
        if HELPER in command:
            op = re.search(r"swe_agent\.py\s+(\S+)", command)
            ops[op.group(1) if op else "?"] += 1
            early_helper |= not installed
            plain_checks += bool(re.search(r"swe_agent\.py\s+check\s*$", command))
        if tool in ("edit_file", "write_file") or f"{HELPER} edit" in command or SHELL_WRITE.search(command):
            edits += 1
            failed += not ok
            key = (edited_path(tool, args, command), str(args.get("old_string", command))[:200])
            if not ok:
                repeated_failures += key == last_failed
                last_failed = key
            else:
                first = first or counted
                path = edited_path(tool, args, command)
                if not SCRATCH.search(path):
                    first_source = first_source or counted
                    checks = []     # what was verified before this edit no longer describes the patch
        elif (outcome := verification(command, output, ok)) is not None:
            checks.append(outcome)
    calls = [json.loads(line) for line in (run / "calls.jsonl").open()] if (run / "calls.jsonl").exists() else []
    changed = files_in(patch)
    error = result.get("error") or ""
    return {
        "task": task, "repo": task.rsplit("_", 1)[0], "resolved": bool(result["resolved"]), "error": error,
        # The reply had no tool call even after the proxy's retries, or its arguments were cut off.
        "broken_reply": "without calling submit_patch" in error or "Unterminated string" in error,
        "empty": not patch.strip(), "gold_files": len(gold), "gold_hit": len(gold & changed),
        "right_file_wrong_patch": not result["resolved"] and bool(gold & changed),
        "wrong_file": not result["resolved"] and bool(patch.strip()) and not gold & changed,
        "first_edit": first, "first_source_edit": first_source, "left_after_edit": max(0, LIMIT - first) if first else None,
        "edits": edits, "failed_edits": failed, "repeated_failed_edits": repeated_failures,
        "installed": installed, "install_tries": install_tries, "helper_before_install": early_helper,
        "helper_ops": dict(ops), "checks_without_target": plain_checks,
        "verify_tried": bool(checks), "verified": bool(checks) and checks[-1], "verify_failed_last": bool(checks) and not checks[-1],
        "tool_calls": result["tool_calls"], "minutes": result["duration_seconds"] / 60,
        "cost": sum((c.get("usage") or {}).get("cost", 0) for c in calls),
        "lost_calls": sum(bool(c.get("lost_call")) for c in calls),
        "http_errors": sum(c.get("status") != 200 for c in calls),
        "replies": len(calls), "other_provider": sum(c.get("provider") not in (None, "Makora") for c in calls),
        "patch": patch,
    }


def mcnemar(wins: int, losses: int) -> float:
    n, k = wins + losses, min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0


def intervals(a: list[bool], b: list[bool], rounds: int = 20000) -> tuple:
    """95% intervals for the difference in resolution rate: Agresti-Min, and a bootstrap over tasks."""
    n = len(a)
    wins, losses = sum(y > x for x, y in zip(a, b)), sum(x > y for x, y in zip(a, b))
    w, l, m = wins + 0.5, losses + 0.5, n + 2
    centre, half = (w - l) / m, 1.96 * sqrt(w + l - (w - l) ** 2 / m) / m
    rng, diffs = random.Random(0), [int(y) - int(x) for x, y in zip(a, b)]
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(rounds))
    return (centre - half, centre + half), (means[int(.025 * rounds)], means[int(.975 * rounds)])


def median(values) -> float:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else float("nan")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arm", action="append", required=True)
    parser.add_argument("--pair", action="append", default=[])
    parser.add_argument("--tasks-file", type=Path, default=Path(".cache/local-data/tasks.jsonl"))
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    gold = {}
    for line in args.tasks_file.open():
        task = json.loads(line)
        gold[task["instance_id"]] = files_in(task["patch"]) - {"/dev/null"}
    arms = {}
    for spec in args.arm:
        name, _, path = spec.partition("=")
        arms[name] = {p.parent.name: analyse(p.parent, gold[p.parent.name]) for p in sorted(Path(path).glob("*/task_results.jsonl"))}
    common = sorted(set.intersection(*(set(a) for a in arms.values())))
    print("finished runs:", {k: len(v) for k, v in arms.items()}, "| finished in every arm:", len(common))

    lines = {
        "resolved": lambda r: f"{sum(x['resolved'] for x in r)}/{len(r)} ({sum(x['resolved'] for x in r) / len(r):.1%})",
        "empty patches": lambda r: sum(x["empty"] for x in r),
        "right file, wrong patch": lambda r: sum(x["right_file_wrong_patch"] for x in r),
        "wrong file only": lambda r: sum(x["wrong_file"] for x in r),
        "first successful edit, median call": lambda r: median(x["first_edit"] for x in r),
        "first source edit, median call": lambda r: median(x["first_source_edit"] for x in r),
        "no successful edit": lambda r: sum(x["first_edit"] is None for x in r),
        "calls left after it, median": lambda r: median(x["left_after_edit"] for x in r),
        "helper installed": lambda r: f"{sum(x['installed'] for x in r)} ({sum(x['installed'] for x in r) / len(r):.0%})",
        "helper called before install": lambda r: sum(x["helper_before_install"] for x in r),
        "failed edits / edits": lambda r: f"{sum(x['failed_edits'] for x in r)}/{sum(x['edits'] for x in r)}",
        "same edit failed twice running": lambda r: sum(x["repeated_failed_edits"] for x in r),
        "verification tried after last edit": lambda r: sum(x["verify_tried"] for x in r),
        "  and the last one passed": lambda r: f"{sum(x['verified'] for x in r)} ({sum(x['verified'] for x in r) / len(r):.0%})",
        "  resolved when it passed": lambda r: f"{sum(x['verified'] and x['resolved'] for x in r)}/{sum(x['verified'] for x in r)}",
        "  resolved when it failed": lambda r: f"{sum(x['verify_failed_last'] and x['resolved'] for x in r)}/{sum(x['verify_failed_last'] for x in r)}",
        "  resolved when none was tried": lambda r: f"{sum(not x['verify_tried'] and x['resolved'] for x in r)}/{sum(not x['verify_tried'] for x in r)}",
        "`check` without a test target": lambda r: sum(x["checks_without_target"] for x in r),
        "tool calls, median": lambda r: median(x["tool_calls"] for x in r),
        "runs at the call limit": lambda r: sum(x["tool_calls"] >= LIMIT for x in r),
        "minutes, median / max": lambda r: f"{median(x['minutes'] for x in r):.1f} / {max(x['minutes'] for x in r):.1f}",
        "runs over 8 minutes": lambda r: sum(x["minutes"] > 8 for x in r),
        "cost, dollars": lambda r: f"{sum(x['cost'] for x in r):.2f}",
        "ended by a broken reply": lambda r: sum(x["broken_reply"] for x in r),
        "other errors": lambda r: sum(bool(x["error"]) and not x["broken_reply"] for x in r),
        "lost replies, retried": lambda r: sum(x["lost_calls"] for x in r),
        "failed requests": lambda r: sum(x["http_errors"] for x in r),
        "replies from another provider": lambda r: f"{sum(x['other_provider'] for x in r) / max(1, sum(x['replies'] for x in r)):.1%}",
    }
    for repo in sorted({t.rsplit("_", 1)[0] for t in common}):
        lines[f"resolved, {repo}"] = lambda r, repo=repo: f"{sum(x['resolved'] for x in r if x['repo'] == repo)}/{sum(x['repo'] == repo for x in r)}"
    print(f"\n{'on the common tasks':38}" + "".join(f"{a:>18}" for a in arms))
    for label, f in lines.items():
        print(f"{label:38}" + "".join(f"{str(f([arms[a][t] for t in common])):>18}" for a in arms))

    for pair in args.pair:
        x, y = pair.split(":")
        both = sorted(set(arms[x]) & set(arms[y]))
        sound = [t for t in both if not arms[x][t]["broken_reply"] and not arms[y][t]["broken_reply"]]
        for tasks, note in ((both, ""), (sound, " without runs ended by a broken reply")):
            a, b = [arms[x][t]["resolved"] for t in tasks], [arms[y][t]["resolved"] for t in tasks]
            gained, lost = [t for t, p, q in zip(tasks, a, b) if q > p], [t for t, p, q in zip(tasks, a, b) if p > q]
            score, boot = intervals(a, b)
            print(f"\n{x} -> {y} on {len(tasks)} tasks{note}: {sum(a)} -> {sum(b)}, difference {(sum(b) - sum(a)) / len(tasks):+.1%}"
                  f"\n  wins {len(gained)}, losses {len(lost)}, exact McNemar p = {mcnemar(len(gained), len(lost)):.3f}"
                  f"\n  95% interval: Agresti-Min [{score[0]:+.1%}, {score[1]:+.1%}], bootstrap [{boot[0]:+.1%}, {boot[1]:+.1%}]")
            if not note:
                print(f"  gained: {' '.join(gained)}\n  lost:   {' '.join(lost)}")
    if args.matrix:
        with args.matrix.open("w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["task", "gold_files"] + [f"{a}_{c}" for a in arms for c in ("outcome", "first_edit", "verified")])
            for t in sorted(set().union(*arms.values())):
                row = [t, len(gold[t])]
                for a in arms.values():
                    r = a.get(t)
                    kind = "not_run" if not r else "resolved" if r["resolved"] else "empty" if r["empty"] else \
                        "wrong_patch" if r["right_file_wrong_patch"] else "wrong_file"
                    row += [kind, r and r["first_edit"], r and int(r["verified"])]
                out.writerow(row)
    if args.json:
        args.json.write_text(json.dumps({a: list(v.values()) for a, v in arms.items()}, indent=1))


if __name__ == "__main__":
    main()

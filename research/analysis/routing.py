"""Would choosing a workflow from observable issue features have helped? Uses saved outcomes only.

  python research/analysis/routing.py RUN_DIR

For each pair of saved agents and each feature, the rule "agent X when the feature holds, else Y" is
chosen on all repositories but one and scored on the one left out.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path
import re
import statistics
import sys


def features(text: str) -> dict[str, bool]:
    symbols = set(re.findall(r"`[A-Za-z_][\w.]*(?:\(\))?`|\b[A-Za-z_]\w*\.[a-z_]\w+\(", text))
    return {
        "names a .py file": bool(re.search(r"[\w/]+\.py\b", text)),
        "names 3+ symbols": len(symbols) >= 3,
        "has traceback": "Traceback (most recent" in text or bool(re.search(r"^\w*Error: ", text, re.M)),
        "has code block": "```" in text,
        "long issue (>1500 chars)": len(text) > 1500,
        "asks for a feature": bool(re.search(r"\b(?:add|support|allow|implement|feature)\b", text.splitlines()[0], re.I)),
    }


def main() -> None:
    run = Path(sys.argv[1])
    issues = {t["instance_id"]: t["problem_statement"] for t in map(json.loads, Path(".cache/local-data/tasks.jsonl").open())}
    solved = {}
    for file in run.glob("*/*/task_results.jsonl"):
        solved.setdefault(file.parts[-3], {})[file.parts[-2]] = json.loads(file.read_text().splitlines()[0])["resolved"]
    tasks = sorted(set.intersection(*(set(v) for v in solved.values())))
    feats = {t: features(issues[t]) for t in tasks}
    print(f"{len(tasks)} tasks; best single agent {max(sum(v[t] for t in tasks) for v in solved.values())}; "
          f"oracle over {len(solved)} agents {sum(any(v[t] for v in solved.values()) for t in tasks)}")
    print(f"\n{'feature':26}{'n':>4}  resolved with / without it")
    for name in feats[tasks[0]]:
        yes = [t for t in tasks if feats[t][name]]
        no = [t for t in tasks if not feats[t][name]]
        print(f"{name:26}{len(yes):4}  " + "  ".join(
            f"{a} {statistics.mean(v[t] for t in yes):.2f}/{statistics.mean(v[t] for t in no):.2f}" for a, v in sorted(solved.items())))
    rules = [(x, y, f) for x, y in itertools.product(solved, repeat=2) for f in feats[tasks[0]]]
    score = lambda rule, ts: sum(solved[rule[0] if feats[t][rule[2]] else rule[1]][t] for t in ts)
    print(f"\nbest rule chosen on all tasks (optimistic): {max(score(r, tasks) for r in rules)}")
    total = 0
    for repo in ("fastapi", "rich", "requests"):
        held = [t for t in tasks if t.startswith(repo)]
        rest = [t for t in tasks if not t.startswith(repo)]
        best = max(rules, key=lambda r: score(r, rest))
        single = max(solved, key=lambda a: sum(solved[a][t] for t in rest))
        total += score(best, held)
        print(f"held out {repo:9} rule {best} {score(best, held)}/{len(held)}; best single agent ({single}) {sum(solved[single][t] for t in held)}/{len(held)}")
    print(f"held-out total with routing: {total}")


if __name__ == "__main__":
    main()

"""How often helper edits used the required markers, and what the rejected ones cost. Makes no model calls.

  python research/analysis/edit_format.py NAME=RUN_DIR/AGENT [...]     the first one is the reference for the split
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

from trajectories import FREE, HELPER, steps


def scan(run: Path) -> dict:
    trace = json.loads((run / f"traces/trace_{run.name}.json").read_text())
    row = {"resolved": json.loads((run / "task_results.jsonl").read_text().splitlines()[0])["resolved"],
           "read_skill": False, "marked": 0, "marked_ok": 0, "unmarked": 0, "unmarked_ok": 0, "bad_call": 0, "wasted": 0}
    for tool, args, output, ok in steps(trace):
        command = str(args.get("command", ""))
        row["read_skill"] |= tool == "load_skill" and ok
        row["bad_call"] += "not found.\\nAvailable tools" in output
        if f"{HELPER} edit" in command:
            kind = "marked" if "<<<<<<< SEARCH" in command and ">>>>>>> REPLACE" in command else "unmarked"
            row[kind] += 1
            row[kind + "_ok"] += ok
            row["wasted"] += not ok and tool not in FREE
    return row


arms = {}
for spec in sys.argv[1:]:
    name, _, path = spec.partition("=")
    arms[name] = {p.parent.name: scan(p.parent) for p in sorted(Path(path).glob("*/task_results.jsonl"))}
base = next(iter(arms))
for name, runs in arms.items():
    total = lambda key: sum(r[key] for r in runs.values())
    print(f"{name}: skill text read in {total('read_skill')}/{len(runs)} runs; edits with markers {total('marked_ok')}/{total('marked')} accepted, "
          f"without {total('unmarked_ok')}/{total('unmarked')}; calls lost to rejected helper edits {total('wasted')}; calls to a non-existent tool {total('bad_call')}")
    if name != base:
        for label, test in [("with a rejected unmarked edit", lambda r: r["unmarked"] > 0), ("without", lambda r: not r["unmarked"])]:
            tasks = [t for t in runs if t in arms[base] and test(runs[t])]
            wins = [t for t in tasks if runs[t]["resolved"] and not arms[base][t]["resolved"]]
            losses = [t for t in tasks if arms[base][t]["resolved"] and not runs[t]["resolved"]]
            print(f"   {label}: {len(tasks)} tasks, {base} {sum(arms[base][t]['resolved'] for t in tasks)}, {name} {sum(runs[t]['resolved'] for t in tasks)}; +{len(wins)} -{len(losses)}")

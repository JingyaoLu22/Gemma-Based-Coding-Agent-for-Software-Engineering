"""Counts model replies without a tool call, and the tokens that were billed but never delivered.

  python research/analysis/lost_calls.py RUN_DIR [AGENT ...]

Such a reply ends the model's turn. The harness then sends "Please continue", and gives up after three in a row.
"""
import collections
import json
from pathlib import Path
import statistics
import sys

run = Path(sys.argv[1])
for agent in sys.argv[2:] or sorted({p.parts[-3] for p in run.glob("*/*/task_results.jsonl")}):
    count, hidden, by_day = collections.Counter(), [], collections.defaultdict(collections.Counter)
    for result in (run / agent).glob("*/task_results.jsonl"):
        task = result.parent.name
        steps = json.loads((result.parent / f"traces/trace_{task}.json").read_text())["steps"]
        calls = [json.loads(line) for line in (result.parent / "calls.jsonl").open()]
        usage = {}
        for c in calls:
            u = c.get("usage") or {}
            usage[u.get("prompt_tokens"), u.get("completion_tokens")] = (u.get("completion_tokens_details") or {}).get("reasoning_tokens"), c["time"]
        submitted, lost = False, 0
        for step in steps:
            if step["source"] != "agent":
                continue
            names = [c["function_name"] for c in step.get("tool_calls") or []]
            count["replies"] += 1
            if not names and not submitted:
                lost += 1
                m = step.get("metrics") or {}
                reasoning, _ = usage.get((m.get("prompt_tokens"), m.get("completion_tokens")), (None, 0))
                if reasoning is not None:
                    hidden.append(m["completion_tokens"] - reasoning)
            submitted |= "submit_patch" in names
        count["no call"] += lost
        count["runs"] += 1
        count["runs affected"] += lost > 0
        count["runs ended by it"] += "without calling submit_patch" in (json.loads(result.read_text().splitlines()[0]).get("error") or "")
    print(f"{agent:26}", dict(count), f"rate {count['no call'] / max(1, count['replies']):.1%}",
          "median non-reasoning tokens", statistics.median(hidden) if hidden else None)

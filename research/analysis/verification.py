"""What the last verification of each run was, and how often the run was then resolved. Makes no model calls.

  python research/analysis/verification.py RUN_DIR/AGENT [...] [--show]

"fail then pass" means that a script or test which failed before the last source edit passed after it. That is the
evidence a reproduction gives; a check that passed all along only shows that nothing broke.
"""
from __future__ import annotations

import collections
import json
from pathlib import Path
import re
import sys

from compare import SCRATCH, edited_path, verification
from trajectories import HELPER, SHELL_WRITE, steps


def target(command: str) -> str:
    """The thing that was run, without options, so that two runs of the same script or test match."""
    found = re.search(r"[\w./-]+\.py(?:::[\w:\[\]-]+)?", command.replace(HELPER, ""))
    return found.group(0).split("::")[0] if found else re.sub(r"\s+", " ", command)[:300]


def kind(command: str) -> str:
    return "repository test" if re.search(r"\btests?/|\btest_\w+\.py", command) and "/tmp/" not in command else "own script"


def classify(run: Path) -> tuple[str, str, str]:
    trace = json.loads((run / f"traces/trace_{run.name}.json").read_text())
    before, after, edited = collections.defaultdict(set), [], False
    for tool, args, output, ok in steps(trace):
        command = str(args.get("command", ""))
        outcome = verification(command, output, ok)
        # A heredoc that writes a script and runs it is both a write and a check; the check is what matters here.
        if outcome is None and "/tmp" in command and re.search(r"python3?\s+\S*\.py|\bpytest\b", command) and HELPER not in command:
            outcome = ok and "Traceback (most recent" not in output and not re.search(r"\b\d+ failed\b", output)
        source_edit = tool in ("edit_file", "write_file") or f"{HELPER} edit" in command or SHELL_WRITE.search(command)
        if source_edit and ok and outcome is None and not SCRATCH.search(edited_path(tool, args, command)):
            for item, result, _ in after:
                before[item].add(result)
            edited, after = True, []
        elif outcome is not None:
            after.append((target(command), outcome, kind(command)))
            if not edited:
                before[target(command)].add(outcome)
                after = []
    if not edited:
        return "no source edit", "", ""
    if not after:
        return "not verified", "", ""
    good = [a for a in after if a[1]]
    shown = any(False in before[t] for t, ok_, _ in good)
    kinds = "+".join(sorted({k for _, ok_, k in good})) or "+".join(sorted({k for *_, k in after}))
    return ("last check passed" if after[-1][1] else "last check failed"), kinds, "fail then pass" if shown else "never seen failing"


def main() -> None:
    paths = [Path(a) for a in sys.argv[1:] if not a.startswith("--")]
    for agent in paths:
        table, names = collections.defaultdict(lambda: [0, 0]), collections.defaultdict(list)
        for result in sorted(agent.glob("*/task_results.jsonl")):
            resolved = json.loads(result.read_text().splitlines()[0])["resolved"]
            group = classify(result.parent)
            table[group][0] += resolved
            table[group][1] += 1
            names[group].append(result.parent.name + ("+" if resolved else "-"))
        print(f"\n{agent.name}")
        for group, (solved, n) in sorted(table.items(), key=lambda kv: -kv[1][1]):
            print(f"  {solved:3}/{n:<3} {solved / n:5.0%}  {', '.join(x for x in group if x)}")
            if "--show" in sys.argv:
                print("      ", " ".join(names[group]))


if __name__ == "__main__":
    main()

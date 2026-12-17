"""Puts helper edits that were rejected in finished runs through the current edit parser. Makes no model calls.

  python research/analysis/rejected_edits.py RUN_DIR/AGENT [...]

Only edits made before any successful edit count, because then the file is still the one in the snapshot.
"""
import collections
import json
from pathlib import Path
import re
import sys

from gate import source_of
from repo_tools import BLOCK, PLAIN
from trajectories import HELPER, SHELL_WRITE, steps

total = collections.Counter()
for agent in map(Path, sys.argv[1:]):
    count = collections.Counter()
    for file in sorted(agent.glob("*/traces/*.json")):
        task = file.parent.parent.name
        for tool, args, output, ok in steps(json.loads(file.read_text())):
            command = str(args.get("command", ""))
            if ok and (tool == "edit_file" or f"{HELPER} edit" in command or SHELL_WRITE.search(command)):
                break
            if f"{HELPER} edit" not in command or ok:
                continue
            found = re.search(r"swe_agent\.py edit (\S+)[^\n]*<<-?\s*(['\"]?)(\w+)\2[^\n]*\n(.*?)\n\3\s*(?:\n|$)", command, re.S)
            if not found:
                count["no complete heredoc, so nothing to parse"] += 1
                continue
            name, spec = found.group(1).removeprefix("/workspace/"), found.group(4) + "\n"
            pattern = BLOCK if BLOCK.search(spec) else PLAIN
            blocks = list(pattern.finditer(spec))
            if not blocks or pattern.sub("", spec).strip():
                count["still not a block"] += 1
                continue
            text = source_of(task, {name}).get(name)
            if text is None:
                count["file not in the snapshot"] += 1
                continue
            for block in blocks:
                if not block.group(1) or text.count(block.group(1)) != 1:
                    count["parsed, text not unique or not found"] += 1
                    break
                text = text.replace(block.group(1), block.group(2), 1)
            else:
                try:
                    compile(text, name, "exec")
                    count["accepted"] += 1
                except SyntaxError:
                    count["parsed, new source has a syntax error"] += 1
    print(agent.name, dict(count))
    total += count
print("all", dict(total), f"accepted {total['accepted']}/{sum(total.values())}")

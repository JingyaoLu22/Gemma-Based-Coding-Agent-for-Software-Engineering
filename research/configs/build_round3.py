"""Writes the two 40-call variants of round 3 to build/round3: `lean-40` from candidates/lean, `E12-40` from agent/.

Both get 40 calls, 6.5 minutes, 120 seconds per command and 80 turns. lean-40 also shows the exit code of pytest.
E12-40 drops the notes about the public repositories, which cannot help on hidden ones.
"""
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/round3"
LIMITS = {"max_time_minutes": 6.5, "max_tool_calls": 40, "max_turns": 80, "timeout_seconds": 120}


def replace(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def build(name: str, source: Path, changes: list[tuple[str, str]]) -> None:
    target = OUT / name
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    config = (target / "eval_config.yaml").read_text()
    for key, value in LIMITS.items():
        config, n = re.subn(rf"(?m)^(\s*{key}:).*$", rf"\1 {value}", config)
        assert n == 1, key
    (target / "eval_config.yaml").write_text(config)
    prompt = (target / "prompts/solver.md").read_text()
    for old, new in changes:
        prompt = replace(prompt, old, new)
    (target / "prompts/solver.md").write_text(prompt)


build("lean-40", ROOT / "research/candidates/lean", [
    ("You have 28 tool calls and 8 minutes.", "You have 40 tool calls and 6 minutes."),
    ("at most 8 calls", "at most 10 calls"),
    ("# 3. Edit by call 10", "# 3. Edit by call 12"),
    ("python3 -m pytest tests/test_MODULE.py -x -q 2>&1 | tail -15; git diff --stat",
     "python3 -m pytest tests/test_MODULE.py -x -q > /tmp/out.txt 2>&1; echo \"pytest exit $?\"; tail -15 /tmp/out.txt; git diff --stat"),
])
prompt = (ROOT / "agent/prompts/solver.md").read_text()
notes = prompt[prompt.index("## Repository notes"):prompt.index("## Hard rules")]
build("E12-40", ROOT / "agent", [("You have 28 tool calls.", "You have 40 tool calls and 6 minutes."), (notes, "")])

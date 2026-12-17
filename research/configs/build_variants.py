"""Writes one agent directory per experiment, each the evaluated agent (cc41e9e) plus a single change.

  python research/configs/build_variants.py OUT        # e.g. build/variants

The helper's variants are spliced from two sources, the original and the one in e10/, so that
E1 differs from E0 only in `find` and E2 only in `show` and the output limit.
"""
from __future__ import annotations

import ast
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL = "cc41e9e"
E10 = Path(__file__).with_name("e10")      # helper and skill text as they were evaluated; agent/ has moved on since
HELPER = "skills/repo-tools/scripts/repo_tools.py"


def original(path: str) -> str:
    return subprocess.run(["git", "show", f"{ORIGINAL}:agent/{path}"], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def segment(source: str, name: str) -> str:
    """Source of a function or of a RepoTools method, decorators included."""
    tree = ast.parse(source)
    nodes = tree.body + next(n for n in tree.body if isinstance(n, ast.ClassDef)).body
    node = next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == name)
    first = min([node.lineno] + [d.lineno for d in node.decorator_list])
    return "".join(source.splitlines(keepends=True)[first - 1:node.end_lineno])


def swap(target: str, donor: str, names: list[str], extra: dict[str, list[str]] | None = None) -> str:
    for name in names:
        new = segment(donor, name)
        for helper in (extra or {}).get(name, []):
            new = segment(donor, helper) + "\n" + new
        target = target.replace(segment(target, name), new, 1)
    ast.parse(target)
    return target


def setting(source: str, name: str, value: bool | int) -> str:
    result, n = re.subn(rf"^{name} = \w+$", f"{name} = {value}", source, flags=re.M)
    assert n == 1, name
    return result


def replace(text: str, pairs: list[tuple[str, str]]) -> str:
    for old, new in pairs:
        assert text.count(old) == 1, old[:60]
        text = text.replace(old, new)
    return text


# E5: 121 of 128 runs called the helper before installing it, and 26 never installed it.
SETUP = [(
    "Load the `repo-tools` skill and run its `scripts/setup.py` once, without an `args` parameter. The skill installs `python .git/swe_agent.py` in task-local git metadata. All later helper calls go through `run_command`, which accepts a single command string. Do not use skill array arguments. If setup fails, continue with built-in tools without repeated setup attempts.",
    "Your first tool call must be `run_skill_script` with `skill_name=\"repo-tools\"` and `file_path=\"scripts/setup.py\"`, and no other argument. It creates `.git/swe_agent.py`; before that call the file does not exist, and no shell command can create it. Skip `list_skills` and `load_skill`: every command is described here. All later helper calls go through `run_command`. If setup fails, continue with built-in tools.",
), ("2. Load/install the skill, locate", "2. Install the helper, locate")]
# E6: the median range request was 37 lines, and a third of all `show` calls followed another one on the same file.
READING = [(
    "It returns source definitions, candidate call sites and tests together. Narrow the search if needed; name matches do not establish actual call relationships.",
    "It returns the best-matching files, the source of the most relevant definitions, and related tests. Source shown there needs no second `show`. Name matches do not establish actual call relationships.",
), (
    "or `show PATH 80-140`. Read omitted source before editing.",
    "or `show PATH 80-240`. Ask for a whole function or a wide range at once: the output holds about 100 lines, and narrow ranges cost a call each. When `more` is true, continue from `next_start`. A long file or class also lists its definitions with line numbers.",
)]
CHECKING = [(
    "Import errors may be caused by your patch.",
    "When a test fails, `without_patch` gives its result on the original source: `passed` there means that your patch broke it. `restore` puts the source back to the best state that `check` has tested.",
)]
# E7: routing by what the issue states, decided by the model from observable features.
ROUTING = [(
    "## Workflow\n",
    "## Choose a route first\n"
    "- The issue names the file or the exact function, or includes a traceback into the library: skip the search. `show` that definition, edit, check.\n"
    "- The issue names public API but no location: one `find` with those names, then as above.\n"
    "- The issue only describes behaviour, or asks for a feature across several places: up to three `find` calls with different words, list every place to change, then edit them all before testing.\n\n"
    "## Workflow\n",
)]
DIRECT = """You are an expert Python engineer fixing one GitHub issue, alone, in the repository at `/workspace`. Hidden tests written by the maintainers grade your source changes.

You have 28 tool calls. An empty diff scores zero, so make the first source edit within 10 calls. Find code with `grep -rn` through `run_command`, read it with `sed -n '80,200p' PATH`, change it with `edit_file`, and run one targeted test file. Scratch files go in `/tmp`.
"""


def variants() -> dict[str, dict]:
    old = original(HELPER)
    new = (E10 / "repo_tools.py").read_text()
    quiet = setting(setting(new, "ADAPTIVE_WINDOWS", False), "COMPARE_BASELINE", False)
    prompt = original("prompts/solver.md")
    rest = prompt[prompt.index("## What the hidden tests expect"):]
    # The old `find` needs `files` and `excerpt`; the old `show` needs `excerpt`.
    retrieval = swap(quiet, old, ["show", "emit"], {"show": ["excerpt"]})
    rendering = swap(quiet, old, ["find"], {"find": ["files", "excerpt"]})
    adaptive = setting(new, "COMPARE_BASELINE", False)
    yaml = original("agent.yaml")
    current_skill = (E10 / "SKILL.md").read_text()
    full = {"helper": new, "skill": current_skill, "prompt": replace(prompt, SETUP + READING + CHECKING)}
    return {
        "E0-original": {},
        "E1-retrieval": {"helper": retrieval},
        "E2-rendering": {"helper": rendering},
        "E3-retrieval-rendering": {"helper": quiet},
        "E4-temperature-0.2": {"yaml": yaml.replace("temperature: 1.0", "temperature: 0.2")},
        "E4-temperature-0.6": {"yaml": yaml.replace("temperature: 1.0", "temperature: 0.6")},
        "E5-direct-setup": {"prompt": replace(prompt, SETUP)},
        "E6-adaptive-context": {"helper": adaptive, "prompt": replace(prompt, READING)},
        "E7-no-skill": {"prompt": DIRECT + "\n" + rest, "yaml": re.sub(r"skills:\n  - \S+\n", "", yaml)},
        "E7-routing": {"prompt": replace(prompt, SETUP + ROUTING)},
        "E8-E9-verify-recover": {"helper": setting(new, "ADAPTIVE_WINDOWS", False), "prompt": replace(prompt, CHECKING)},
        "E10-combined": full,
        # Runs whose first edit came by call 15 solved 38 of 53 tasks, later ones 15 of 50.
        "E11-combined-early-edit": full | {"helper": setting(new, "READS_BEFORE_EDIT", 7)},
    }


def write(target: Path, parts: dict) -> None:
    shutil.rmtree(target, ignore_errors=True)
    archive = subprocess.run(["git", "archive", ORIGINAL, "agent"], cwd=ROOT, capture_output=True, check=True).stdout
    target.mkdir(parents=True)
    subprocess.run(["tar", "-x", "--strip-components=1", "-C", str(target)], input=archive, check=True)
    for key, path in (("helper", HELPER), ("prompt", "prompts/solver.md"), ("yaml", "agent.yaml"), ("skill", "skills/repo-tools/SKILL.md")):
        if key in parts:
            (target / path).write_text(parts[key])


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for name, parts in variants().items():
        write(out / name, parts)
        print(name)
    # E12 is the current agent: E10 with the edit format repaired, the skill text read again, and the static patch check.
    shutil.rmtree(out / "E12-repaired", ignore_errors=True)
    shutil.copytree(ROOT / "agent", out / "E12-repaired", ignore=shutil.ignore_patterns("__pycache__"))
    print("E12-repaired")

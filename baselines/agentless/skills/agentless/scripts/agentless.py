"""Localization, repair and validation commands in the style of Agentless.

Without arguments, installs itself into the task's git metadata. The installed
copy prints the repository at increasing detail, stores candidate patches, and
selects one by regression tests and majority vote.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

MAX_OUTPUT_CHARS = 4800  # the harness truncates command output at 5,000 characters
CONTEXT_LINES = 10
MAX_TEST_FILES = 3
TEST_TIMEOUT_SECONDS = 35
SELECT_SECONDS = 150  # run_command stops a command after 180 seconds
CANDIDATE_DIR = Path(".git/agentless")
SECONDARY_DIRS = ("docs", "docs_src", "examples", "benchmarks", "scripts", "tools")
BLOCK = re.compile(r"^<{7} SEARCH\n(.*?)^={7}\n(.*?)^>{7} REPLACE[ \t]*$", re.MULTILINE | re.DOTALL)


def install() -> None:
    roots = [os.environ.get("PWD", ""), *os.environ.get("PYTHONPATH", "").split(os.pathsep), "/workspace"]
    root = next(Path(r) for r in roots if r and Path(r, ".git").is_dir())
    shutil.copy(__file__, root / ".git" / "agentless.py")
    print("Installed. Use: python3 .git/agentless.py files|skeleton|context|propose|select")


def is_test(path: str) -> bool:
    return any(part in ("test", "tests", "testing") for part in Path(path).parts) or Path(path).name.startswith("test_")


def tracked_python_files() -> list[str]:
    return subprocess.run(["git", "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout.splitlines()


# -------------------------------------------------------------- localization


def print_files() -> None:
    """Print library files by directory, collapsing secondary directories until the list fits."""
    by_directory = defaultdict(list)
    for path in tracked_python_files():
        if not is_test(path):
            by_directory[str(Path(path).parent)].append(Path(path).name)
    rows = {directory: f"{directory}/: {' '.join(names)}" for directory, names in by_directory.items()}
    order = sorted(
        rows,
        key=lambda directory: (Path(directory).parts[:1] in [(name,) for name in SECONDARY_DIRS], directory.count("/")),
    )
    while sum(len(row) + 1 for row in rows.values()) > MAX_OUTPUT_CHARS and order:
        directory = order.pop()
        rows[directory] = f"{directory}/: {len(by_directory[directory])} files"
    print("\n".join(rows.values())[:MAX_OUTPUT_CHARS])


def signatures(body: list[ast.stmt], lines: list[str], indent: str = "") -> Iterator[str]:
    for node in body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield f"{indent}{node.lineno}-{node.end_lineno} {lines[node.lineno - 1].strip()[:90]}"
        if isinstance(node, ast.ClassDef):
            yield from signatures(node.body, lines, indent + "  ")
        elif isinstance(node, ast.With) or isinstance(node, ast.If) and "__main__" not in ast.unparse(node.test):
            yield from signatures([*node.body, *getattr(node, "orelse", [])], lines, indent)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            handlers = [statement for handler in node.handlers for statement in handler.body]
            yield from signatures([*node.body, *handlers, *node.orelse, *node.finalbody], lines, indent)


def print_skeleton(paths: list[str]) -> None:
    rows = []
    for path in paths:
        if not Path(path).is_file():
            rows.append(f"### {path} does not exist yet")
            continue
        source = Path(path).read_text()
        lines = source.splitlines()
        rows += [f"### {path} ({len(lines)} lines)", *signatures(ast.parse(source).body, lines)]
    text = "\n".join(rows)
    print(text[:MAX_OUTPUT_CHARS])
    if len(text) > MAX_OUTPUT_CHARS:
        print("... cut off; run skeleton again with the remaining files")


def location_text(location: str) -> str:
    path, _, span = location.rpartition(":")
    path = path.removeprefix("/workspace/")
    if span == "new":
        return f"### {path} is a new file\n"
    try:
        start, end = (int(value) for value in span.split("-"))
        lines = Path(path).read_text().splitlines()
    except (OSError, ValueError) as error:
        return f"### {location}: {error}; give PATH:START-END\n"
    first, last = max(1, start - CONTEXT_LINES), min(len(lines), end + CONTEXT_LINES)
    if first > last:
        return f"### {path} has only {len(lines)} lines\n"
    return f"### {path}\n" + "".join(f"{number}|{lines[number - 1]}\n" for number in range(first, last + 1))


def print_context(locations: list[str]) -> None:
    """Print every location, each with an equal share of the output limit."""
    share = MAX_OUTPUT_CHARS // len(locations)
    for location in locations:
        text = location_text(location)
        if len(text) > share:
            text = text[:share].rsplit("\n", 1)[0] + "\n... cut off; ask for fewer lines here\n"
        print(text, end="")


# -------------------------------------------------------------------- repair


def line_starts(content: str, search: str) -> list[int]:
    """Offsets where SEARCH occurs starting at the beginning of a line."""
    offsets, start = [], content.find(search)
    while start != -1:
        if start == 0 or content[start - 1] == "\n":
            offsets.append(start)
        start = content.find(search, start + 1)
    return offsets


def parse_patch(patch: str) -> dict[str, str]:
    """Return the new content of every file the patch changes."""
    contents: dict[str, str] = {}
    for section in re.split(r"^### ", patch, flags=re.MULTILINE)[1:]:
        header, _, body = section.partition("\n")
        path = header.strip().strip("`").removeprefix("/workspace/").removeprefix("./")
        blocks = BLOCK.findall(body)
        if not blocks:
            raise ValueError(f"no complete SEARCH/REPLACE block for {path}")
        for search, replace in blocks:
            if not search.strip():
                if Path(path).exists() or path in contents:
                    raise ValueError(f"empty SEARCH is only for new files, but {path} exists")
                contents[path] = replace
                continue
            content = contents[path] if path in contents else Path(path).read_text()
            offsets = line_starts(content, search)
            if len(offsets) != 1:
                raise ValueError(f"SEARCH text starts a line {len(offsets)} times in {path}; it must match exactly once")
            contents[path] = content[: offsets[0]] + replace + content[offsets[0] + len(search) :]
    if not contents:
        raise ValueError("the patch has no `### path/to/file.py` section")
    contents = {path: text for path, text in contents.items() if not Path(path).exists() or Path(path).read_text() != text}
    if not contents:
        raise ValueError("the patch leaves every file unchanged")
    for path, content in contents.items():
        if is_test(path):
            raise ValueError(f"{path} is a test file; change source files only")
        if path.endswith(".py"):
            compile(content, path, "exec")
    return contents


def propose(patch: str) -> None:
    contents = parse_patch(patch)
    CANDIDATE_DIR.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=CANDIDATE_DIR, suffix=".json", delete=False) as stream:
        json.dump(contents, stream)
    print(f"Candidate stored. It changes: {', '.join(contents)}")


# ---------------------------------------------------------------- validation


def normalized(contents: dict[str, str]) -> str:
    """Describe a candidate so that formatting and comments do not split the vote."""
    return json.dumps(
        {path: ast.dump(ast.parse(text)) if path.endswith(".py") else text for path, text in sorted(contents.items())}
    )


def related_tests(changed: set[str]) -> list[str]:
    """Pick the test files that name a changed module, in the file name first and in the code second."""
    modules = {Path(path).parent.name if Path(path).stem == "__init__" else Path(path).stem for path in changed}
    ranked = []
    for path in tracked_python_files():
        if not Path(path).name.startswith("test_"):
            continue
        text = Path(path).read_text(errors="replace")
        by_name = any(module.strip("_") in Path(path).stem for module in modules)
        mentions = sum(text.count(module) for module in modules)
        if by_name or mentions:
            ranked.append((not by_name, -mentions, path))
    return [path for *_, path in sorted(ranked)[:MAX_TEST_FILES]]


def passing_tests(tests: list[str], seconds: float) -> set[str]:
    if not tests or seconds < 5:
        return set()
    with tempfile.TemporaryDirectory() as directory:
        report = Path(directory, "report.xml")
        command = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *tests]
        try:
            subprocess.run(command, capture_output=True, timeout=min(TEST_TIMEOUT_SECONDS, seconds))
        except subprocess.TimeoutExpired:
            return set()
        if not report.exists():
            return set()
        cases = ET.parse(report).getroot().iter("testcase")
        return {f"{case.get('classname')}::{case.get('name')}" for case in cases if len(case.findall("*")) == 0}


def write(contents: dict[str, str | None]) -> None:
    for path, content in contents.items():
        if content is None:
            Path(path).unlink(missing_ok=True)
        else:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(content)


def select() -> None:
    deadline = time.monotonic() + SELECT_SECONDS
    candidates = [json.loads(path.read_text()) for path in sorted(CANDIDATE_DIR.glob("*.json"))]
    if not candidates:
        raise ValueError("no candidate patch was stored")
    votes = defaultdict(list)
    for contents in candidates:
        votes[normalized(contents)].append(contents)
    groups = sorted(votes.values(), key=len, reverse=True)
    changed = {path for contents in candidates for path in contents}
    original = {path: Path(path).read_text() if Path(path).exists() else None for path in changed}
    tests = related_tests(changed)
    print(f"{len(candidates)} candidates, {len(groups)} distinct. Regression tests: {' '.join(tests) or 'none'}")
    best = groups[0][0]
    if len(groups) > 1 and tests:
        baseline = passing_tests(tests, deadline - time.monotonic())
        scored = []
        for group in groups:
            write(group[0])
            kept = len(baseline & passing_tests(tests, deadline - time.monotonic()))
            write(original)
            scored.append((kept, len(group), group[0]))
            print(f"- keeps {kept} of {len(baseline)} passing tests, {len(group)} vote(s): {', '.join(group[0])}")
        best = max(scored, key=lambda item: item[:2])[2]
    # Candidates that ran out of time score 0, so the tie is broken by the vote.
    write(best)
    print(f"Applied the best candidate to: {', '.join(best)}")


def main() -> int:
    if len(sys.argv) == 1:
        install()
        return 0
    parser = argparse.ArgumentParser(prog="agentless.py")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("files")
    commands.add_parser("skeleton").add_argument("paths", nargs="+")
    commands.add_parser("context").add_argument("locations", nargs="+", metavar="PATH:START-END")
    commands.add_parser("propose")
    commands.add_parser("select")
    args = parser.parse_args()
    try:
        if args.command == "files":
            print_files()
        elif args.command == "skeleton":
            print_skeleton(args.paths)
        elif args.command == "context":
            print_context(args.locations)
        elif args.command == "propose":
            propose(sys.stdin.read())
        else:
            select()
    except (OSError, ValueError, SyntaxError) as error:
        print(f"Error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

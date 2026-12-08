"""Agent-computer interface in the style of SWE-agent.

Without arguments, installs itself into the task's git metadata. The installed
copy views files through a moving window, searches with capped output, and
rejects edits that introduce a syntax error.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WINDOW_LINES = 100
WINDOW_CHARS = 4500  # the harness truncates command output at 5,000 characters
MAX_HITS = 50
STATE_FILE = Path(".git/aci_state.json")


def install() -> None:
    roots = [os.environ.get("PWD", ""), *os.environ.get("PYTHONPATH", "").split(os.pathsep), "/workspace"]
    root = next(Path(r) for r in roots if r and Path(r, ".git").is_dir())
    shutil.copy(__file__, root / ".git" / "aci.py")
    print("Installed. Use: python3 .git/aci.py COMMAND")


def repo_files(directory: str = ".") -> list[str]:
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", directory]
    names = subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines()
    return [name for name in names if Path(name).is_file()]


def matching_lines(path: str, text: str) -> list[tuple[int, str]]:
    lines = Path(path).read_text(errors="replace").splitlines()
    return [(number, line) for number, line in enumerate(lines, 1) if text in line]


def print_capped(rows: list[str]) -> None:
    """Print rows until the output budget is spent, then say how many were left out."""
    used = 0
    for index, row in enumerate(rows):
        used += len(row) + 1
        if used > WINDOW_CHARS:
            print(f"({len(rows) - index} more not shown; narrow the search)")
            return
        print(row)


def load_state() -> dict:
    if not STATE_FILE.exists():
        raise ValueError("no file is open; use `open PATH` first")
    return json.loads(STATE_FILE.read_text())


def show(path: str, first: int) -> None:
    lines = Path(path).read_text().splitlines()
    first = max(1, min(first, len(lines)))
    last, used = first - 1, 0
    window = []
    for number in range(first, min(first + WINDOW_LINES, len(lines) + 1)):
        row = f"{number}:{lines[number - 1]}"
        used += len(row) + 1
        if window and used > WINDOW_CHARS:
            break
        window.append(row)
        last = number
    STATE_FILE.write_text(json.dumps({"path": path, "first": first, "last": last}))
    print(f"[File: {path} ({len(lines)} lines total)]")
    print(f"({first - 1} more lines above)")
    print("\n".join(window))
    print(f"({len(lines) - last} more lines below)")


def open_file(path: str, line: int) -> None:
    show(path, line - WINDOW_LINES // 4)


def scroll(direction: int) -> None:
    state = load_state()
    show(state["path"], state["last"] + 1 if direction > 0 else state["first"] - WINDOW_LINES)


def find_file(name: str, directory: str) -> None:
    hits = [path for path in repo_files(directory) if fnmatch.fnmatch(Path(path).name, name)]
    print(f"Found {len(hits)} files matching {name!r} in {directory}")
    print_capped(hits[:MAX_HITS])


def search_dir(text: str, directory: str) -> None:
    counts = [(path, len(matching_lines(path, text))) for path in repo_files(directory)]
    counts = [(path, count) for path, count in counts if count]
    print(f"Found {sum(count for _, count in counts)} matches for {text!r} in {len(counts)} files")
    if len(counts) > MAX_HITS:
        print("Too many files; narrow the search.")
        return
    print_capped([f"{path} ({count} matches)" for path, count in counts])


def search_file(text: str, path: str | None) -> None:
    path = path or load_state()["path"]
    hits = matching_lines(path, text)
    print(f"Found {len(hits)} matches for {text!r} in {path}")
    print_capped([f"{number}:{line[:160]}" for number, line in hits[:MAX_HITS]])


def create(path: str) -> None:
    target = Path(path)
    if target.exists():
        raise ValueError(f"{path} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n")
    show(path, 1)


def syntax_error(path: str, source: str) -> str | None:
    if not path.endswith(".py"):
        return None
    try:
        compile(source, path, "exec")
    except SyntaxError as error:
        return f"line {error.lineno}: {error.msg}"
    return None


def edit(span: str, replacement: str, delete: bool) -> None:
    if not replacement and not delete:
        raise ValueError("no replacement text on stdin; to delete the lines, pass --delete")
    path = load_state()["path"]
    start, end = (int(value) for value in span.split(":"))
    original = Path(path).read_text()
    lines = original.splitlines(keepends=True)
    if not 1 <= start <= end <= len(lines):
        raise ValueError(f"line range {span} is outside {path} (1:{len(lines)})")
    if replacement and not replacement.endswith("\n"):
        replacement += "\n"
    updated = "".join([*lines[: start - 1], replacement, *lines[end:]])
    error = syntax_error(path, updated)
    if error and not syntax_error(path, original):
        raise ValueError(f"edit discarded, it introduces a syntax error at {error}")
    Path(path).write_text(updated)
    print("Edit applied. Check the indentation and look for duplicate lines.")
    show(path, start - 10)


def main() -> int:
    if len(sys.argv) == 1:
        install()
        return 0
    parser = argparse.ArgumentParser(prog="aci.py")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("open")
    command.add_argument("path")
    command.add_argument("line", type=int, nargs="?", default=1)
    commands.add_parser("goto").add_argument("line", type=int)
    commands.add_parser("scroll_down")
    commands.add_parser("scroll_up")
    for name in ("find_file", "search_dir"):
        command = commands.add_parser(name)
        command.add_argument("text")
        command.add_argument("directory", nargs="?", default=".")
    command = commands.add_parser("search_file")
    command.add_argument("text")
    command.add_argument("path", nargs="?")
    commands.add_parser("create").add_argument("path")
    command = commands.add_parser("edit")
    command.add_argument("span", metavar="START:END")
    command.add_argument("--delete", action="store_true", help="remove the lines when stdin is empty")
    args = parser.parse_args()
    actions = {
        "open": lambda: open_file(args.path, args.line),
        "goto": lambda: open_file(load_state()["path"], args.line),
        "scroll_down": lambda: scroll(1),
        "scroll_up": lambda: scroll(-1),
        "find_file": lambda: find_file(args.text, args.directory),
        "search_dir": lambda: search_dir(args.text, args.directory),
        "search_file": lambda: search_file(args.text, args.path),
        "create": lambda: create(args.path),
        "edit": lambda: edit(args.span, "" if args.delete else sys.stdin.read(), args.delete),
    }
    try:
        actions[args.command]()
    except (OSError, ValueError) as error:
        print(f"Error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

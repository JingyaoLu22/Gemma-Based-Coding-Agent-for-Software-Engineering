"""Python cells with file helpers, in the style of the OpenHands CodeAct agent.

Without arguments, installs itself into the task's git metadata. The installed
copy runs a cell from standard input with the helpers below already defined.
"""
from __future__ import annotations

import ast
import fnmatch
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

MAX_HITS = 50
MAX_SEARCH_CHARS = 4000  # the harness truncates command output at 5,000 characters


def install() -> None:
    roots = [os.environ.get("PWD", ""), *os.environ.get("PYTHONPATH", "").split(os.pathsep), "/workspace"]
    root = next(Path(r) for r in roots if r and Path(r, ".git").is_dir())
    shutil.copy(__file__, root / ".git" / "codeact.py")
    print("Installed. Use: python3 .git/codeact.py cell <<'END_OF_CELL'")


def find_file(pattern: str, directory: str = ".") -> list[str]:
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", directory]
    names = subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines()
    return [name for name in names if fnmatch.fnmatch(Path(name).name, pattern) and Path(name).is_file()]


def open_file(path: str, line: int = 1, context: int = 80) -> None:
    lines = Path(path).read_text().splitlines()
    first = max(1, line - context // 4)
    last = min(len(lines), first + context - 1)
    print(f"[{path}: lines {first}-{last} of {len(lines)}]")
    for number in range(first, last + 1):
        print(f"{number}|{lines[number - 1]}")


def print_hits(hits: list[str]) -> None:
    if not hits:
        return
    shown = []
    for hit in hits[:MAX_HITS]:
        if sum(len(row) + 1 for row in shown) + len(hit) > MAX_SEARCH_CHARS:
            break
        shown.append(hit)
    print("\n".join(shown))
    if len(shown) < len(hits):
        print(f"({len(hits) - len(shown)} more not shown; narrow the search)")


def search_file(text: str, path: str) -> None:
    lines = Path(path).read_text(errors="replace").splitlines()
    hits = [f"{path}:{number}: {line.strip()[:160]}" for number, line in enumerate(lines, 1) if text in line]
    if not hits:
        print(f"{path}: no match for {text!r}")
    print_hits(hits)


def search_dir(text: str, directory: str = ".") -> None:
    command = ["git", "grep", "--untracked", "-nIF", "-e", text, "--", directory]
    hits = subprocess.run(command, capture_output=True, text=True).stdout.splitlines()
    print(f"{len(hits)} matches for {text!r} in {directory}")
    print_hits([hit[:200] for hit in hits])


def write_checked(path: str, content: str) -> None:
    if path.endswith(".py"):
        compile(content, path, "exec")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(content)


def edit_file_by_replace(path: str, old: str, new: str) -> None:
    content = Path(path).read_text()
    count = content.count(old) if old else 0
    if count != 1:
        raise ValueError(f"`old` occurs {count} times in {path}; it must match exactly once")
    write_checked(path, content.replace(old, new))
    print(f"Edited {path}")
    open_file(path, content[: content.index(old)].count("\n") + 1, context=20 + new.count("\n"))


def insert_content_at_line(path: str, line: int, content: str) -> None:
    lines = Path(path).read_text().splitlines(keepends=True)
    if not 1 <= line <= len(lines) + 1:
        raise ValueError(f"line {line} is outside {path} (1-{len(lines) + 1})")
    lines.insert(line - 1, content if content.endswith("\n") else content + "\n")
    write_checked(path, "".join(lines))
    print(f"Edited {path}")
    open_file(path, line, context=20 + content.count("\n"))


def create_file(path: str, content: str) -> None:
    if Path(path).exists():
        raise ValueError(f"{path} already exists")
    write_checked(path, content)
    print(f"Created {path}")


HELPERS = (open_file, find_file, search_file, search_dir, edit_file_by_replace, insert_content_at_line, create_file)


def run_cell(source: str) -> None:
    """Run a cell and, like a notebook, print the value of a trailing expression."""
    namespace = {"__name__": "__main__", **{helper.__name__: helper for helper in HELPERS}}
    body = ast.parse(source, "<cell>").body
    result = ast.Expression(body.pop().value) if body and isinstance(body[-1], ast.Expr) else None
    exec(compile(ast.Module(body, type_ignores=[]), "<cell>", "exec", dont_inherit=True), namespace)
    if result is not None:
        value = eval(compile(result, "<cell>", "eval", dont_inherit=True), namespace)
        if value is not None:
            print(value)


def main() -> int:
    if len(sys.argv) == 1:
        install()
        return 0
    if sys.argv[1:] != ["cell"]:
        print("Usage: python3 .git/codeact.py cell <<'END_OF_CELL'")
        return 2
    sys.path.insert(0, os.getcwd())
    try:
        run_cell(sys.stdin.read())
    except Exception:
        print(traceback.format_exc(limit=-3))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

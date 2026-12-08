"""Code search over the syntax tree, in the style of AutoCodeRover.

Without arguments, installs itself into the task's git metadata. The installed
copy finds classes, methods and text, and reports each hit with its location.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import io
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT_CHARS = 4800  # the harness truncates command output at 5,000 characters
MAX_FULL_RESULTS = 3
MAX_LISTED_RESULTS = 20
MAX_LINES = 90
CONTEXT_LINES = 15
SECONDARY_DIRS = ("docs", "docs_src", "examples", "benchmarks", "scripts", "tools")


@dataclass
class Definition:
    path: str
    owner: str | None  # enclosing class, if any
    node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef

    @property
    def start(self) -> int:
        return min([self.node.lineno, *(decorator.lineno for decorator in self.node.decorator_list)])

    @property
    def location(self) -> str:
        name = f"{self.owner}.{self.node.name}" if self.owner else self.node.name
        return f"{self.path}:{self.start}-{self.node.end_lineno} {name}"


def install() -> None:
    roots = [os.environ.get("PWD", ""), *os.environ.get("PYTHONPATH", "").split(os.pathsep), "/workspace"]
    root = next(Path(r) for r in roots if r and Path(r, ".git").is_dir())
    shutil.copy(__file__, root / ".git" / "code_search.py")
    print("Installed. Use: python3 .git/code_search.py class|method|code|around ...")


def is_test(path: str) -> bool:
    return path.startswith("tests/") or "/tests/" in path or Path(path).name.startswith("test_")


def rank(path: str) -> int:
    """Library code first, then documentation and example code, then tests."""
    if is_test(path):
        return 2
    return 1 if Path(path).parts[0] in SECONDARY_DIRS else 0


def python_files(only: str | None) -> list[str]:
    """List the repository's Python files in the order of rank()."""
    if only:
        return [only]
    names = subprocess.run(["git", "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout.splitlines()
    return sorted((name for name in names if Path(name).is_file()), key=lambda name: (rank(name), name))


def read_lines(path: str) -> list[str]:
    return Path(path).read_text(errors="replace").splitlines()


def walk(path: str, body: list[ast.stmt], owner: str | None = None) -> Iterator[Definition]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield Definition(path, owner, node)
            yield from walk(path, node.body, node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield Definition(path, owner, node)
            yield from walk(path, node.body)
        elif isinstance(node, (ast.If, ast.With)):
            yield from walk(path, [*node.body, *getattr(node, "orelse", [])], owner)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            handlers = [statement for handler in node.handlers for statement in handler.body]
            yield from walk(path, [*node.body, *handlers, *node.orelse, *node.finalbody], owner)


def definitions(path: str) -> list[Definition]:
    try:
        return list(walk(path, ast.parse(Path(path).read_text(errors="replace")).body))
    except SyntaxError:
        return []


def print_code(path: str, start: int, end: int) -> None:
    lines = read_lines(path)
    if start > len(lines):
        print(f"{path} has only {len(lines)} lines")
        return
    start, end = max(1, start), min(end, len(lines))
    shown = min(end, start + MAX_LINES - 1)
    print("\n".join(f"{number}: {lines[number - 1]}" for number in range(start, shown + 1)))
    if shown < end:
        print(f"... continues to line {end}; use `around {path} {shown + CONTEXT_LINES}`")


def print_signature(definition: Definition) -> None:
    """Print a class header and its method signatures without their bodies."""
    lines = read_lines(definition.path)
    print(lines[definition.node.lineno - 1].strip())
    for member in definition.node.body:
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
            print(f"  {member.lineno}: {lines[member.lineno - 1].strip()}")


def report(hits: list[Definition], query: str) -> None:
    print(f"Found {len(hits)} result(s) for {query}")
    for hit in hits[:MAX_FULL_RESULTS]:
        print(f"\n<{hit.location}>")
        if isinstance(hit.node, ast.ClassDef):
            print_signature(hit)
        else:
            print_code(hit.path, hit.start, hit.node.end_lineno)
    for hit in hits[MAX_FULL_RESULTS:MAX_LISTED_RESULTS]:
        print(f"<{hit.location}>")


def search_class(name: str, path: str | None) -> None:
    found = [d for file in python_files(path) for d in definitions(file)]
    report([d for d in found if isinstance(d.node, ast.ClassDef) and d.node.name == name], f"class {name}")


def search_method(name: str, owner: str | None, path: str | None) -> None:
    found = [d for file in python_files(path) for d in definitions(file)]
    hits = [d for d in found if not isinstance(d.node, ast.ClassDef) and d.node.name == name]
    report([d for d in hits if owner in (None, d.owner)], f"method {name}")


def search_code(text: str, path: str | None) -> None:
    hits = []
    for file in python_files(path):
        lines = read_lines(file)
        numbers = [number for number, line in enumerate(lines, 1) if text in line]
        if not numbers:
            continue
        functions = [d for d in definitions(file) if not isinstance(d.node, ast.ClassDef)]
        for number in numbers:
            enclosing = [d.node.name for d in functions if d.start <= number <= d.node.end_lineno]
            hits.append(f"{file}:{number} ({enclosing[-1] if enclosing else 'module level'}): {lines[number - 1].strip()[:140]}")
    print(f"Found {len(hits)} line(s) containing {text!r}")
    print("\n".join(hits[:MAX_LISTED_RESULTS]))


def run(args: argparse.Namespace) -> None:
    if args.command == "class":
        search_class(args.query, args.file)
    elif args.command == "method":
        search_method(args.query, args.owner, args.file)
    elif args.command == "code":
        search_code(args.query, args.file)
    else:
        print_code(args.path, args.line - CONTEXT_LINES, args.line + MAX_LINES - CONTEXT_LINES)


def main() -> int:
    if len(sys.argv) == 1:
        install()
        return 0
    parser = argparse.ArgumentParser(prog="code_search.py")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("class", "method", "code"):
        command = commands.add_parser(name)
        command.add_argument("query")
        command.add_argument("--file")
        if name == "method":
            command.add_argument("--class", dest="owner")
    command = commands.add_parser("around")
    command.add_argument("path")
    command.add_argument("line", type=int)
    args = parser.parse_args()
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output):
            run(args)
    except OSError as error:
        print(f"Error: {error}")
        return 1
    text = output.getvalue()
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS].rsplit("\n", 1)[0] + "\n... cut off; narrow the search with --file or --class\n"
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

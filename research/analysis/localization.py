"""Localization benchmark: does `find` rank the files and functions that the reference patch changes?

Offline and free of model calls. Reference patches are read here only; nothing here is part of agent/.

  python research/analysis/localization.py REPOS [--traces RUN_DIR] [--json OUT]

REPOS holds each task's extracted snapshot as REPOS/<instance_id>. Two query sets are used:
  issue  up to eight identifiers, paths and quoted names taken from the issue text by fixed rules
  agent  the first `find` call that the model itself made in a saved run (needs --traces)
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
from pathlib import Path
import random
import re
import shlex
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
HELPER = "agent/skills/repo-tools/scripts/repo_tools.py"
ORIGINAL = "cc41e9e"  # The evaluated agent, before the retrieval change.
ONLY = dict.fromkeys(["definition", "bm25", "path", "phrase", "imports"], 0.0) | {"auxiliary": 1.0}


def load(name: str, text: str):
    path = Path(tempfile.mkdtemp()) / f"{name}.py"
    path.write_text(text)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gold_locations(patch: str, repo: Path, tools) -> tuple[set[str], set[tuple[str, str]], dict[str, set[int]]]:
    """Existing non-test Python files, innermost definitions and old line numbers the patch touches."""
    files, functions, lines = set(), set(), collections.defaultdict(set)
    current, number = None, 0
    for row in patch.splitlines():
        if row.startswith("--- "):
            name = row[4:].removeprefix("a/").split("\t")[0]
            usable = name.endswith(".py") and (repo / name).is_file() and not tools.test_path(name)
            current = name if usable else None
            files |= {name} if usable else set()
        elif row.startswith("+++ "):
            continue
        elif match := re.match(r"@@ -(\d+)", row):
            number = int(match.group(1))
        elif current and row.startswith("-"):
            lines[current].add(number)
            number += 1
        elif current and row.startswith("+"):
            lines[current].add(max(1, number - 1))  # An insertion belongs to the line before it.
        else:
            number += 1
    for name, touched in lines.items():
        definitions = tools.RepoTools.definitions((repo / name).read_text())[0]
        for line in touched:
            inside = [d for d in definitions if d["start"] <= line <= d["end"]]
            if inside:
                functions.add((name, min(inside, key=lambda d: d["end"] - d["start"])["symbol"]))
    return files, functions, lines


def issue_terms(text: str) -> list[str]:
    """Names an engineer would search for. Fixed rules, no tuning on the reference patches."""
    text = re.sub(r"https?://\S+|<!--.*?-->", " ", text, flags=re.S)
    found = re.findall(r"\b[\w./-]+/[\w.-]+\.py\b", text)
    found += [t for t in re.findall(r"`([^`\n]{2,60})`", text) if re.fullmatch(r"[A-Za-z_][\w.]*(?:\(\))?", t)]
    found += re.findall(r"\b(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*\b", text)
    found += re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b|\b[A-Z][a-z]+(?:[A-Z][a-z0-9]+)+\b", text)
    found = [t.removesuffix("()") for t in found if not re.search(r"\.(?:com|org|io|md|txt|toml|yml)$", t)]
    if not found:
        found = re.findall(r"[A-Za-z_]{4,}", text.splitlines()[0])
    return list(dict.fromkeys(found))[:8]


def agent_terms(trace: Path) -> list[str]:
    for step in json.loads(trace.read_text())["steps"] if trace.exists() else []:
        output = str((step.get("observation") or {}).get("content"))
        for call in step.get("tool_calls") or []:
            command = str((call.get("arguments") or {}).get("command", ""))
            match = re.search(r"swe_agent\.py find ([^|;&\n]+)", command)
            if match and "can't open file" not in output:
                try:
                    return shlex.split(match.group(1))
                except ValueError:
                    continue
    return []


def metrics(ranked: list[str], gold: set[str]) -> dict:
    position = next((i for i, p in enumerate(ranked, 1) if p in gold), None)
    return {f"R@{k}": len(gold & set(ranked[:k])) / len(gold) for k in (1, 3, 5)} | {"MRR": 1 / position if position else 0.0}


def seen_lines(result: dict) -> dict[str, set[int]]:
    """Line numbers of source visible in a find result."""
    seen = collections.defaultdict(set)
    for row in result.get("source", []):
        source = row.get("source") or ""
        for match in re.finditer(r"^(\d+): ", "\n".join(source) if isinstance(source, list) else source, re.M):
            seen[row["path"]].add(int(match.group(1)))
    return seen


def named_functions(result: dict) -> set[tuple[str, str]]:
    return {(row["path"], d["symbol"] if isinstance(d, dict) else d.split(" ")[0])
            for row in result.get("source", []) for d in row.get("definitions", [])}


def emitted(module, result: dict) -> tuple[dict, int]:
    import contextlib
    import io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        module.emit(result)
    return json.loads(buffer.getvalue()), len(buffer.getvalue())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", type=Path)
    parser.add_argument("--traces", type=Path)
    parser.add_argument("--tasks-file", type=Path, default=ROOT / ".cache/local-data/tasks.jsonl")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    show = subprocess.run(["git", "show", f"{ORIGINAL}:{HELPER}"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    full = show.replace("{'status': 'ok', 'source': source[:3],", "{'status': 'ok', 'ranking': [r['path'] for r in source], 'source': source[:3],")
    assert full != show
    old, new = load("old_tools", full), load("new_tools", (ROOT / HELPER).read_text())
    w = new.WEIGHTS
    variants = {
        "B lexical (phrase+path)": None,
        "C exact AST only": ONLY | {"definition": 1.0},
        "D BM25 only": ONLY | {"bm25": 1.0},
        "E hybrid, no priors": w | {"auxiliary": 1.0},
        "F hybrid + imports": w | {"imports": 0.3},
        "G hybrid (shipped)": w,
    }
    labels = ["A original", *variants, "H = G, size of A"]
    rows = []
    for line in args.tasks_file.open():
        task = json.loads(line)
        name = task["instance_id"]
        repo = args.repos / name
        files, functions, lines = gold_locations(task["patch"], repo, new)
        if not files:
            continue
        queries = {"issue": issue_terms(task["problem_statement"])}
        if args.traces:
            queries["agent"] = agent_terms(args.traces / name / f"traces/trace_{name}.json")
        for kind, terms in queries.items():
            if not terms:
                continue
            state = tempfile.mkdtemp()
            tools = {"old": old.RepoTools(repo, state=tempfile.mkdtemp()), "new": new.RepoTools(repo, state=state)}
            begin = time.perf_counter()
            tools["new"].index()
            build = time.perf_counter() - begin
            texts = {rel: text.casefold() for rel, text in tools["old"].files() if not new.test_path(rel)}

            def record(variant, ranked, **extra):
                rows.append({"task": name, "repo": name.rsplit("_", 1)[0], "query": kind, "variant": variant,
                             **metrics(ranked, files), **extra})

            for label, module in (("old", old), ("new", new)):
                begin = time.perf_counter()
                result = tools[label].find(terms)
                seconds = time.perf_counter() - begin
                ranking = result.pop("ranking", None)
                visible, size = emitted(module, result)
                seen, touched = seen_lines(visible), sum(map(len, lines.values()))
                shared = {"seconds": seconds, "chars": size, "build": build if label == "new" else 0.0,
                          "functions": len(functions & named_functions(visible)) / len(functions) if functions else None,
                          "coverage": sum(len(v & seen[p]) for p, v in lines.items()) / touched,
                          "truncated": bool(visible.get("truncated"))}
                if label == "old":
                    record("A original", ranking, **shared)
                    old_size = size
                else:
                    final = shared
            # Same characters as the original gave, so that a longer output cannot explain the gain.
            limit, new.OUTPUT_LIMIT = new.OUTPUT_LIMIT, max(1000, old_size)
            visible, size = emitted(new, tools["new"].find(terms))
            new.OUTPUT_LIMIT = limit
            seen = seen_lines(visible)
            matched = {"chars": size, "functions": len(functions & named_functions(visible)) / len(functions) if functions else None,
                       "coverage": sum(len(v & seen[p]) for p, v in lines.items()) / touched}
            hits = {rel: sum(text.count(t.casefold()) for t in terms) for rel, text in texts.items()}
            record("B lexical (phrase+path)", [p for p in sorted(hits, key=lambda p: (-hits[p], p)) if hits[p]])
            for variant, weights in variants.items():
                if weights:
                    ranked = [r["path"] for r in tools["new"].rank(terms, weights)[1] if not new.test_path(r["path"])]
                    record(variant, ranked, **(final if variant.startswith("G") else {}))
                    if variant.startswith("G"):
                        record("H = G, size of A", ranked, **matched)
    mean = lambda items, key: statistics.mean(v) if (v := [r[key] for r in items if r.get(key) is not None]) else float("nan")
    for kind in ("issue", "agent"):
        chosen = [r for r in rows if r["query"] == kind]
        if not chosen:
            continue
        print(f"\n{kind} queries, {len({r['task'] for r in chosen})} tasks")
        print(f"{'variant':26}{'R@1':>6}{'R@3':>6}{'R@5':>6}{'MRR':>6}{'macro MRR':>10}{'func':>6}{'lines':>6}{'chars':>6}{'sec':>6}{'build':>6}")
        for variant in labels:
            mine = [r for r in chosen if r["variant"] == variant]
            repos = sorted({r["repo"] for r in mine} - {"httpx"})
            macro = statistics.mean(mean([r for r in mine if r["repo"] == x], "MRR") for x in repos)
            print(f"{variant:26}" + "".join(f"{mean(mine, k):6.2f}" for k in ("R@1", "R@3", "R@5", "MRR")) + f"{macro:10.2f}"
                  f"{mean(mine, 'functions'):6.2f}{mean(mine, 'coverage'):6.2f}{mean(mine, 'chars'):6.0f}{mean(mine, 'seconds'):6.2f}{mean(mine, 'build'):6.2f}")
        for repo in ("fastapi", "rich", "requests"):
            print(f"  {repo:9}" + "  ".join(f"{v[:1]} {mean([r for r in chosen if r['variant'] == v and r['repo'] == repo], 'MRR'):.2f}" for v in labels[:-1]) + "  (MRR)")
        a = {r["task"]: r for r in chosen if r["variant"] == "A original"}
        g = {r["task"]: r for r in chosen if r["variant"].startswith("G")}
        h = {r["task"]: r for r in chosen if r["variant"].startswith("H")}
        print(f"  G vs A on reciprocal rank: {sum(g[t]['MRR'] > a[t]['MRR'] for t in a)} better, {sum(g[t]['MRR'] < a[t]['MRR'] for t in a)} worse")
        for label, other, key in (("G-A", g, "MRR"), ("G-A", g, "R@5"), ("G-A", g, "functions"), ("H-A", h, "functions"), ("H-A", h, "coverage")):
            deltas = [other[t][key] - a[t][key] for t in a if a[t][key] is not None]
            rng = random.Random(0)
            means = sorted(statistics.mean(rng.choices(deltas, k=len(deltas))) for _ in range(4000))
            print(f"  {label} {key:9} {statistics.mean(deltas):+.3f}  95% bootstrap interval [{means[100]:+.3f}, {means[3899]:+.3f}]")
    if args.json:
        args.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()

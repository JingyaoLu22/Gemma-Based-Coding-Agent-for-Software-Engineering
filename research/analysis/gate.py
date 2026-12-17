"""Runs the static patch check of the helper on submitted patches and on the reference patches. Makes no model calls.

  python research/analysis/gate.py RUN_DIR/AGENT [...]

Lines marked "look at" are hints, the others are faults that stop the code from running. A warning on a resolved run or on a reference patch is a false alarm.
"""
import collections
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent/skills/repo-tools/scripts"))
from repo_tools import faults  # noqa: E402
from trajectories import files_in  # noqa: E402

DATA = ROOT / ".cache/local-data"


def source_of(task: str, names: set[str]) -> dict[str, str]:
    """The files as they were, kept in a cache because unpacking a snapshot is slow."""
    cache = Path(tempfile.gettempdir(), "gate-cache", task)
    wanted = {n for n in names if not (cache / "files" / n).exists()}
    if wanted:
        for name, text in unpack(task, wanted).items():
            (cache / "files" / name).parent.mkdir(parents=True, exist_ok=True)
            (cache / "files" / name).write_text(text)
    return {n: (cache / "files" / n).read_text() for n in names if (cache / "files" / n).is_file()}


def unpack(task: str, names: set[str]) -> dict[str, str]:
    found = {}
    with tarfile.open(DATA / "snapshots" / f"{task}.tgz") as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            if name in names and member.isfile():
                found[name] = tar.extractfile(member).read().decode(errors="replace")
    return found


def check(task: str, patch: str) -> list[str]:
    names = {n for n in files_in(patch) if n.endswith(".py") and not n.startswith(("tests/", "docs"))}
    before = source_of(task, files_in(patch) - {"/dev/null"})
    with tempfile.TemporaryDirectory() as directory:
        for name, text in before.items():
            path = Path(directory, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        applied = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=directory, input=patch.rstrip("\n") + "\n", text=True, capture_output=True)
        if applied.returncode:
            return ["PATCH DID NOT APPLY " + applied.stderr.strip()[:100]]
        return [f"{name}: {f}" for name in sorted(names) if Path(directory, name).is_file()
                for f in faults(before.get(name), Path(directory, name).read_text(), name.endswith("__init__.py"))]


def report(label: str, items: list[tuple[str, bool, str]]) -> None:
    fired, kinds = collections.Counter(), collections.Counter()
    print(f"\n{label}")
    for task, good, patch in items:
        found = check(task, patch) if patch.strip() else []
        fired[good] += bool(found)
        for kind in {": ".join(f.split(": ")[1:3 if "look at" in f else 2]) for f in found}:
            kinds[kind, good] += 1
        if found:
            print("  ", "resolved  " if good else "unresolved", task, "|", "; ".join(found)[:260])
    total = collections.Counter(good for _, good, patch in items if patch.strip())
    print(f"   warned on {fired[False]}/{total[False]} unresolved patches and {fired[True]}/{total[True]} correct ones")
    for (kind, good), n in sorted(kinds.items()):
        print(f"     {kind:55} {'correct' if good else 'unresolved'} {n}")


if __name__ == "__main__":
    for agent in map(Path, sys.argv[1:]):
        runs = []
        for result in sorted(agent.glob("*/task_results.jsonl")):
            patch = result.parent / f"patches/{result.parent.name}.patch"
            runs.append((result.parent.name, json.loads(result.read_text().splitlines()[0])["resolved"], patch.read_text() if patch.exists() else ""))
        report(str(agent), runs)
    tasks = [json.loads(line) for line in (DATA / "tasks.jsonl").open()]
    report("reference patches", [(t["instance_id"], True, t["patch"]) for t in tasks])

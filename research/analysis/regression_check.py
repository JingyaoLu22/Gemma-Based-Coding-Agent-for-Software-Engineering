"""Would running related repository tests have exposed the wrong patches? Makes no model calls.

  .venv-harness/bin/python research/analysis/regression_check.py RUN_DIR/AGENT OUT.jsonl [--workers 3] [TASK ...]

For every submitted patch: search with the names of the changed definitions, take the first three related test files,
and run each with the helper's `check`, which repeats a failing one on the original source. Only the repository's
tests as they were before the reference change are used. An alarm is a test file that passes without the patch and not with it.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import re
import shlex
import tempfile
import time

from replay import ROOT, harness, install, prepare

HELPER = "cd /workspace && python .git/swe_agent.py"


def changed_names(patch: str) -> list[str]:
    """Definitions named in hunk headers or on changed lines, then the changed modules."""
    names = re.findall(r"^@@.*@@.*?(?:def|class) (\w+)", patch, re.M) + re.findall(r"^[+-]\s*(?:async )?(?:def|class) (\w+)", patch, re.M)
    modules = [Path(p).stem for p in re.findall(r"^\+\+\+ b/(\S+\.py)", patch, re.M)]
    return [n for n in dict.fromkeys(names + modules) if not n.startswith("__")][:6]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    from swegemma.harness.container_setup import apply_patch_in_container
    from swegemma.sandbox import sandbox_exec, sandbox_start, sandbox_stop

    docker, config, tasks = harness()
    done = {json.loads(line)["task"] for line in args.out.open()} if args.out.exists() else set()
    gate = asyncio.Semaphore(args.workers)

    async def one(run: Path) -> None:
        name, file = run.name, run / f"patches/{run.name}.patch"
        patch = file.read_text() if file.exists() else ""
        if name in done or args.ids and name not in args.ids or not patch.strip():
            return
        async with gate:
            row = {"task": name, "resolved": json.loads((run / "task_results.jsonl").read_text().splitlines()[0])["resolved"]}
            box = await sandbox_start(docker)
            try:
                await prepare(docker, config, box, tasks[name], ROOT / ".cache/local-data/snapshots" / f"{name}.tgz")
                await install(docker, box, ROOT / "agent")
                with tempfile.NamedTemporaryFile("w", suffix=".patch") as f:
                    f.write(patch)
                    f.flush()
                    await asyncio.to_thread(docker.copy_to, box, Path(f.name), "/tmp/")
                    code, out, err = await asyncio.to_thread(apply_patch_in_container, docker, box, f"/tmp/{Path(f.name).name}")
                if code:
                    raise RuntimeError(f"patch: {err or out}"[:200])
                terms = changed_names(patch)
                found = json.loads((await sandbox_exec(docker, box, f"{HELPER} find {' '.join(map(shlex.quote, terms))}", timeout=90)).stdout)
                row["terms"], row["tests"] = terms, []
                for test in found.get("related_tests", [])[:3]:
                    test = test if isinstance(test, str) else test.get("path")
                    start = time.perf_counter()
                    report = json.loads((await sandbox_exec(docker, box, f"{HELPER} check {shlex.quote(test)} --timeout 60", timeout=170)).stdout)["tests"]
                    row["tests"].append({"file": test, "with_patch": report["classification"], "without_patch": report.get("without_patch"),
                                         "seconds": round(time.perf_counter() - start, 1)})
            except Exception as exc:  # noqa: BLE001
                row["error"] = repr(exc)[:300]
            finally:
                await sandbox_stop(docker, box)
            with args.out.open("a") as out_file:
                out_file.write(json.dumps(row) + "\n")
            print(name, row["resolved"], [(t["with_patch"], t["without_patch"]) for t in row.get("tests", [])], row.get("error", ""), flush=True)

    await asyncio.gather(*(one(p.parent) for p in sorted(args.runs.glob("*/task_results.jsonl"))))


if __name__ == "__main__":
    asyncio.run(main())

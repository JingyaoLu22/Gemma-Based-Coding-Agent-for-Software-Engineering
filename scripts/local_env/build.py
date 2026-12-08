"""Build a local copy of the competition data in which every public task can be graded.

The competition data stays untouched. This writes .cache/local-data/ with:
  snapshots/, graphs/, embeddings/  links to the competition data
  tasks.jsonl        the competition's tasks, with the test fields config.json changes and
                     without the tasks it excludes
  wheels/            the competition wheels plus the packages they leave out (add_packages)
  wheels-local/      other versions (all_versions) and packages for one repository (repos)
  downloads/         a cache of everything fetched from PyPI
  sandbox/setup.py   the competition's setup script with sandbox_fixes.py appended
  Dockerfile         the competition sandbox image plus /wheels and /wheels-local
and builds that image as swebench-sandbox:local. The harness injects the newest version of
every package in wheels/ into every container, so wheels/ never gets a newer version of a
package the competition has. Everything else goes to wheels-local/, which only
sandbox_fixes.py installs from, for the tasks that need it.

Usage: .venv-harness/bin/python scripts/local_env/build.py [--no-image]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / ".cache/reference-data"
TARGET = ROOT / ".cache/local-data"
CONFIG = Path(__file__).with_name("config.json")
BASE_IMAGE = "swebench-sandbox:latest"
LOCAL_IMAGE = "swebench-sandbox:local"
PYPI = "https://pypi.org/pypi/{}/json"


def norm(name: str) -> str:
    return "-".join(name.replace("_", "-").replace(".", "-").lower().split("-"))


def pypi(name: str) -> dict:
    with urllib.request.urlopen(PYPI.format(name), timeout=60) as response:
        return json.load(response)


def wheel_for_py313(files: list[dict]) -> dict | None:
    """The release file to use on CPython 3.13 / Linux x86_64, preferring a pure-Python wheel."""
    wheels = [f for f in files if f["filename"].endswith(".whl") and not f.get("yanked")]
    pure = [f for f in wheels if f["filename"].endswith(("-py3-none-any.whl", "-py2.py3-none-any.whl"))]
    linux = [f for f in wheels if "manylinux" in f["filename"] and "x86_64" in f["filename"]]
    native = [f for f in linux if "-cp313-cp313-" in f["filename"]]
    stable_abi = [f for f in linux if "-abi3-" in f["filename"] and "-cp3" in f["filename"]]
    return (pure or native or stable_abi or [None])[0]


def fetch(spec: str, dest: Path) -> Path:
    """Download the py3.13 wheel for "name" (newest release) or "name==version" into dest.

    A pure-Python release published only as source is packed into a wheel; see wheel_from_sdist."""
    name, _, version = spec.partition("==")
    data = pypi(name)
    version = version or data["info"]["version"]
    files = data["releases"].get(version, [])
    chosen = wheel_for_py313(files)
    if chosen is not None:
        download(chosen, dest)
        return dest / chosen["filename"]
    sdists = [f for f in files if f["filename"].endswith(".tar.gz") and not f.get("yanked")]
    if not sdists:
        sys.exit(f"no wheel or source for {name} {version}")
    download(sdists[0], dest)
    return wheel_from_sdist(dest / sdists[0]["filename"], dest)


def wheel_from_sdist(sdist: Path, dest: Path) -> Path:
    """Pack a pure-Python source release into a wheel without running its setup script.

    Copies the packages its egg-info lists in top_level.txt and uses PKG-INFO as the metadata.
    Refuses releases with C, C++ or Cython sources, which need a real build."""
    import base64
    import hashlib
    import zipfile

    with tarfile.open(sdist) as archive:
        members = {m.name: m for m in archive.getmembers() if m.isfile()}
        root = sdist.name[: -len(".tar.gz")]

        def read(name: str) -> bytes:
            return archive.extractfile(members[name]).read()

        tops_file = next(
            (n for n in members if n.startswith(f"{root}/") and n.count("/") == 2 and n.endswith(".egg-info/top_level.txt")),
            None,
        )
        if tops_file is None or f"{root}/PKG-INFO" not in members:
            sys.exit(f"{sdist.name}: no PKG-INFO or top_level.txt; cannot pack it without building")
        tops = [t for t in read(tops_file).decode().split() if t]
        files = {}
        for name in members:
            rel = name[len(root) + 1 :]
            if rel.split("/", 1)[0] not in tops or ".." in rel.split("/") or rel.endswith(".DS_Store"):
                continue
            if rel.endswith((".c", ".cpp", ".pyx", ".h")):
                sys.exit(f"{sdist.name}: has compiled sources ({rel}); cannot pack it without building")
            files[rel] = read(name)
        if not any(rel.endswith(".py") for rel in files):
            sys.exit(f"{sdist.name}: found no Python files for {tops}")
        metadata = read(f"{root}/PKG-INFO")

    dist, _, version = root.rpartition("-")
    dist = dist.replace("-", "_").replace(".", "_")
    info = f"{dist}-{version}.dist-info"
    files[f"{info}/METADATA"] = metadata
    files[f"{info}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: local_env/build.py\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    record = []
    for rel, data in sorted(files.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{rel},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    target = dest / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for rel, data in sorted(files.items()):
            out.writestr(rel, data)
    return target


def snapshot_commit(snapshot: Path) -> str:
    """The commit a task snapshot is checked out at, read from its .git without running git."""
    with tarfile.open(snapshot) as archive:
        def read(name: str) -> str | None:
            for prefix in ("./", ""):
                try:
                    member = archive.extractfile(prefix + name)
                except KeyError:
                    continue
                if member is not None:
                    return member.read().decode().strip()
            return None

        head = read(".git/HEAD") or ""
        if not head.startswith("ref: "):
            return head
        ref = head[len("ref: "):]
        commit = read(f".git/{ref}")
        if commit:
            return commit
        for line in (read(".git/packed-refs") or "").splitlines():
            if line.endswith(" " + ref):
                return line.split()[0]
    sys.exit(f"cannot find the commit of {snapshot}")


def download(file: dict, dest: Path) -> None:
    target = dest / file["filename"]
    if not target.exists():
        with urllib.request.urlopen(file["url"], timeout=120) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)


def version_key(text: str):
    from packaging.version import InvalidVersion, Version
    try:
        return Version(text)
    except InvalidVersion:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-image", action="store_true", help="skip building the Docker image")
    args = parser.parse_args()
    config = json.loads(CONFIG.read_text())

    TARGET.mkdir(parents=True, exist_ok=True)
    for name in ("snapshots", "graphs", "embeddings"):
        link = TARGET / name
        if not link.is_symlink():
            link.symlink_to(SOURCE / name)

    # Tasks are copied as they are, except for the test fields set in config.json's "tasks"
    # and the tasks it excludes.
    task_fixes = config["tasks"]
    task_fields = ("FAIL_TO_PASS", "PASS_TO_PASS")
    known_keys = {"why", "exclude", "deselect", "pin", "filterwarnings", *task_fields}
    for task_id, fix in task_fixes.items():
        if "why" not in fix or set(fix) - known_keys:
            sys.exit(f"config tasks.{task_id}: needs 'why'; allowed keys are {sorted(known_keys)}")
    lines, repo_of, base_commit_of = [], {}, {}
    for line in (SOURCE / "tasks.jsonl").read_text().splitlines():
        task = json.loads(line)
        repo_of[task["instance_id"]] = task["repo"]
        base_commit_of[task["instance_id"]] = task["base_commit"]
        fix = task_fixes.get(task["instance_id"], {})
        if fix.get("exclude"):
            continue
        for key in task_fields:
            if key in fix:
                task[key] = fix[key]
        lines.append(json.dumps(task))
    unknown = sorted(set(task_fixes) - set(repo_of))
    if unknown:
        sys.exit(f"config tasks names unknown tasks: {unknown}")
    unknown = sorted(set(config["repos"]) - set(repo_of.values()))
    if unknown:
        sys.exit(f"config repos names unknown repositories: {unknown}")
    (TARGET / "tasks.jsonl").write_text("\n".join(lines) + "\n")

    wheels = TARGET / "wheels"
    local_wheels = TARGET / "wheels-local"
    cache = TARGET / "downloads"
    for folder in (wheels, local_wheels):
        shutil.rmtree(folder, ignore_errors=True)
    for folder in (wheels, local_wheels, cache):
        folder.mkdir(exist_ok=True)
    for whl in SOURCE.glob("wheels/*.whl"):
        shutil.copy2(whl, wheels / whl.name)

    # Everything fetched by name is pinned, so that a rebuild gives the same environment.
    unpinned = [s for s in config["add_packages"]["packages"] if "==" not in s]
    unpinned += [s for fix in config["repos"].values() for s in fix.get("install", []) if "==" not in s]
    if unpinned:
        sys.exit(f"pin these as name==version in config.json: {unpinned}")
    add_packages = {norm(spec.partition("==")[0]): spec for spec in config["add_packages"]["packages"]}
    all_versions = {norm(name): low for name, low in config["all_versions"]["packages"].items()}
    date_pinned = config["date_pinned"]["packages"]
    release_dates: dict[str, dict[str, str]] = {}
    present = sorted({norm(w.name.split("-", 1)[0]) for w in wheels.glob("*.whl")})
    clash = sorted(set(add_packages) & set(present))
    if clash:
        sys.exit(f"add_packages are already in the competition wheels: {clash}")
    wanted = sorted(set(present) | set(add_packages) | set(all_versions))
    for name in wanted:
        data = pypi(name)
        releases = data["releases"]
        release_dates[name] = {
            version: min(f["upload_time"] for f in files)[:10] for version, files in releases.items() if files
        }
        if name in add_packages:
            path = fetch(add_packages[name], cache)
            shutil.copy2(path, wheels / path.name)
        if name in all_versions:
            low = version_key(all_versions[name])
            for version, files in releases.items():
                key = version_key(version)
                if key is None or key.is_prerelease or key < low:
                    continue
                chosen = wheel_for_py313(files)
                if chosen is not None and not (wheels / chosen["filename"]).exists():
                    download(chosen, cache)
                    shutil.copy2(cache / chosen["filename"], local_wheels / chosen["filename"])
        print(f"{name}: {len(release_dates[name])} releases", flush=True)

    # Packages for one repository only. In wheels/ every repository would get them.
    repos: dict[str, dict] = {}
    for repo, fix in config["repos"].items():
        files = []
        for spec in fix.get("install", []):
            name = norm(spec.partition("==")[0])
            if name in present:
                sys.exit(f"repos.{repo}: {name} is already in the competition wheels")
            path = fetch(spec, cache)
            shutil.copy2(path, local_wheels / path.name)
            files.append(path.name)
        pinned = [norm(n) for n in fix.get("date_pinned", [])]
        missing = sorted(set(pinned) - {norm(n) for n in all_versions})
        if missing:
            sys.exit(f"repos.{repo}: date_pinned packages need all_versions entries: {missing}")
        repos[repo] = {"install": files, "deselect": fix.get("deselect", []), "date_pinned": pinned}
        print(f"{repo}: {len(files)} packages, {len(repos[repo]['deselect'])} tests left out", flush=True)

    # Task fixes are looked up by commit inside the container, which does not know the task id,
    # so a fix would also apply to any other task built from the same commit.
    wheel_versions = {
        (norm(w.name.split("-")[0]), w.name.split("-")[1]) for w in [*wheels.glob("*.whl"), *local_wheels.glob("*.whl")]
    }
    commits: dict[str, dict] = {}
    for task_id, fix in task_fixes.items():
        for package, version in fix.get("pin", {}).items():
            if (norm(package), version) not in wheel_versions:
                sys.exit(f"tasks.{task_id}: no wheel for {package}=={version}; add it to all_versions")
        if any(key in fix for key in ("deselect", "pin", "filterwarnings")):
            sharing = sorted(t for t, c in base_commit_of.items() if c == base_commit_of[task_id] and t != task_id)
            if sharing:
                sys.exit(f"tasks.{task_id}: {sharing} have the same commit and would get this fix too")
            commit = snapshot_commit(SOURCE / "snapshots" / f"{task_id}.tgz")
            commits[commit] = {
                "task": task_id,
                "deselect": fix.get("deselect", []),
                "pin": {norm(k): v for k, v in fix.get("pin", {}).items()},
                "filterwarnings": fix.get("filterwarnings", []),
            }

    local_data = {
        "release_dates": release_dates,
        "date_pinned": [norm(n) for n in date_pinned],
        "repos": repos,
        "commits": commits,
        "pytest_plugin": Path(__file__).with_name("pytest_plugin.py").read_text(),
    }
    setup = (SOURCE / "sandbox/setup.py").read_text()
    entry = '\nif __name__ == "__main__":\n    main()\n'
    if setup.count(entry) != 1:
        sys.exit("unexpected entry point in the competition's setup.py")
    fixes = Path(__file__).with_name("sandbox_fixes.py").read_text()
    fixes = fixes.replace("@@LOCAL_DATA@@", json.dumps(local_data, sort_keys=True))
    (TARGET / "sandbox").mkdir(exist_ok=True)
    (TARGET / "sandbox/setup.py").write_text(setup.replace(entry, "\n") + fixes)
    subprocess.run([sys.executable, "-m", "py_compile", str(TARGET / "sandbox/setup.py")], check=True)
    # The plugin is generated inside each container; a syntax error there would break every task.
    marker = '{"deselect": [], "filterwarnings": []}  # @@CONFIG@@'
    plugin = local_data["pytest_plugin"]
    if plugin.count(marker) != 1:
        sys.exit("pytest_plugin.py must contain the @@CONFIG@@ line exactly once")
    compile(plugin.replace(marker, repr({"deselect": ["a::b"], "filterwarnings": ["error"]})), "pytest_plugin", "exec")

    # The harness caches the unpacked wheels by a fixed name; drop the cache so it picks up the new wheels.
    shutil.rmtree(ROOT / ".cache/tmp" / TARGET.name / "swegemma_sp_cache_v8", ignore_errors=True)
    (TARGET / "Dockerfile").write_text(
        f"FROM {BASE_IMAGE}\nCOPY wheels/ /wheels/\nCOPY wheels-local/ /wheels-local/\n"
    )
    (TARGET / ".dockerignore").write_text("*\n!wheels/\n!wheels-local/\n")
    print(f"{len(list(wheels.glob('*.whl')))} wheels in {wheels}, {len(list(local_wheels.glob('*.whl')))} in {local_wheels}")
    if not args.no_image:
        subprocess.run(
            ["docker", "build", "--platform", "linux/amd64", "-t", LOCAL_IMAGE, str(TARGET)], check=True
        )
        print(f"built {LOCAL_IMAGE}")


if __name__ == "__main__":
    main()

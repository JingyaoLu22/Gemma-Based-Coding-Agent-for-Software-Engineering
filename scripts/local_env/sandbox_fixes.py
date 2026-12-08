
# ---------------------------------------------------------------------------
# Local environment fixes, appended to the competition's sandbox/setup.py by
# scripts/local_env/build.py. They run inside every agent and grading container,
# after the harness has injected the newest version of every wheel.
#
# 1. The repository under test is imported from /workspace. The harness also
#    injects the released package of the same name (requests, httpx, ...), which
#    shadows a src/ layout, so the tests would not see the agent's changes.
# 2. A dependency whose injected version breaks the repository's own declared
#    constraint (e.g. starlette<0.51.0) is replaced.
# 3. Packages listed in date_pinned (such as starlette and pygments, or werkzeug
#    for requests only) get the version that was current at the task's commit.
# 4. A task's own pins (config.json "tasks") override rules 2 and 3.
# 5. Packages only one repository needs are installed from /wheels-local.
# 6. A small pytest plugin (pytest_plugin.py) leaves out the tests listed for
#    the task's commit or its repository and runs @pytest.mark.anyio async
#    tests, which the harness's -p no:anyio stops. The task's warning filters
#    are added only for grading, so the agent's own test runs do not see them.
# Replacements prefer the newest version released on or before the day of the
# task's commit (UTC, like the PyPI upload dates).
# ---------------------------------------------------------------------------
import datetime as _datetime
import json as _json
import shutil as _shutil
import zipfile as _zipfile

_LOCAL = _json.loads(r'''@@LOCAL_DATA@@''')
_PROTECTED = {"pip", "setuptools", "wheel", "pytest", "pluggy", "iniconfig", "packaging"}
_DESELECT_MODULE = "_local_deselect"
_LOCAL_WHEELS = Path("/wheels-local")  # versions and packages the harness must not inject everywhere

try:
    from pip._vendor.packaging.requirements import Requirement as _Requirement
    from pip._vendor.packaging.specifiers import SpecifierSet as _SpecifierSet
    from pip._vendor.packaging.version import InvalidVersion as _InvalidVersion
    from pip._vendor.packaging.version import Version as _Version
except ImportError:  # pragma: no cover
    from packaging.requirements import Requirement as _Requirement
    from packaging.specifiers import SpecifierSet as _SpecifierSet
    from packaging.version import InvalidVersion as _InvalidVersion
    from packaging.version import Version as _Version


def _version(text: str):
    try:
        return _Version(text)
    except _InvalidVersion:
        return None


def _task_commit(ws: Path) -> tuple[str, str, bool]:
    """Hash and UTC date (YYYY-MM-DD) of the task's commit, and whether this is the grading run.

    The harness runs this script once in the agent's container and twice in the grading container;
    only the last run, after the test patch is applied, finds its eval_baseline commit on top."""
    res = subprocess.run(
        ["git", "-C", str(ws), "log", "-n", "10", "--format=%H%x09%ct%x09%s"],
        capture_output=True, text=True, check=False,
    )
    grading = False
    for index, line in enumerate(res.stdout.splitlines()):
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        if parts[2].strip() == "eval_baseline":
            grading = grading or index == 0
            continue
        day = _datetime.datetime.fromtimestamp(int(parts[1]), _datetime.timezone.utc).strftime("%Y-%m-%d")
        return parts[0], day, grading
    return "", "9999-99-99", grading


def _wheels_by_dist() -> dict[str, dict[str, Path]]:
    """Wheels usable on CPython 3.13 in /wheels and /wheels-local: normalized name -> version -> path."""
    found: dict[str, dict[str, Path]] = {}
    for folder in (_LOCAL_WHEELS, WHEELS_DIR):  # /wheels wins when both have a version
        if not folder.exists():
            continue
        for filename in os.listdir(folder):
            info = parse_wheel_filename(filename)
            if info is None:
                continue
            if not (info["abi"] == "none" or "abi3" in info["abi"] or "cp313" in info["pyver"]):
                continue
            found.setdefault(info["normalized"], {})[info["version"]] = folder / filename
    return found


def _installed(sp: Path) -> dict[str, list[tuple[str, Path, bool]]]:
    """Installed distributions: normalized name -> [(version, dist-info dir, editable)]."""
    dists: dict[str, list[tuple[str, Path, bool]]] = {}
    for info_dir in sp.glob("*.dist-info"):
        name, _, version = info_dir.name[: -len(".dist-info")].rpartition("-")
        direct_url = info_dir / "direct_url.json"
        editable = direct_url.exists() and '"editable": true' in direct_url.read_text(errors="replace")
        dists.setdefault(normalize_pkg_name(name), []).append((version, info_dir, editable))
    return dists


def _top_levels(norm: str, version: str, wheels: dict[str, dict[str, Path]]) -> list[str]:
    path = wheels.get(norm, {}).get(version)
    if path:
        with _zipfile.ZipFile(path) as archive:
            tops = {name.split("/", 1)[0] for name in archive.namelist()}
        return sorted(t for t in tops if not t.endswith((".dist-info", ".data")))
    return [norm.replace("-", "_")]


def _remove(sp: Path, norm: str, version: str, info_dir: Path, wheels: dict[str, dict[str, Path]]) -> None:
    """Delete an injected distribution. The harness injects wheels without RECORD, so pip cannot uninstall them."""
    for top in _top_levels(norm, version, wheels):
        target = sp / top
        if target.is_dir():
            _shutil.rmtree(target, ignore_errors=True)
        elif target.exists():
            target.unlink()
    _shutil.rmtree(info_dir, ignore_errors=True)


def _poetry_spec(spec: str) -> str:
    spec = spec.strip()
    if spec.startswith("^"):
        base = spec[1:]
        nums = [int(p) for p in re.findall(r"\d+", base)[:3]] + [0, 0, 0]
        if nums[0] > 0:
            upper = f"{nums[0] + 1}.0.0"
        elif nums[1] > 0:
            upper = f"0.{nums[1] + 1}.0"
        else:
            upper = f"0.0.{nums[2] + 1}"
        return f">={base},<{upper}"
    if spec.startswith("~") and not spec.startswith("~="):
        base = spec[1:]
        nums = [int(p) for p in re.findall(r"\d+", base)[:2]] + [0, 0]
        return f">={base},<{nums[0]}.{nums[1] + 1}.0"
    return "" if spec == "*" else spec


def _declared(ws: Path) -> dict[str, object]:
    """Runtime requirements the repository declares: normalized name -> SpecifierSet."""
    specs: dict[str, object] = {}
    pyproject = ws / "pyproject.toml"
    if not pyproject.exists() or tomllib is None:
        return specs
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return specs
    for dep in data.get("project", {}).get("dependencies", []):
        try:
            req = _Requirement(dep)
        except Exception:
            continue
        if req.marker is None or req.marker.evaluate():
            specs[normalize_pkg_name(req.name)] = req.specifier
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    for name, value in poetry.items():
        if name == "python":
            continue
        if isinstance(value, dict):
            if value.get("optional"):
                continue
            value = value.get("version", "*")
        try:
            specs[normalize_pkg_name(name)] = _SpecifierSet(_poetry_spec(str(value)))
        except Exception:
            continue
    return specs


def _choose(norm, spec, date, wheels) -> str | None:
    """Newest available version that meets spec, preferring those released on or before date."""
    dates = _LOCAL["release_dates"].get(norm, {})
    candidates = []
    for text in wheels.get(norm, {}):
        version = _version(text)
        if version is None or version.is_prerelease:
            continue
        if spec is not None and not spec.contains(version, prereleases=False):
            continue
        candidates.append((version, text))
    dated = [c for c in candidates if dates.get(c[1], "9999-99-99") <= date]
    pool = dated or candidates
    return max(pool)[1] if pool else None


def _write_test_plugin(sp: Path, node_ids: list[str], filterwarnings: list[str]) -> None:
    """Install scripts/local_env/pytest_plugin.py with this task's settings (see that file)."""
    module = sp / f"{_DESELECT_MODULE}.py"
    info_dir = sp / "local_deselect-0.dist-info"
    marker = '{"deselect": [], "filterwarnings": []}  # @@CONFIG@@'
    source = _LOCAL["pytest_plugin"]
    if source.count(marker) != 1:
        raise RuntimeError("pytest_plugin.py has no @@CONFIG@@ line")
    config = {"deselect": sorted(node_ids), "filterwarnings": list(filterwarnings)}
    module.write_text(source.replace(marker, repr(config)))
    info_dir.mkdir(exist_ok=True)
    (info_dir / "METADATA").write_text("Metadata-Version: 2.1\nName: local-deselect\nVersion: 0\n")
    (info_dir / "entry_points.txt").write_text(f"[pytest11]\nlocal_deselect = {_DESELECT_MODULE}\n")


def local_fixes(ws: Path, repo: str) -> None:
    sp = find_site_packages_dir()
    if sp is None:
        return
    wheels = _wheels_by_dist()
    installed = _installed(sp)
    commit, date, grading = _task_commit(ws)
    task_fix = _LOCAL["commits"].get(commit, {})
    repo_fix = _LOCAL["repos"].get(repo, {})
    own = normalize_pkg_name(repo.rsplit("/", 1)[-1]) if repo else ""

    if own in installed:
        dists = installed.pop(own)
        for version, info_dir, editable in dists:
            if not editable:
                _remove(sp, own, version, info_dir, wheels)
                print(f"local-fix: removed released {own} {version}; tests import /workspace")
        # When the released wheel has the same version as the repository, its files land next to
        # the editable install's dist-info, which then looks editable. An editable install never
        # puts the package itself in site-packages, so any such folder is the released copy.
        if any(editable for _, _, editable in dists):
            tops = {t for version in wheels.get(own, {}) for t in _top_levels(own, version, wheels)}
            for top in sorted(tops):
                if (sp / top).is_dir():
                    _shutil.rmtree(sp / top, ignore_errors=True)
                    print(f"local-fix: removed released {own} files ({top}/); tests import /workspace")

    declared = _declared(ws)
    targets: dict[str, str | None] = dict(task_fix.get("pin", {}))
    for norm, spec in declared.items():
        if norm in targets:
            continue
        if norm in _PROTECTED or norm.startswith("pytest-") or norm == own or norm not in installed:
            continue
        current = [v for v, _, editable in installed[norm] if not editable]
        version = _version(current[0]) if current else None
        if version is not None and not spec.contains(version, prereleases=True):
            targets[norm] = _choose(norm, spec, date, wheels)
    for norm in _LOCAL["date_pinned"] + repo_fix.get("date_pinned", []):
        if norm in installed and norm not in targets:
            targets[norm] = _choose(norm, declared.get(norm), date, wheels)

    for norm, version in sorted(targets.items()):
        current = installed.get(norm, [])
        if version is None or [v for v, _, _ in current] == [version]:
            continue
        for old, info_dir, editable in current:
            if not editable:
                _remove(sp, norm, old, info_dir, wheels)
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--no-index", "--no-deps",
             str(wheels[norm][version])],
            capture_output=True, text=True, check=False,
        )
        status = "ok" if res.returncode == 0 else f"FAILED: {res.stderr.strip()[-300:]}"
        print(f"local-fix: {norm} {[v for v, _, _ in current]} -> {version} ({status})")

    extra = []
    for filename in repo_fix.get("install", []):
        info = parse_wheel_filename(filename)
        have = [v for v, _, _ in installed.get(info["normalized"], [])] if info else []
        if info is None or info["version"] not in have:
            extra.append(str(_LOCAL_WHEELS / filename))
    if extra:
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--no-index", "--no-deps", *extra],
            capture_output=True, text=True, check=False,
        )
        status = "ok" if res.returncode == 0 else f"FAILED: {res.stderr.strip()[-300:]}"
        print(f"local-fix: installed {len(extra)} packages for {repo} ({status})")

    _write_test_plugin(
        sp,
        task_fix.get("deselect", []) + repo_fix.get("deselect", []),
        task_fix.get("filterwarnings", []) if grading else [],
    )


def _local_args(args: list[str]) -> tuple[Path, str]:
    """Workspace and repository from the same arguments main() reads."""
    workspace, repo, i = None, "", 0
    while i < len(args):
        if args[i] in ("--workspace", "-w") and i + 1 < len(args):
            workspace, i = Path(args[i + 1]), i + 1
        elif not args[i].startswith("-") and not repo:
            repo = args[i]
        i += 1
    if workspace is None:
        workspace = Path("/workspace") if Path("/workspace").exists() else Path.cwd()
    return workspace, repo


if __name__ == "__main__":
    main()
    local_fixes(*_local_args(sys.argv[1:]))

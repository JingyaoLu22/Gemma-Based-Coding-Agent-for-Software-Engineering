"""pytest plugin that sandbox_fixes.py installs in every local sandbox (see scripts/local_env/).

- Leaves out the tests config.json lists for the task's commit or repository, and their
  parametrized cases. Test ids are taken relative to the repository root.
- Adds the task's extra warning filters (sandbox_fixes.py passes them only for grading).
- Runs async tests marked @pytest.mark.anyio. The harness always passes -p no:anyio, which
  turns off anyio's own pytest plugin, so without this such tests fail before they start
  ("async def functions are not natively supported"), with or without the reference patch.
"""
import functools
import inspect
import os

import pytest

# sandbox_fixes.py replaces the next line with the task's settings.
CONFIG = {"deselect": [], "filterwarnings": []}  # @@CONFIG@@


@functools.lru_cache(maxsize=None)
def _repo_root(directory: str) -> str:
    """The nearest directory at or above this one that holds .git."""
    path = directory
    while not os.path.exists(os.path.join(path, ".git")):
        parent = os.path.dirname(path)
        if parent == path:
            return directory
        path = parent
    return path


def _repo_id(item) -> str:
    """Test id relative to the repository root, as config.json lists it. pytest's own node ids are
    relative to its rootdir, which is tests/ in a repository with tests/pytest.ini, such as rich."""
    path = os.path.relpath(str(item.path), _repo_root(str(item.path.parent))).replace(os.sep, "/")
    _, sep, rest = item.nodeid.partition("::")
    return path + sep + rest


def _dropped(item) -> bool:
    node = _repo_id(item)
    return any(node == x or node.startswith(x + "[") for x in CONFIG["deselect"])


def pytest_configure(config):
    for spec in CONFIG["filterwarnings"]:
        config.addinivalue_line("filterwarnings", spec)


def pytest_collection_modifyitems(config, items):
    dropped = [item for item in items if _dropped(item)]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [item for item in items if not _dropped(item)]


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    func = pyfuncitem.obj
    if not (inspect.iscoroutinefunction(func) and pyfuncitem.get_closest_marker("anyio")):
        return None
    if pyfuncitem.config.pluginmanager.has_plugin("anyio"):
        return None  # anyio's own plugin is on and runs the test
    import anyio

    args = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}
    backend = args.get("anyio_backend", "asyncio")
    options = {}
    if isinstance(backend, tuple):
        backend, options = backend
    anyio.run(functools.partial(func, **args), backend=backend, backend_options=options)
    return True

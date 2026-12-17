"""Regression tests for the repo-tools helper. Run: python -m pytest tests/test_repo_tools.py"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "agent/skills/repo-tools/scripts/repo_tools.py"
spec = importlib.util.spec_from_file_location("repo_tools", SOURCE)
repo_tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repo_tools)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]

    def make(**files):
        for name, text in files.items():
            path = root / name.replace("__", "/")
            path = path.with_suffix(".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        subprocess.run([*git, "init", "-q"], cwd=root, check=True)
        subprocess.run([*git, "add", "-A"], cwd=root, check=True)
        subprocess.run([*git, "commit", "-qm", "base"], cwd=root, check=True)
        return repo_tools.RepoTools(root, state=tmp_path / "state")

    return make


def emitted(capsys, result):
    repo_tools.emit(result)
    text = capsys.readouterr().out
    assert len(text) <= repo_tools.OUTPUT_LIMIT + 1
    return json.loads(text)


def shown_numbers(result):
    return [int(row.split(":", 1)[0]) for row in result["source"].splitlines()]


CLIENT = "class Client:\n    def send(self, request):\n        return request\n"
BULK = "def send_all(x):\n    return x\n\ndef send_more(x):\n    return send_all(x)\n\n# send send send\n"


# Problem A: retrieval

def test_qualified_name_finds_the_method(repo):
    found = repo(client=CLIENT, bulk=BULK).find(["Client.send"])
    assert found["source"][0]["path"] == "client.py"
    assert found["source"][0]["definitions"][0].startswith("Client.send ")


def test_exact_name_beats_names_that_contain_it(repo):
    found = repo(client=CLIENT, bulk=BULK).find(["send"])
    assert [r["path"] for r in found["source"]] == ["client.py", "bulk.py"]


def test_module_qualified_function_and_call_syntax(repo):
    tools = repo(bulk=BULK, other="def send_all(x):\n    return 1\n")
    assert tools.find(["other.send_all()"])["source"][0]["path"] == "other.py"


def test_error_phrase_is_found(repo):
    tools = repo(a="def f():\n    raise ValueError('bad chunk size')\n", b="def bad():\n    chunk = size = 1\n")
    assert tools.find(["bad chunk size"])["source"][0]["path"] == "a.py"


def test_index_parses_only_what_changed(repo):
    tools = repo(client=CLIENT, bulk=BULK)
    tools.index()
    assert tools.parsed == 2
    tools.index()
    assert tools.parsed == 0
    path = tools.root / "client.py"
    before = path.stat()
    path.write_text(CLIENT.replace("send", "push"))  # Same size, and the mtime is put back.
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    tools.index()
    assert tools.parsed == 1
    assert tools.find(["Client.push"])["source"][0]["path"] == "client.py"


def test_index_follows_new_and_deleted_files_and_survives_corruption(repo):
    tools = repo(client=CLIENT, bulk=BULK)
    tools.index()
    (tools.root / "fresh.py").write_text("def brand_new():\n    pass\n")
    (tools.root / "bulk.py").unlink()
    assert tools.find(["brand_new"])["source"][0]["path"] == "fresh.py"
    assert "bulk.py" not in tools.index()
    (tools.state_dir / "index.json").write_text("{broken")
    assert tools.find(["Client.send"])["source"][0]["path"] == "client.py"


# Problem B: what was shown

def long_function(lines=79, width=50):
    return "def big():\n" + "".join(f'    value_{i:03d} = "{"x" * width}"\n' for i in range(lines))


def test_reported_range_is_the_displayed_range(repo, capsys):
    result = emitted(capsys, repo(long=long_function()).show("long.py", "big"))
    numbers = shown_numbers(result)
    assert "truncated" not in result
    assert numbers == list(range(1, result["shown_end"] + 1))
    assert result["more"] is True and result["next_start"] == result["shown_end"] + 1


def test_continuation_covers_every_line_exactly_once(repo, capsys):
    tools = repo(long=long_function(200, 70))
    start, seen = 1, []
    while start:
        result = emitted(capsys, tools.show("long.py", f"{start}-201"))
        seen += shown_numbers(result)
        start = result.get("next_start")
    assert seen == list(range(1, 202))


def test_one_very_long_line_is_marked_and_passed(repo, capsys):
    tools = repo(wide='X = "' + "é\\\\" * 5000 + '"\nZ = 1\n')
    result = emitted(capsys, tools.show("wide.py", "1-2"))
    assert result["clipped_lines"] == [1] and result["next_start"] == 2
    assert "2: Z = 1" in emitted(capsys, tools.show("wide.py", "2-2"))["source"]


def test_narrow_range_grows_to_its_function_and_contains_the_request(repo):
    tools = repo(small="x = 1\n" * 90 + "def f():\n" + "    y = 2\n" * 30)
    result = tools.show("small.py", "100-104")
    assert (result["start"], result["shown_end"]) == (91, 121)


def test_long_class_comes_with_an_outline(repo, capsys):
    body = "".join(f"    def method_{i}(self):\n" + "        call(1, 2, 3)\n" * 30 for i in range(20))
    result = emitted(capsys, repo(big="class Big:\n" + body).show("big.py", "Big"))
    assert any("def method_19" in row for row in result["definitions"])
    assert shown_numbers(result)[-1] == result["shown_end"]


def test_find_output_fits_without_being_cut(repo, capsys):
    tools = repo(**{f"m{i}": long_function().replace("big", "target") for i in range(8)})
    assert "truncated" not in emitted(capsys, tools.find(["target"]))


def test_long_report_keeps_the_end_of_the_test_log(capsys):
    log = "progress\n" * 2000 + "E   AssertionError: the reason"
    result = emitted(capsys, {"status": "needs_attention", "tests": {"classification": "test_failure", "output_tail": log}})
    assert result["tests"]["classification"] == "test_failure"
    assert result["tests"]["output_tail"].endswith("the reason")


# Verification and recovery

ADD = "def add(a, b):\n    return a + b\n"
TESTS = "from calc import add, sub\n\ndef test_add():\n    assert add(1, 2) == 3\n\ndef test_sub():\n    assert sub(3, 1) == 2\n"


def with_tests(repo):
    return repo(calc=ADD + "\ndef sub(a, b):\n    return a + b\n", tests__test_calc=TESTS, conftest="")


def test_check_tells_a_regression_from_an_old_failure(repo):
    tools = with_tests(repo)
    path = tools.root / "calc.py"
    path.write_text(path.read_text().replace("return a + b", "return a * b", 1))
    regression = tools.check(["tests/test_calc.py::test_add"])["tests"]
    assert regression["without_patch"] == "passed" and "REGRESSION" in regression["meaning"]
    old = tools.check(["tests/test_calc.py::test_sub"])["tests"]
    assert old["without_patch"] == "test_failure" and "REGRESSION" not in old["meaning"]


def test_restore_returns_to_the_best_tested_state(repo):
    tools = with_tests(repo)
    path = tools.root / "calc.py"
    good = ADD + "\ndef sub(a, b):\n    return a - b\n"
    path.write_text(good)
    assert tools.check(["tests/test_calc.py"])["tests"]["classification"] == "passed"
    path.write_text(good.replace("a + b", "a * b"))
    (tools.root / "extra.py").write_text("x = 1\n")
    assert tools.check(["tests/test_calc.py"])["tests"]["classification"] == "test_failure"
    tools.restore()
    assert path.read_text() == good and not (tools.root / "extra.py").exists()
    assert (tools.state_dir / "before-restore/extra.py").exists()


def test_rejected_edit_shows_the_closest_text(repo):
    tools = repo(calc=ADD)
    with pytest.raises(ValueError, match=r"2:     return a \+ b"):
        tools.edit("calc.py", "<<<<<<< SEARCH\n    return a+b\n=======\n    return 1\n>>>>>>> REPLACE\n")
    assert (tools.root / "calc.py").read_text() == ADD


def test_reminder_stops_once_source_changed(repo, monkeypatch):
    monkeypatch.setattr(repo_tools, "READS_BEFORE_EDIT", 2)
    tools = repo(calc=ADD)
    assert "budget_note" not in tools.show("calc.py")
    assert "budget_note" in tools.show("calc.py")
    (tools.root / "calc.py").write_text(ADD + "x = 1\n")
    assert "budget_note" not in tools.find(["add"])


def test_bare_markers_are_accepted_like_the_documented_ones(repo):
    tools = repo(pkg__a="def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    tools.edit("pkg/a.py", "SEARCH\n    return 1\nREPLACE\n    return 10\nEND\nSEARCH\n    return 2\nREPLACE\n    return 20\n")
    assert (tools.root / "pkg/a.py").read_text() == "def f():\n    return 10\n\n\ndef g():\n    return 20\n"
    tools.edit("pkg/a.py", "<<<<<<< SEARCH\n    return 10\n=======\n    return 1\n>>>>>>> REPLACE\n")
    assert "return 1\n" in (tools.root / "pkg/a.py").read_text()


def test_bare_markers_still_need_a_unique_exact_match(repo):
    tools = repo(pkg__a="def f():\n    return 1\n\n\ndef g():\n    return 1\n")
    with pytest.raises(ValueError, match="occurs 2 times"):
        tools.edit("pkg/a.py", "SEARCH\n    return 1\nREPLACE\n    return 2\n")


def test_malformed_edit_shows_the_format(repo):
    tools = repo(pkg__a="x = 1\n")
    for spec in ("", "x = 2\n", "SEARCH\nx = 1\n"):
        with pytest.raises(ValueError, match="<<<<<<< SEARCH"):
            tools.edit("pkg/a.py", spec)


def test_edit_and_check_warn_about_a_name_the_patch_left_undefined(repo):
    tools = repo(pkg__a="import os\n\n\ndef f():\n    return os.sep\n")
    result = tools.edit("pkg/a.py", "SEARCH\nimport os\n\nREPLACE\n\n")
    assert result["warnings"] == ["pkg/a.py: undefined name: os in f"]
    report = tools.check([])
    assert report["status"] == "needs_attention" and report["warnings"] == result["warnings"]


def test_hints_do_not_change_the_status_of_a_check(repo):
    tools = repo(pkg__a="x = 1\n")
    assert "look at" in tools.edit("pkg/a.py", "SEARCH\nx = 1\nREPLACE\nimport os\nx = 1\n")["warnings"][0]
    assert tools.check([])["status"] == "ok"

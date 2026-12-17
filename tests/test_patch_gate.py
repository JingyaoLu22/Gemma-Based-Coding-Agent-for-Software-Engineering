import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent/skills/repo-tools/scripts"))
from repo_tools import faults  # noqa: E402


def test_unchanged_file_has_no_faults_even_if_it_was_faulty():
    source = "import os\ndef f(a):\n    return missing\n"
    assert faults(source, source) == []


def test_syntax_error():
    assert faults("x = 1\n", "try:\nx = 1\n")[0].startswith("syntax error")


def test_undefined_name_after_a_removed_import():
    assert faults("import a\ndef f():\n    return a.b\n", "def f():\n    return a.b\n") == ["undefined name: a in f"]


def test_names_bound_anywhere_in_the_module_are_defined():
    after = "def f():\n    global late\n    late = 1\ndef g():\n    return late, __file__, [y for y in range(3)]\n"
    assert faults("", after) == []


def test_star_import_disables_the_undefined_name_rule():
    assert faults("", "from os import *\ndef f():\n    return getcwd()\n") == []


def test_local_that_hides_a_module():
    before = "import html\ndef f(x):\n    page = x\n    return page\n"
    after = "import html\ndef f(x):\n    html = html.escape(x)\n    return html\n"
    assert faults(before, after)[0] == "read before assignment, hides the module-level name: html in f"


def test_rebinding_before_use_is_fine():
    before = "import html\nhtml.x\ndef f(x):\n    return x\n"
    assert faults(before, "import html\nhtml.x\ndef f(x):\n    html = x\n    return html\n") == []


def test_parameter_that_hides_a_module():
    before = "def f(traceback):\n    return traceback\n"
    after = "import traceback\ndef f(traceback):\n    return traceback.walk_tb(traceback)\n"
    assert "parameter hides the imported module: traceback in f" in faults(before, after)


def test_new_parameter_that_does_nothing_is_a_hint():
    assert faults("def f(a):\n    return a\n", "def f(a, b=None):\n    return a\n") == ["look at: parameter is never used: b in f"]


def test_new_function_protocol_method_and_stub_may_ignore_parameters():
    assert faults("x = 1\n", "x = 1\ndef f(a):\n    return 1\n") == []
    assert faults("class A:\n    def __get__(self):\n        return 1\n", "class A:\n    def __get__(self, o):\n        return 1\n") == []
    assert faults("def f():\n    ...\n", "def f(a):\n    ...\n") == []


def test_unused_import_and_print():
    assert faults("x = 1\n", "import os\nx = 1\n") == ["look at: import is never used: os in module"]
    assert faults("x = 1\n", "from a import b as b\nx = 1\n") == []
    assert faults("x = 1\n", "import os\nx = 1\n", package_init=True) == []
    assert faults("x = 1\n", "print('DEBUG')\nif __name__ == '__main__':\n    print(1)\n") == ["look at: print left in the code: print('DEBUG') in module"]

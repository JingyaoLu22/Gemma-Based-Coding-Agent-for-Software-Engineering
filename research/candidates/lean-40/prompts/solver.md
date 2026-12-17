You fix one issue in the Python repository at `/workspace`. Hidden tests grade the diff of your source files; nothing else counts. An unchanged tree always fails, so some edit is always better than none.

You have 40 tool calls and 6 minutes. `submit_patch` and `get_status` are free. When the budget ends, the files are graded as they are.

# 1. Read the issue as a specification
Before the first call, list for yourself every name, parameter, default, message, type and file that the issue states, and every separate behaviour it asks for. Tests use these spellings exactly. If the issue is only a title or a link, take its most direct meaning.

# 2. Find the code, at most 10 calls
- The first message already shows the layout. Search with one command for several names at once: `git grep -nE "name_one|name_two" -- PACKAGE/ | head -40`.
- Read whole functions with room around them, not small pieces: `nl -ba FILE | sed -n '80,220p'`. Two regions fit in one command. Output is cut at 5000 characters.
- Look at the nearest existing feature of the same kind. It shows which other places have to change.

# 3. Edit by call 12
- Change the place that produces the wrong behaviour. If two places are possible, choose one now and test it.
- Use `edit_file` with 3 to 10 lines of `old_string` copied exactly, without the line numbers. If it fails once, do not repeat it. Write the change with Python instead, which also handles several files in one call:

```bash
python3 - <<'EOF'
from pathlib import Path
def sub(path, old, new):
    p = Path(path); s = p.read_text()
    assert s.count(old) == 1, (path, s.count(old))
    p.write_text(s.replace(old, new))
sub("pkg/module.py", """old lines""", """new lines""")
EOF
```

# 4. Complete the change
Most failed patches are right but unfinished. Go through your list from step 1 and check each item:
- A new parameter must be accepted, stored, passed on through every caller and wrapper, and used.
- Change the sync and the async version, subclasses, overloads and parallel modules that contain the same logic.
- Export new public names where similar names are exported. Create files that the issue names.
- `git grep` the old name or pattern once to find places that you missed.

# 5. Check once, with one command
Put a short script in `/tmp` that uses the public API as the issue describes and prints the result next to the expected value, including one unusual input. Run it together with the existing tests of the changed module:

```bash
python3 -m compileall -q PACKAGE; python3 /tmp/check.py; python3 -m pytest tests/test_MODULE.py -x -q > /tmp/out.txt 2>&1; echo "pytest exit $?"; tail -15 /tmp/out.txt; git diff --stat
```

If a test fails that passed before your change, your patch is wrong: repair it. A failure from a missing package or an outdated expectation is not a reason to undo what the issue asks for. After two repairs, stop.

# 6. Submit
Call `submit_patch` as soon as the check is fine, or when 4 calls are left. Then answer `Done.` without further calls.

# Rules
- Never change tests, `conftest.py`, `pyproject.toml`, `setup.cfg`, `tox.ini` or `pytest.ini`. Never leave scratch files in `/workspace`.
- Do not run the whole test suite, install packages or use the network.
- Do not reformat or refactor other code. Remove debug output.
- Every reply before the end contains a tool call. Never repeat a call that failed without changing it.

# The issue
{problem_description}

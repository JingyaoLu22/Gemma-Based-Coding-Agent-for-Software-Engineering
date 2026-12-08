---
name: aci
description: Windowed file viewer, capped search and linted line editor for the coding-task sandbox.
---

Run `run_skill_script` with `skill_name="aci"` and `file_path="scripts/aci.py"` once, and omit `args`. It installs the commands as `.git/aci.py` in the task repository, outside the submitted patch. Use them afterwards through `run_command`.

Example edit of lines 10 to 12 in the open file:

```bash
python3 .git/aci.py edit 10:12 <<'END_OF_EDIT'
    if value is None:
        return default
END_OF_EDIT
```

An edit with no text on stdin is refused. To remove lines, use `python3 .git/aci.py edit 10:12 --delete`.

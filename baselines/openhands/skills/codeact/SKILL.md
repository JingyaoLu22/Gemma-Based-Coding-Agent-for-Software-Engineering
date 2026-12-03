---
name: codeact
description: Run Python cells with built-in helpers for viewing, searching and editing files in the coding-task sandbox.
---

Run `run_skill_script` with `skill_name="codeact"` and `file_path="scripts/codeact.py"` once, and omit `args`. It installs the cell runner as `.git/codeact.py` in the task repository, outside the submitted patch. Use it afterwards through `run_command`.

Example edit:

```bash
python3 .git/codeact.py cell <<'END_OF_CELL'
edit_file_by_replace(
    "pkg/module.py",
    old="    return value\n",
    new="    return value.strip()\n",
)
END_OF_CELL
```

An edit that introduces a syntax error is rejected and the file stays unchanged.

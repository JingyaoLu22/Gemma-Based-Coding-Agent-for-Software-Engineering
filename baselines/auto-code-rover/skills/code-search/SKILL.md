---
name: code-search
description: Search Python code by class, method and text, using the syntax tree instead of plain files.
---

Run `run_skill_script` with `skill_name="code-search"` and `file_path="scripts/code_search.py"` once, and omit `args`. It installs the search commands as `.git/code_search.py` in the task repository, outside the submitted patch. Use them afterwards through `run_command`.

Example of one search round:

```bash
python3 .git/code_search.py class Session; python3 .git/code_search.py method send --class Session
```

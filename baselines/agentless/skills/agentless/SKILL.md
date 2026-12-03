---
name: agentless
description: Commands for the fixed localization, repair and validation pipeline in the coding-task sandbox.
---

Run `run_skill_script` with `skill_name="agentless"` and `file_path="scripts/agentless.py"` once, and omit `args`. It installs the pipeline commands as `.git/agentless.py` in the task repository, outside the submitted patch. Each stage runs its command through `run_command`.

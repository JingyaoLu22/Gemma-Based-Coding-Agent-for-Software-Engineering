# Gemma Coding Agent

An agent that fixes issues in Python repositories, written for the Kaggle competition [Gemma 4 Developer Agent](https://www.kaggle.com/competitions/gemma-4-developer-agent). A submission is declarative: YAML for the agent, a prompt and skill scripts, in a ZIP that the competition's ADK harness runs with Gemma 4 31B. The harness owns the model loop, the sandboxed workspace, the conversation history and the limits.

## Layout

```text
agent/                              The submission
  agent.yaml                        Model, tools, skill and sampling settings
  eval_config.yaml                  Per-task limits
  prompts/solver.md                 Instructions for the model
  skills/repo-tools/
    SKILL.md                        Command reference for the model
    scripts/setup.py                Installs the helper into the task workspace
    scripts/repo_tools.py           Navigation, editing, memory and checks
src/gemma_agent/                    CLI: info, validate, build
baselines/                          Six reference agents, see docs/baselines.md
scripts/
  setup_runtime.sh                  Installs the competition harness into .venv-harness
  local_eval.sh                     Runs an agent on public tasks with hosted Gemma
  gemma_proxy.py                    Adapts the harness's model requests to the Gemini API
  swegemma_local.py                 The harness CLI with the competition's history compaction
  run_baselines.py                  Runs every baseline on every gradable public task
  local_env/                        Builds the local task environment, see below
docs/baselines.md                   Benchmarks, baseline designs and scores
```

## How the agent works

The agent has four built-in tools (`run_command`, `edit_file`, `get_status`, `submit_patch`) and one skill, `repo-tools`. Its first step is to run the skill's `setup.py`, which copies the helper to `.git/swe_agent.py`. Because the copy lives inside `.git`, it never shows up in the patch. After that, the model calls the helper through `run_command`:

```bash
python .git/swe_agent.py find IDENTIFIER 'exact error phrase'
python .git/swe_agent.py show pkg/module.py Class.method
python .git/swe_agent.py edit pkg/module.py <<'EOF_EDIT'   # SEARCH/REPLACE blocks
python .git/swe_agent.py check tests/test_module.py::test_name
python .git/swe_agent.py memory rejected 'hypothesis ruled out by an observation'
```

- `find` parses the repository's Python files. It returns ranked definitions with short excerpts, call sites matched by name, and related tests.
- `show` prints one definition, or a range of lines, with line numbers.
- `edit` applies SEARCH/REPLACE blocks. Each block must match exactly once. The result is syntax-checked and then written atomically. Edits to tests and to runner configuration are refused.
- `check` reports the source diff, syntax errors and whitespace errors. It also runs pytest on up to three named test files and classifies the outcome: passed, test failure, import error, collection error, timeout, or nothing verified.
- `memory` is a small JSON file in the system temp directory. The helper records locations, edits and checks in it automatically. The model can add hypotheses it has ruled out and its next step, and read them back after the harness has compacted the history.

The prompt describes a workflow (locate, read, edit, check, submit), but nothing enforces it. The model may use `edit_file` or plain shell commands instead, and those are not recorded in memory. See [SKILL.md](agent/skills/repo-tools/SKILL.md) for the exact command formats.

Limits per task: 28 tool calls, 40 model turns, 8 minutes, and 180 seconds per command. The competition gives about 120 hidden tasks a 12-hour budget in total. Sampling uses temperature 1.0, top_p 0.95, top_k 64 and at most 8,192 output tokens. Thinking uses the harness default budget of 4,096 tokens.

## Validate and build

Python 3.12 or later:

```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install -e .
gemma-agent info        # model, tools, sampling and limits
gemma-agent validate    # static checks of the agent directory
gemma-agent build       # writes build/gemma-agent.zip
```

The static checks mirror the competition's rules: allowed models and tools, known config keys, `config_path` references, file types, and the archive layout. They still differ from the real compiler in places. The authoritative check is the competition's own compiler, `adk_submission`. To install it, put its wheels in `.cache/runtime-wheels/` and run `bash scripts/setup_runtime.sh`. The script needs `uv` and network access for the other dependencies. Then run:

```bash
PYTHONPATH=src .venv-harness/bin/python -m gemma_agent validate --runtime
PYTHONPATH=src .venv-harness/bin/python -m gemma_agent build --runtime
```

Without `--runtime`, the CLI still compiles when it runs in an environment that has the compiler. `--runtime` makes a missing compiler an error. To check a baseline instead, add `--agent baselines/NAME` to `build` or give the directory to `validate`.

## Local evaluation

The competition model runs on Kaggle's GPUs. Locally, `scripts/local_eval.sh` runs the competition harness in Docker and points it at Gemma 4 31B on the Gemini API through `scripts/gemma_proxy.py`. Local scores are therefore an estimate. The hosted model is not the quantized competition model, and waiting for the API counts against the time limit.

Requirements:
- Docker;
- the harness in `.venv-harness` (see above);
- the competition data in `.cache/reference-data/`, which is not part of this repository;
- `GEMINI_API_KEY` in `.env`.

```bash
.venv-harness/bin/python scripts/local_env/build.py    # once: .cache/local-data and swebench-sandbox:local
scripts/local_eval.sh baselines/pi results/pi --task-ids rich_4070 rich_4077
```

### The local task environment

With the published data, a number of public tasks cannot be graded locally. A gold patch fails, or an empty patch passes, for reasons unrelated to the fix: missing test dependencies, package versions newer than the task, a released package that shadows the repository's code, an expired test certificate. `scripts/local_env/build.py` writes a corrected copy to `.cache/local-data/` and builds the image `swebench-sandbox:local`. The original data is left untouched.

- [sandbox_fixes.py](scripts/local_env/sandbox_fixes.py) holds the fixes that apply to every task. Its header lists them.
- [config.json](scripts/local_env/config.json) holds the fixes for one repository or one task, each with its reason.

Every package version is pinned, so a rebuild gives the same environment.

[check_tasks.py](scripts/local_env/check_tasks.py) grades the reference patch and an empty patch on every task. A task is gradable when the reference patch passes and the empty patch fails:

```bash
.venv-harness/bin/python scripts/local_env/check_tasks.py results/env-check/gold.jsonl --mode gold --workers 4
.venv-harness/bin/python scripts/local_env/check_tasks.py results/env-check/empty.jsonl --mode empty --workers 4
.venv-harness/bin/python scripts/local_env/check_tasks.py --summary results/env-check/gold.jsonl results/env-check/empty.jsonl
```

One task, `fastapi_14186`, is excluded. Most of its required tests are always skipped on Python 3.13, and the remaining ones cannot tell a correct fix from a wrong one (see config.json).

The fixes also apply in the agent's container, so the agent works in a slightly different environment than on Kaggle. The differences:
- a few extra test dependencies;
- some packages at older versions;
- the repository imported from `/workspace` instead of its released package;
- an extra directory of wheels, `/wheels-local`;
- a pytest plugin that skips tests that are broken whatever the patch.

Some public tasks can be solved here but not in the competition's environment. Public tasks are a development set and do not count for the score, so they are kept.

### Running all baselines

`scripts/run_baselines.py run OUT` runs every baseline on every gradable task, several runs at a time. It skips runs that already have a result, so an interrupted batch can be restarted. `scripts/run_baselines.py report OUT` prints the resolve rate, tool calls, time, token use and an estimated cost per baseline.

On the paid API tier, the defaults are 6 parallel runs and 30 minutes per task. The tool-call cap stays at 28, the same as on Kaggle. On the free tier, add `--tpm 15000`: all runs then share one proxy that stays under the tier's limit of input tokens per minute. Because that limit covers all runs together, all six baselines on all tasks take about three weeks on the free tier.

## Results

See [docs/baselines.md](docs/baselines.md#results). The current agent scored 0.15 public and 0.12 private, in a submission made after the competition closed.

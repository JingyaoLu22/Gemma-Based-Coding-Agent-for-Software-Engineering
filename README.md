# Gemma Coding Agent

An agent for the Kaggle competition [Gemma 4 Developer Agent](https://www.kaggle.com/competitions/gemma-4-developer-agent). It fixes issues in Python repositories with Gemma 4 31B. The submission is a ZIP with a YAML config, a prompt and one skill, which the competition's harness runs.

## Layout

```text
agent/       the submission: config, prompt and the repo-tools skill
baselines/   six reference agents, see docs/baselines.md
src/         CLI that validates and builds the ZIP
scripts/     local evaluation
docs/        baseline notes and scores
```

## How it works

Besides the harness's built-in tools, the agent has one skill, `repo-tools`. Its first step installs a helper script in `.git/`, so the helper never ends up in the patch. The model then calls it through `run_command`:

```bash
python .git/swe_agent.py find NAME 'error text'      # definitions, callers and related tests
python .git/swe_agent.py show path.py Class.method   # code with line numbers
python .git/swe_agent.py edit path.py <<'EOF'        # SEARCH/REPLACE blocks
python .git/swe_agent.py check tests/test_x.py       # syntax check, then the tests
python .git/swe_agent.py memory                      # notes that survive history compaction
```

Each task allows 28 tool calls and 8 minutes. Exact command formats are in [SKILL.md](agent/skills/repo-tools/SKILL.md).

## Build

Python 3.12 or later:

```bash
pip install -e .
gemma-agent validate
gemma-agent build        # writes build/gemma-agent.zip
```

To check against the competition's own compiler, put its wheels in `.cache/runtime-wheels/` and run `bash scripts/setup_runtime.sh` (needs `uv`). Then:

```bash
PYTHONPATH=src .venv-harness/bin/python -m gemma_agent build --runtime
```

To build a baseline, add `--agent baselines/pi --output build/baseline-pi.zip`.

## Local evaluation

You need:
- Docker;
- the harness from `setup_runtime.sh`;
- the competition data in `.cache/reference-data/` (not included here);
- an API key in `.env`: `OPENROUTER_API_KEY`, or `GEMINI_API_KEY` for Google's free tier, which is much slower.

```bash
.venv-harness/bin/python scripts/local_env/build.py   # once
scripts/local_eval.sh agent results/agent --task-ids rich_4070
```

The model runs on an API instead of Kaggle's GPUs, so local scores are only an estimate. No hosted API serves the competition's 4-bit QAT checkpoint; on OpenRouter the proxy uses one fp8 provider, the closest match.

With the published data, some public tasks cannot be graded: tests are missing dependencies, or packages are newer than the task. `build.py` writes a fixed copy of the data to `.cache/local-data/`, using [sandbox_fixes.py](scripts/local_env/sandbox_fixes.py) and [config.json](scripts/local_env/config.json). With the fixes, 128 of the 129 public tasks can be graded. [check_tasks.py](scripts/local_env/check_tasks.py) checks this by running the reference patch and an empty patch on every task. The fixes also apply while the agent works, so its environment differs a little from Kaggle's.

To run all six baselines on every gradable task and compare them:

```bash
.venv-harness/bin/python scripts/run_baselines.py run results/all
.venv-harness/bin/python scripts/run_baselines.py report results/all
```

An interrupted batch continues where it stopped. With only a Gemini key, add `--tpm 15000`.

## Results

The agent scored 0.15 public and 0.12 private, in a submission made after the competition closed. Baseline scores are in [docs/baselines.md](docs/baselines.md#results).

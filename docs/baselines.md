# Baselines and Benchmarks

This note records which published agent designs and benchmarks this project compares against, how the designs are re-implemented inside the competition harness with Gemma 4 31B, and the scores measured so far. External figures were checked against the cited sources on 2026-12-01.

## Benchmarks

| Benchmark | Size | What it measures | Use in this project |
| --- | --- | --- | --- |
| Competition test set (hidden) | not published | Resolve rate on SWE-bench-style Python issues, graded by hidden tests | The score that counts; reached only through a Kaggle submission |
| Competition public tasks (`tasks.jsonl`) | 129 | Same format: fastapi 67, rich 48, requests 13, httpx 1 | Development set for the `swegemma eval` harness |
| [SWE-bench](https://arxiv.org/abs/2310.06770) | 2,294 tasks, 12 Python repositories | A patch resolves a task when every FAIL_TO_PASS and PASS_TO_PASS test passes | Defines the task format and metric the competition follows |
| [SWE-bench Lite](https://www.swebench.com/lite.html) | 300 | Subset with self-contained issues and single-file gold patches | Source of most published small-model figures |
| [SWE-bench Verified](https://openai.com/index/introducing-swe-bench-verified/) | 500 | Human-screened subset; underspecified or unfairly tested tasks removed | Standard reference for agent comparisons |
| [SWE-bench-Live](https://arxiv.org/abs/2505.23419), [SWE-rebench](https://arxiv.org/abs/2505.20411) | 1,319 at first release; rolling window of about 111 | Issues newer than model training cutoffs | Contamination-free check if a LoRA adapter is trained |
| [LiveCodeBench](https://arxiv.org/abs/2403.07974) | 1,055 problems in v6 | Code generation, self-repair, code execution and test-output prediction on dated contest problems | Measures the model alone, without an agent loop; useful before and after post-training |

SWE-bench and its variants measure the whole agent: navigation, editing and verification inside a repository. LiveCodeBench measures single-shot coding ability on self-contained problems, so it separates model quality from harness quality. Google reports 80.0% on LiveCodeBench v6 for Gemma 4 31B in the [model card](https://huggingface.co/google/Gemma-4-31B) and publishes no SWE-bench figure.

The development laptop cannot serve the 31B model; the competition machine uses four L4 GPUs for that. `scripts/local_eval.sh` runs the public tasks against hosted Gemma instead, but on the free API tier the mini-SWE-agent baseline completed only 2 to 6 model calls per task before the 8-minute limit (six tasks, 2026-12-01) and produced no patch. Those runs measure API availability, not the agent, so the scores below come from Kaggle.

## Baseline methods

| Method | Core idea | Published result |
| --- | --- | --- |
| [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent) | About 100 lines of agent code. Bash is the only tool, the history is linear, and every command runs in a fresh subprocess. | Above 74% on SWE-bench Verified with frontier models. The [bash-only leaderboard](https://www.swebench.com/) runs every model in this harness. |
| [pi](https://mariozechner.at/posts/2025-11-30-pi-coding-agent/) | Four default tools (`read`, `bash`, `edit`, `write`). System prompt and tool definitions together stay below 1,000 tokens. No sub-agents, plan mode or to-do list. | 49.8% on Terminal-Bench 2.0 with Claude Opus 4.5, reported by the author. |
| [SWE-agent](https://arxiv.org/abs/2405.15793) | Agent-Computer Interface: a 100-line file viewer, an edit command that rejects syntax errors, and capped search commands. | 12.47% on SWE-bench and 18.00% on Lite with GPT-4 Turbo. |
| [Agentless](https://arxiv.org/abs/2407.01489) | A fixed pipeline of localization, repair and patch validation. The model never chooses a tool. | 32.00% on Lite at $0.70 per issue. |
| [AutoCodeRover](https://arxiv.org/abs/2404.05427) | Code search over the AST (classes and methods) instead of text. | 19% on Lite. |
| [OpenHands](https://arxiv.org/abs/2407.16741) | CodeAct: actions are executable code. | 26.0% on Lite with Claude 3.5 Sonnet. |

All six are re-implemented here with the competition model. They cover the main answers to the question this project studies, which is what tools a coding agent needs: none beyond a shell (mini-SWE-agent), plain file tools (pi), a purpose-built interface (SWE-agent), code as the action (OpenHands), program-structure search (AutoCodeRover), and no free choice of action at all (Agentless). SWE-agent's syntax-checked edit and AutoCodeRover's AST search are the published precedents for the `repo-tools` skill in `agent/`.

### What a model of this size achieves elsewhere

| Model | Harness | Benchmark | Resolved |
| --- | --- | --- | --- |
| Qwen2.5-Coder 32B | mini-SWE-agent | Verified | 9.0% |
| Qwen3-Coder 30B-A3B | OpenHands | Verified | 51.6% |
| Devstral Small 2512 (24B) | mini-SWE-agent | Verified | 56.4% |
| Gemma 4 26B-A4B | modified mini-SWE-agent, 96k context, 100 steps | Lite | 38.67% ([blog post](https://ai-muninn.com/en/blog/swe-bench-lite-gemma4-26b-38-percent)) |
| Gemma 4 31B | not stated | Verified subset | 53.92% ([Vals](https://www.vals.ai/models/google_gemma-4-31b-it)) |

The Verified rows are from [swebench.com](https://www.swebench.com/). The two Gemma rows are third-party measurements, not official results. None of these runs had the competition's limits: a 32,768-token context window and a 12-hour budget for the whole test set, which this project spends as 8 minutes and 28 tool calls per task.

## Re-implementation in the competition harness

The harness accepts only declarative YAML, prompts and skill scripts, and it runs the model loop itself. The original programs therefore cannot be submitted. Each baseline is a new, small implementation of the published idea, not a port of the original code, and its score should not be read as the score of the original system.

| Baseline | Directory | What carries the idea | Built-in tools |
| --- | --- | --- | --- |
| mini-SWE-agent style | `baselines/mini-swe-agent/` | Prompt only | `run_command`, `submit_patch` |
| pi style | `baselines/pi/` | Prompt only | `read_file`, `write_file`, `edit_file`, `run_command`, `submit_patch` |
| SWE-agent style | `baselines/swe-agent/` | `aci` skill: 100-line file window, capped search, line-range edit that rejects syntax errors | `run_command`, `submit_patch` |
| OpenHands style | `baselines/openhands/` | `codeact` skill: Python cells with file, search and edit helpers | `run_command`, `submit_patch` |
| AutoCodeRover style | `baselines/auto-code-rover/` | Two stages: context retrieval with the `code-search` skill (classes, methods, code), then patch writing | `run_command`; then `read_file`, `edit_file`, `write_file`, `submit_patch` |
| Agentless style | `baselines/agentless/` | Four fixed stages with the `agentless` skill: files, then classes and functions, then three independent patches, then selection by regression tests and majority vote | `run_command`; the last stage adds `submit_patch` |

All baselines use the same model, sampling settings and per-task limits as `agent/`. Only the tools, the prompts and the stages differ. The harness adds the issue text, the budget, the environment rules and the workspace layout to every task on its own.

What differs from the originals:

- **All:** the competition harness applies a tool-call cap and automatic history compaction, which the originals do not have in this form. Commands go through the `run_command` tool call instead of being parsed from text, and their output is cut off at 5,000 characters.
- **SWE-agent:** the window is also limited to 4,500 characters, so that it fits into that output limit. There are no demonstration trajectories in the prompt.
- **OpenHands:** every cell runs in a new process, so variables do not persist between cells. There is no browser.
- **AutoCodeRover:** there is no test-based fault localization and no separate reviewer agent.
- **Agentless:** three patches are sampled instead of about 40, because all stages share 28 tool calls. Each stage calls the pipeline script through `run_command`, whereas the original puts the context into the prompt. Selection uses up to three related test files and no generated reproduction test.

The starter kit shipped with the competition data (`sample_submission/`) is a further reference point. It is not copied into this repository.

Build and compile-check a baseline with the project CLI:

```bash
gemma-agent build --agent baselines/pi --output build/baseline-pi.zip
gemma-agent build --agent baselines/agentless --output build/baseline-agentless.zip
```

The four baselines with helper scripts were checked before submission with a scripted stand-in for the model: each ran through the real harness in Docker on `rich_4070`, installed its skill, passed results between its stages and submitted a non-empty patch. This checks the plumbing, not the ability to solve tasks.

## Results

Kaggle scores, fraction of issues resolved. The competition closed on 2026-12-02. Submissions after that date are still scored but do not count for the ranking.

| Submission | Date | Design | Public | Private |
| --- | --- | --- | --- | --- |
| v0 | 2026-10-22 | Prompt only, 5 minutes per task | 0.12 | 0.10 |
| v2 | 2026-10-26 | Setup step and first tool skill, 7 minutes and 28 calls | 0.08 | 0.13 |
| v9 | 2026-10-28 | Single agent, 8 minutes and 28 calls | 0.13 | 0.12 |
| mini-SWE-agent baseline | 2026-12-01 | `baselines/mini-swe-agent/` | 0.12 | 0.12 |
| v1 of the current design | 2026-12-03 (late) | `agent/` with the `repo-tools` skill | pending | pending |
| pi baseline | not yet submitted | `baselines/pi/` | — | — |
| SWE-agent baseline | not yet submitted | `baselines/swe-agent/` | — | — |
| OpenHands baseline | not yet submitted | `baselines/openhands/` | — | — |
| AutoCodeRover baseline | not yet submitted | `baselines/auto-code-rover/` | — | — |
| Agentless baseline | not yet submitted | `baselines/agentless/` | — | — |

The public and private scores of one submission differ by up to 0.05, which is as large as the gaps between submissions. The scored runs so far do not separate the designs.

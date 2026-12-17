# Code audit

Scope: `agent/` at commit `cc41e9e` (the evaluated version, E0), the six baselines, and 128 saved runs per agent in `results/openrouter-fp8`. Numbers come from `analysis/trajectories.py`.

## Recorded scores

| Source | Score |
| --- | --- |
| README and docs/baselines.md, agent, 2026-12-03 | 0.15 public, 0.12 private |
| Project brief | 0.13 private; no record of it in the repository |
| Winning private score | 0.34, from a [third-party page](https://www.researchforgehq.com/kaggle/gemma-4-developer-agent); not checked on Kaggle |
| Local, E0, 128 public tasks, hosted fp8 model | 56/128 (43.8%) |

The local score is not an estimate of the Kaggle score: the model is a different quantization, the limit was 30 minutes instead of 8, and the tasks are public. The Kaggle submission predates commit `da49214`.

## Findings, by expected effect

1. **Late edits.** The first successful edit comes at counted call 18 (median), against 8 for pi and 14 for mini-swe-agent. Runs with an edit by call 15 solved 38 of 53 tasks, later ones 15 of 50. This is a correlation: hard tasks also delay edits.
2. **Empty patches.** 17 of the 72 failures have an empty patch, and all 17 used 28 calls.
3. **Setup.** 121 of 128 runs called the helper before installing it, usually `python .git/swe_agent.py setup`. The prompt named the installed path next to the setup instruction. 26 runs never installed it. A normal setup costs two counted calls: the failed one and `run_skill_script`. `list_skills` and `load_skill` are free.
4. **Narrow reads.** `show` is the largest use of calls (791 in 128 runs). The median range was 37 lines. 250 calls followed another `show` of the same file, and 148 repeated mostly displayed lines.
5. **Retrieval ranking** (Problem A): confirmed, see confirmed_bugs.md.
6. **Truncation metadata** (Problem B): a real defect, but none of the 752 parsed `show` results in the saved runs was truncated. It did not affect E0's score.
7. **Verification is rarely used.** The helper's `check` ran 47 times in 128 runs.
8. **Repository notes in the prompt** name fastapi, rich, requests and httpx. They cannot help on other repositories. Left unchanged here because removing them is an experiment of its own.

## Limits of the trace statistics

Edits are recognized for `edit_file`, `write_file`, the helper and common shell writes. The SWE-agent and OpenHands baselines edit through their own scripts, so their first-edit figures are not reliable.

# Literature review

Based on abstracts, not full papers, except that older baselines are covered in docs/baselines.md.

| Paper | Relevant point |
| --- | --- |
| [OrcaLoca](https://arxiv.org/abs/2502.00350) (2025) | Priority scheduling of search actions and distance-aware context pruning; 65.33% function match on Lite |
| [PatchPilot](https://arxiv.org/abs/2502.02747) (2025) | Fixed five-part workflow at under $1 per instance |
| [The Complexity Trap](https://arxiv.org/abs/2508.21433) (2025) | Masking old observations halves cost and matches LLM summarization |
| [Budget-Aware Tool Use](https://arxiv.org/abs/2511.17006) (2025) | A running budget signal improves web-search agents under call limits |
| [Budget-Aware Value Tree Search](https://arxiv.org/abs/2603.12634) (2026) | Step values and budget-conditioned node selection, without training |
| [Inference-Time Budget Control](https://arxiv.org/abs/2605.05701) (2026) | Value-of-information score chooses between search and answering, for QA |
| [Exploration Structure](https://arxiv.org/abs/2606.11976) (2026) | Most of the gain in multi-file localization comes from multi-turn exploration; a domain-agent registry lowers F1 |
| [SHERLOC](https://arxiv.org/abs/2606.24820) (2026) | Reasoning model with compact tools, no training; 84.33% accuracy@1 on Lite |
| [What Context Does a Coding Agent Need](https://arxiv.org/abs/2607.09691) (2026) | With localization fixed, compressed context matches whole files at about a third of the tokens |
| [LOHA / ACD](https://arxiv.org/abs/2609.31430) (2026) | Compressing old observations lowers resolve rate of small models (27.5% to 21.8%) |
| [NINJA](https://arxiv.org/abs/2611.10027) (2026) | Separate navigator and inspector contexts, with fine-tuning |

[FastContext](https://arxiv.org/abs/2606.14066) was withdrawn by its author and is not relied on.

## Gaps relevant here

This is a small sample of the field, so these are candidate gaps, not established ones.

1. Budget control is studied mainly for search and QA. In code repair an early wrong edit is cheap to revise, while no edit scores zero, so the stopping problem is asymmetric.
2. Localization papers report accuracy, but rarely the calls spent to reach it under a fixed cap.
3. Call limits and token limits are usually treated as one cost. Here calls run out first: all 17 empty patches used every call.

## Patch generation, verification and recovery

Also read as abstracts. "Use here" takes into account 28 calls, one attempt per task, and no hidden tests or extra models.

| Paper | Relevant point | Use here |
| --- | --- | --- |
| [Coherence Collapse / TRAJEVAL](https://arxiv.org/abs/2603.24631) (2026) | 60 to 69% of failures edit the right function and are still wrong; some correct patches are later destroyed, and a checkpoint recovers them | Same pattern as our 61%. Whether our agent destroys correct patches is measured by `analysis/replay.py` |
| [FailFast-RestartSmart](https://arxiv.org/abs/2608.03222) (2026) | Restart with the old diff as an optional overlay: 66.6% to 71.8%; a cold restart gives 66.8% | Needs a trained monitor and a second rollout. The lesson is to keep the diff |
| [Falsification, Not Exposure](https://arxiv.org/abs/2606.31511) (2026) | In small models, showing a concrete failing execution beats showing the code again, but only ties with resampling | Feedback should be an executed counterexample, not advice |
| [Property-oriented feedback (PGS)](https://arxiv.org/abs/2506.18315) (2025) | Properties and the smallest failing input work better than many input/output tests | Form of feedback for a counterexample step |
| [Self-debugging with self-generated tests](https://arxiv.org/abs/2501.12793) (2025) | Wrong self-made tests bias the repair; looking at intermediate values avoids part of it | Never let a generated assertion overrule the repository's tests |
| [Value of agent-written tests](https://arxiv.org/abs/2602.07900) (2026) | Encouraging or discouraging test files changes cost, not the number solved | Do not ask for more tests in general |
| [Iterative self-repair](https://arxiv.org/abs/2604.10508) (2026) | Name and syntax errors are repaired far more often than wrong logic; most gain comes in two rounds | Supports starting with faults that can be detected with certainty |
| [e-Otter++](https://arxiv.org/abs/2508.06365) (2025) | Generated reproduction tests fail before and pass after the fix in 63% of cases, with a strong pipeline | Upper range of what an issue-derived test can be trusted |
| [EGSS](https://arxiv.org/abs/2602.05242), [Trae Agent](https://arxiv.org/abs/2507.23370), [R4P](https://arxiv.org/abs/2510.22775) (2025, 2026) | Several candidates and a selector add 5 to 10 points | Needs several rollouts; does not fit one run of 28 calls |
| [SWE-agent](https://arxiv.org/abs/2405.15793) (2024), [SWE-smith](https://arxiv.org/abs/2504.21798) (2025) | Recovery gets less likely with each failed edit; a warning after repeated identical commands | Supports detection of repeated failed edits (seen in search excerpts only) |
| [Multi-hunk repair](https://arxiv.org/abs/2511.11012) (2025) | Agents find the bug but do not carry the change to dependent code (seen in search excerpts only) | Matches our incomplete patches |

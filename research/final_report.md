# Report

## Result

The two reported bugs are fixed and tested, and retrieval is measurably better offline. Whether the agent resolves more tasks is unknown, because no model runs were made. The last measured agent is still E0, with 56/128 locally.

`agent/` now holds the E10 candidate. E0 remains at commit `cc41e9e` and in `results/openrouter-fp8/agents/agent`.

## What the evidence says

1. The main loss is in how calls are spent, not in file ranking. First edits come at call 18, and 17 of 72 failures are empty patches.
2. 121 of 128 runs called the helper before installing it. The prompt caused this and has been rewritten.
3. Retrieval improved: MRR 0.51 to 0.62 on issue terms, 0.62 to 0.67 on the model's own queries. The second interval includes zero.
4. 44 of 72 failures changed the right file incorrectly. Localization alone cannot close the gap to 0.34.
5. Two ideas were rejected: issue-based routing, and value-per-character packing.

## Limits

- Public tasks from three main repositories, and a hosted fp8 model instead of the competition checkpoint.
- The same tasks were used to find the problems and will be used to test the fixes. Only a Kaggle submission is independent.
- E10 combines several untested changes; any of them could hurt.

## Reproduce

```bash
python -m pytest tests                                         # needs pytest
python research/analysis/trajectories.py results/openrouter-fp8
python research/analysis/routing.py results/openrouter-fp8
```

The benchmark and the model runs are described in localization_benchmark.md and experiment_plan.md.

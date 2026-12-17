# Experiment plan

```bash
python research/configs/build_variants.py build/variants
.venv-harness/bin/python scripts/run_baselines.py run results/ablation --source build/variants --baselines E5-direct-setup E10-combined E11-combined-early-edit
.venv-harness/bin/python scripts/run_baselines.py report results/ablation
python research/analysis/trajectories.py results/ablation
```

| Variant | Change from E0 |
| --- | --- |
| E0-original | none |
| E1-retrieval | new `find` |
| E2-rendering | new `show` and output limit |
| E3-retrieval-rendering | both |
| E4-temperature-0.2, -0.6 | sampling temperature, originally 1.0 |
| E5-direct-setup | prompt: the first call is the installer |
| E6-adaptive-context | E3, outlines and widened ranges, prompt for wider reads |
| E7-no-skill | short prompt, built-in tools only |
| E7-routing | E5 and three routes chosen by what the issue states |
| E8-E9-verify-recover | E3, comparison with the original source, `restore` |
| E10-combined | E5 + E6 + E8-E9; identical to `agent/` |
| E11-combined-early-edit | E10 and the early-edit reminder |

## Cost and order

A variant costs about $3 and one to two hours on 128 tasks. All 11 new ones cost about $33, more than the roughly $25 that should remain of the $50 credit. None has been run.

1. E5, E10, E11: about $9.
2. If E10 beats E0: E3 and E6, to see which part matters.
3. E4 and E7-no-skill.

## What can be detected

Two agents disagreed on 16 to 24 tasks in earlier pairs. With 20 disagreements, p < 0.05 needs 15 against 5, a net gain of 10 tasks (8 points). Smaller effects need repeated runs. Empty patches, first edit call and setup failures are more sensitive and are the primary measures for E5 and E11.

The public set is 66 fastapi, 48 rich and 13 requests tasks plus one httpx. Report each repository and the unweighted mean. Time limit: rerun the final candidate with `--minutes 8`.

# Round 4: confirmation of lean-40, fixed before the runs

lean-40 solved 40 of 50 in round 3 and was the best of five arms, so its result is probably too high. Nothing in the agents changes.

1. lean and lean-40 again on the same 50 tasks. Both repeats count, whatever they show.
2. lean-40 on the 78 other tasks, to compare all 128 tasks with the 56 of E0.

Decision: lean-40 replaces the current candidate if it solves more than lean in the repeat as well and at least 56 of 128 in total. Otherwise the gain is reported as noise. The cap is $5.2, and the total stays below $15.50.

# Ablation studies

The first three sections need no model calls. The end-to-end comparison is in experiment_results.md.

## Retrieval components

See localization_benchmark.md, variants B to G. Combining definitions and BM25 gives most of the gain. The directory prior adds 0.02 to 0.03 MRR. Imports add nothing.

## Output size and packing

At the original output size, the new `find` displays no more changed lines than the old one. The gain comes from using the full limit.

## Workflow routing

`python research/analysis/routing.py results/openrouter-fp8` tests rules of the form "agent X if the issue has feature F, else agent Y" on saved outcomes.

| | Resolved of 128 |
| --- | --- |
| Best single agent | 56 |
| Best rule, chosen on all tasks | 57 |
| Rule chosen with the repository left out | 50 (of 127, without httpx) |
| Oracle over seven agents | 73 |

Features such as code blocks, file names and three or more symbols mark easier tasks for every agent. They do not say which agent to use. Issue-based routing therefore has no support in these data, and `agent/` does not route. This compares whole agents, so it does not rule out routing inside one agent (E7-routing).

## End-to-end

E5, E10 and E11 were run on 124 common tasks. None improves on E0, and E11 does not differ from E10. Because all three share the fault in the edit instructions, the parts of E10 cannot be judged from these runs. E1 to E4 and E6 to E9 were not run.

## Edit format

`python research/analysis/rejected_edits.py RUN_DIR/AGENT` puts rejected edits through the repaired parser: 169 of 246 are accepted.

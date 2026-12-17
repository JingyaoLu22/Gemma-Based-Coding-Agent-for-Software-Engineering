# Algorithm design

State: the belief over edit locations `p(d)`, calls left `b`, and whether a source change exists. Action: read, search, edit, test or submit. Each action except submit costs one call. Reward: 1 if hidden tests pass. Novelty is judged against the abstracts in literature_review.md only.

## 1. Budgeted observation packing (implemented in `find`, hypothesis rejected)

- **Formulation:** choose excerpts S maximizing the sum of p(d) with sum of size(d) at most B characters; p is file score times match level. Greedy by value per size.
- **Related work:** knapsack context selection; OrcaLoca's pruning.
- **Mechanism:** more relevant source per call, so fewer reads.
- **Complexity:** O(n^2) for n at most 15 candidates.
- **Hypothesis:** at equal output size it displays more of the changed lines than the original.
- **Result:** rejected. +0.027 [-0.013, 0.068] on issue queries, -0.039 [-0.084, -0.004] on agent queries. The longer output is useful; the selection rule is not better.

## 2. Asymmetric optimal stopping (E11, hypothesis rejected)

- **Formulation:** let q(k) be the chance that an edit made after k reads is correct and r(b) the chance that a wrong edit is repaired with b calls left. Stop reading when q(k+1) - q(k) < r(b) - r(b-1). As r falls quickly near b = 0, the rule gives a threshold on k.
- **Related work:** value-of-information budget control and budget trackers, both for search tasks.
- **Mechanism:** removes empty patches and leaves calls for repair.
- **Complexity:** O(1) per call, plus one `git diff`.
- **Minimal implementation:** `READS_BEFORE_EDIT = 7`. After seven `find`/`show` calls without a source change the output asks for the edit. Only helper reads are counted; `cat` and `grep` are not. The value 7 is a guess, not an estimate of q and r.
- **Hypothesis:** E11 has at most half of E10's empty patches and no fewer resolved tasks.
- **Result:** rejected. 18 empty patches against 19, and the same 52 resolved tasks. The reminder did not bring the first edit forward.

## 3. Contextual bandit for the next observation (not implemented)

- **Formulation:** arms are search, show the definition, show callers, show the test; context is retrieval margin, calls left and lines seen; reward is the newly displayed changed lines per call, computed offline from reference patches. LinUCB or a logged-data estimate.
- **Related work:** learning to rank; NINJA's trained navigator.
- **Complexity:** O(d^2) per choice for d features.
- **Minimal implementation:** logistic model in the helper that recommends one next command.
- **Hypothesis:** fewer calls until the first changed line is displayed, on a left-out repository.
- **Why not now:** 128 runs of one policy give little coverage of other actions, and three repositories are too few to test transfer. The routing result in ablation_studies.md points the same way. Offline reinforcement learning has the same problem more strongly.

## Not pursued

A full budget-constrained MDP needs transition estimates that these data cannot give.

# Next round: patch generation, verification, recovery

Six methods were proposed. The table rates them with the runs of 17 December and the limits of one run: 28 calls, no second rollout, no trained monitor.

| Method | Evidence here | Decision |
| --- | --- | --- |
| Execution-guided self-repair | 16 of 44 wrong patches are incomplete or cannot run, and 13 of those were never checked | First, starting with faults found without a test |
| Repeated failed-edit detection | 23 immediate repeats of a rejected edit in E5 and in E10, 10 in E0; most came from the format fault | Done by repairing the cause; the rejection now shows the format |
| Counterexample-guided refinement | 74% resolved when a repository test also passed, 55% with an own script only | Second: run related repository tests by default and return one failing case |
| Issue-derived executable specifications | Own fail-then-pass scripts are no better than others (17 of 28 against 27 of 47); 12 of 44 contracts are not in the issue | Later, as a checklist without authority over repository tests |
| Adaptive restart and rollback | Edits replayed step by step: 1 of 72 failed E0 runs and 0 of 72 failed E10 runs ever contained a correct state (`analysis/replay.py`) | Not pursued: there is nothing to return to |
| Confidence-based patch selection | 8 of 123 new attempts solved a task that E0 got wrong in the right file | Not pursued: one run has no candidates, and more samples rarely contain a right one |

## 4. Static patch check (implemented in `agent/`, measured offline)

- **Formulation:** let F(s) be the set of faults in source s. Report F(after) minus F(before), so old faults never count. Certain faults stop the code from running: syntax errors, undefined names, a local or a parameter that hides a module. Hints are new unused parameters, unused imports and leftover prints.
- **Related work:** ordinary linters, and self-repair studies that find name and syntax errors easier to repair than logic. The comparison with the original source and the split by certainty are engineering choices, not a new method.
- **Complexity:** linear in the size of the changed files. No tool call of its own: the result comes with `edit` and `check`.
- **Result on saved patches** (`analysis/gate.py`):

| Patches | Certain fault in unresolved | Certain fault in correct |
| --- | --- | --- |
| E0, used to design the rules | 6 of 55 | 0 of 56 |
| Six baselines, not used | 24 of 318 | 2 of 301 |
| Reference patches | | 0 of 128 |

Both alarms on correct patches are real undefined names that the hidden tests do not reach. Two hints concern reference patches.

- **Limit:** a warning does not repair the patch, and several flagged patches are also incomplete. At most 6 of 128 tasks are affected, so perhaps one to three can be gained.

## 5. Regression check by default (designed, not implemented)

- **Formulation:** when `check` has no target, choose up to three test files by the ranking that `find` already uses, with the changed definitions as the query. Run them on the patch and on the original source. Return only tests that passed before and fail now, as one shortest failing case.
- **Safeguard:** only repository tests can report a regression. An assertion written by the model is advice. It is never a reason to undo an edit that the repository tests accept.
- **Cost:** no extra tool call, but test time counts towards the 8 minutes, so the limit is 60 seconds.
- **Hypothesis:** more runs end with a repository test passed (E0: 21 of 128 with an own script as well), and more tasks are resolved.
- **Next step without cost:** run it on all saved E0 patches and count alarms on correct ones.

## 6. Completeness list (designed, not implemented)

- **Formulation:** after an edit, list definitions that share the changed name, signature or base class but were not changed, for example the async twin or call sites of a changed signature.
- **Evidence:** every agent solves at most 6 of 33 multi-file tasks, and 9 of 11 incomplete patches ended for lack of calls.
- **Risk:** long lists cost context. Limit to five entries, and measure first how often the list contains a missing reference file.

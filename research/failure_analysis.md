# Failure analysis (E0, 72 failures)

| Outcome | Tasks | Share |
| --- | --- | --- |
| Reference file changed, hidden tests fail | 44 | 61% |
| Empty patch | 17 | 24% |
| Only other files changed | 11 | 15% |

- **Wrong change in the right file is the largest group.** Better file retrieval cannot fix these, which limits what E1 can gain.
- **Multi-file tasks:** 6 of 37 resolved, against 50 of 91 with one reference file.
- **Empty patches:** in 9 of the 17 every edit attempt was rejected, 6 made no attempt, and in 2 an edit went through but the final patch was still empty (requests_6757, rich_3130).

Four tasks were solved by at least four baselines but not by E0:

| Task | What happened |
| --- | --- |
| fastapi_11194, fastapi_5624 | Empty patch after 28 calls; the reference change is a few lines in one function |
| rich_3130 | Empty patch; two of three edits were rejected |
| rich_4077 | `isatty` added in the right place, but returning the console's `is_terminal` instead of delegating to the wrapped file |

A union of all seven agents solves 73 tasks, so 55 were solved by none of them.

## The 44 wrong patches in the right file

One reader assigned one main cause per task from the issue, the reference patch, the agent's patch and the test output (`analysis/failure_taxonomy.csv`). "Never checked" means that nothing was executed after the last source edit.

| Main cause | Tasks | Never checked | Judged recoverable: high, medium, low |
| --- | --- | --- | --- |
| Contract not stated in the issue | 12 | 2 | 0, 0, 12 |
| Incomplete implementation | 11 | 9 | 1, 8, 2 |
| Wrong root cause | 5 | 0 | 0, 2, 3 |
| Code that cannot run | 5 | 4 | 2, 3, 0 |
| Missing edge cases | 4 | 0 | 0, 3, 1 |
| API semantics | 3 | 0 | 0, 3, 0 |
| Regression | 2 | 0 | 1, 1, 0 |
| Wrong logic | 2 | 1 | 0, 2, 0 |

Ineffective verification cuts across these causes: in 26 of the 44 the last check passed although the patch was wrong, in 2 it failed, and 16 were never checked.

- **Unstated contract** is not in the original list of causes. The hidden test wants a name, a message or a value that the issue does not give, as in fastapi_14479, where only the wording of an error differs. No executable specification derived from the issue can find these.
- **Incomplete implementations and broken code** are the most recoverable, because the fault is visible without knowing the hidden tests. They come from running out of calls: 13 of the 16 were never checked.
- **Causes, edge cases, semantics and logic** passed the agent's own check. The agent tested what it had in mind, not what the issue asks.

## How far a passing check can be trusted

`analysis/verification.py`, over the four runs E0, E5, E10 and E11. These are associations: easier tasks leave more calls for checking.

| State at submission | Resolved |
| --- | --- |
| Own script and a repository test passed | 58 of 78 (74%) |
| Only an own script passed | 103 of 186 (55%) |
| Nothing executed after the last edit | 19 of 104 (18%) |

Seeing a script fail before the edit and pass after it adds little in E0 (17 of 28, against 27 of 47 without).

## Are the failures bad luck?

No. The 41 wrong patches among the common tasks were attempted three more times by E5, E10 and E11, and 8 of 123 attempts succeeded. Tasks rated high or medium were solved in 4 of 72 attempts and low ones in 4 of 51, so the ratings above are a judgement that these runs do not confirm. Sampling more patches from the same agent therefore has little to select from.

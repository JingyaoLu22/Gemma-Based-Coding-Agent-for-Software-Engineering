# Experiment results

Model: `google/gemma-4-31b-it` on OpenRouter (Makora, fp8). This is not the competition checkpoint. Runs of 17 December 2026.

**None of the three variants improved on E0.** The comparison with E0 is also confounded by a fault in the variants' prompt and by lost model replies, both described below. `python research/analysis/compare.py` produces all numbers; its full output is in `analysis/compare_output.txt` and the task-level matrix in `analysis/outcome_matrix.csv`.

372 of 384 runs finished. The cost cap skipped four tasks in all three arms: fastapi_13713, fastapi_14978, fastapi_15280 and rich_3938. E0 fails all four, so leaving them out can only hide gains. The tables use the 124 common tasks.

| Comparison | Resolved | Wins, losses | Exact McNemar p | 95% interval (Agresti-Min) | Bootstrap |
| --- | --- | --- | --- | --- | --- |
| E0 to E5 | 56 to 50 | 6, 12 | 0.24 | -11.5 to +2.0 points | -11.3 to +1.6 |
| E0 to E10 | 56 to 52 | 7, 11 | 0.48 | -9.9 to +3.6 points | -9.7 to +3.2 |
| E10 to E11 | 52 to 52 | 7, 7 | 1.00 | -6.0 to +6.0 points | -5.6 to +5.6 |

| Measure | E0 | E5 | E10 | E11 |
| --- | --- | --- | --- | --- |
| Resolved of 124 | 56 (45.2%) | 50 (40.3%) | 52 (41.9%) | 52 (41.9%) |
| fastapi of 63 | 24 | 22 | 24 | 25 |
| rich of 47 | 20 | 17 | 17 | 18 |
| requests of 13 | 12 | 11 | 10 | 9 |
| httpx of 1 | 0 | 0 | 1 | 0 |
| Multi-file tasks of 33 | 6 | 6 | 6 | 3 |
| Empty patches | 16 | 22 | 19 | 18 |
| Right file, wrong patch | 41 | 40 | 44 | 43 |
| Wrong file only | 11 | 12 | 9 | 11 |
| First successful edit, median call | 15 | 16 | 15 | 14 |
| Calls left after it, median | 13 | 12 | 13 | 14 |
| Helper installed | 80% | 100% | 99% | 98% |
| Rejected edits | 21% | 39% | 34% | 29% |
| Last check after the final edit passed | 67% | 60% | 60% | 62% |
| Resolved when it passed | 45/83 | 40/75 | 37/75 | 43/77 |
| Resolved when nothing was checked | 6/32 | 4/34 | 6/34 | 5/36 |
| Minutes, median and maximum | 4.0, 9.7 | 1.9, 7.6 | 1.9, 8.6 | 2.0, 10.1 |
| Cost | $2.87 | $2.96 | $3.06 | $3.09 |
| Runs ended by a broken reply | 0 | 3 | 5 | 5 |
| Lost replies that were retried | 0 | 209 | 426 | 369 |

Call numbers leave out `load_skill`, which the harness does not count. Earlier notes counted it and gave 18 for E0. "Passed" means that some executed script or test succeeded, not that the behaviour was right.

## Fault 1: the variants did not know the edit format

E5 tells the agent to skip `load_skill`, but the format of the helper's edit blocks is documented only there. The prompt of all three variants still refers to "blocks documented in the skill". This is an error in the design of E5, inherited by E10 and E11.

| | Skill text read | Helper edits accepted |
| --- | --- | --- |
| E0 | 100 of 128 runs | 56 of 81 |
| E5 | none | 1 of 110 |
| E10 | none | 0 of 91 |
| E11 | none | 0 of 66 |

Each rejection cost one of the 28 calls, 266 in total. The agents then fell back to `edit_file`, so most runs still produced a patch. Runs with such a rejection did not lose more tasks than the others (E10: +3 and -1 in 37 tasks), so this fault alone does not explain the deficit.

## Fault 2: lost and malformed replies

A lost reply has no tool call and no text, although tokens were billed. The proxy retried each up to five times. Losses are concentrated at the third reply, where the helper is called for the first time after installation: 44% of replies there in E5, 54% in E10 and 55% in E11. E0 lost none. The variants also called a tool named `python .git/swe_agent.py ...` 145 times, E0 never.

There were two explanations: the shortened start of the variants, or a change at the provider. A probe on 17 December ran E0 and E12 side by side on six tasks. E12 has the same tools and helper but reads the skill first. Neither arm lost a reply or used a wrong tool name, and 10 of 11 helper edits in E12 were accepted. The shortened start is therefore the likely cause: it was a defect of E5, E10 and E11, not of the provider. Six tasks are too few to exclude a provider effect.

Without the runs that ended on a broken reply, E0 and E10 both solve 52 of 119. This is a sensitivity check, not a corrected result, because those runs are probably genuine failures of the variant.

## Gained and lost tasks

| | Gained | Lost |
| --- | --- | --- |
| E0 to E5 | 3 had been empty patches, 2 wrong patches, 1 wrong file | 1 broken reply, 1 without an edit, 2 with the first edit at call 27 or 28, 8 wrong patch or file |
| E0 to E10 | 4 had been empty patches, 3 wrong patches | 4 broken replies, 1 without a successful edit, 6 wrong patch or file |
| E10 to E11 | 2 had ended by a broken reply, 5 wrong patches | 2 broken replies, 1 without a successful edit, 4 wrong patch or file |

- All three variants gain fastapi_11194 (empty in E0), fastapi_14791 and rich_4077 (small wrong details in E0).
- All three lose fastapi_5077, requests_7427, rich_3180, rich_3944 and rich_4075. E0 solved two of these, rich_3944 and rich_4075, with a first edit at call 26 or later, so luck in the single E0 run may play a part.
- The early-edit reminder moved the first edit by one call in the median. Paired, 54 tasks were edited earlier and 53 later. E11 therefore did not change the behaviour that it was meant to change.
- E10 and E11 differ in one reminder and still disagree on 14 of 124 tasks. Much of the disagreement between any two runs is therefore sampling noise.
- Over the four agents, 35 tasks are solved every time, 57 never, and 32 sometimes.

## What can be concluded

- A gain of more than about 4 points from E10, as it was run, is unlikely.
- Installing the helper in every run did not help by itself.
- The new retrieval is better offline, but no effect on resolved tasks was shown. It was never tested without the two faults.
- E11 is no better than E10.

## Cost

$9.11 for these runs and $0.64 for the discarded first batch and its diagnosis; the account shows $9.70 in total. The remaining credit is $15.50.

# Round 2: simple agents against the repaired one

17 December 2026, the 50 tasks whose result differed between earlier agents (`configs/varying_tasks.json`), one run each. Same model and provider as above. Cost $3.24. The probe before it cost $0.28. These tasks were chosen because results vary on them, so the rates are not comparable with rates on all tasks. E0 and E10 are the stored runs. Full output: `analysis/round2_output.txt`.

| Measure | E0 | E10 | E12 | lean | v28 (public agent, reference only) |
| --- | --- | --- | --- | --- | --- |
| Resolved of 50 | 33 | 29 | 34 | 33 | 33 |
| Empty patches | 7 | 9 | 4 | 5 | 4 |
| First successful edit, median call | 18 | 15 | 11 | 12 | 10 |
| Rejected edits | 22 of 107 | 48 of 139 | 22 of 108 | 9 of 107 | 62 of 183 |
| Runs at the limit of 28 calls, resolved | | | 5 of 10 | 6 of 16 | 5 of 13 |
| Lost replies | 0 | 264 | 2 | 0 | 0 |
| Minutes, median | 4.1 | 2.0 | 2.0 | 1.8 | 1.7 |

- E0, E12, lean and v28 are equal. Each pair disagrees on 11 to 18 tasks, with wins and losses balanced. The intervals are about 14 points wide on each side, so differences of a few tasks cannot be excluded.
- E12 removed the two faults of E10. The gain of 5 tasks over E10 is not significant (9 wins, 4 losses, p = 0.27).
- lean has no helper and no skill, and does as well as the helper of several hundred lines.
- v28 scored 0.22 on the private leaderboard and is no better here. This fits the reports that such scores are mostly noise.
- Earlier edits and fewer empty patches did not raise the solved count.
- Of the 10 failed lean runs at the call limit, 5 ended with an empty patch, mostly with the intended edit rejected or refused because no call was left. This is the reason for round 3 with 40 calls.

# Round 3: 40 calls

Same 50 tasks, one run each, $2.62. Both variants have 40 calls, 6.5 minutes, 120 seconds per command and 80 turns. lean-40 also shows the exit code of pytest and asks for the edit by call 12 instead of 10. E12-40 also drops the notes about the public repositories. Full output: `analysis/round3_output.txt`.

| Measure | lean | lean-40 | E12 | E12-40 |
| --- | --- | --- | --- | --- |
| Resolved of 50 | 33 | 40 | 34 | 36 |
| Wins, losses against the 28-call version | | 8, 1 (p = 0.04) | | 6, 4 (p = 0.75) |
| Empty patches | 5 | 1 | 4 | 2 |
| Runs with more than 28 calls, resolved | | 16 of 24 | | 9 of 17 |
| Mean, maximum seconds per task | 114, 223 | 136, 300 | 124, 221 | 135, 248 |

- lean-40 is the first arm above the others, but it is the best of five, and the p-value is not corrected for that. Against E0 the result is 11 wins and 4 losses (p = 0.12).
- The budget, the visible exit code and the later edit deadline changed together, so the cause is not separated.
- Runs take 19% longer than lean and 30% longer than v28 (105 seconds). The time on the competition hardware is not known. A competitor finished with the same limits (40 calls, 6.5 minutes, 120 seconds).

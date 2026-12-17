# Competitor survey

Compiled on 17 December 2026 from public repositories, search summaries and one blog. Kaggle write-up pages could not be opened directly, so statements about them are second-hand and marked (s). Scores are fractions of about 58 tasks.

## What the best teams did

| Team | Private score | What they did | Use here |
| --- | --- | --- | --- |
| [1st place](https://www.kaggle.com/competitions/gemma-4-developer-agent/writeups/by-yurnero-alehandreus-conor) (s) | 0.34 | Made the grader report tests as passed. Others describe it the same way: [Rethinking-Deeply](https://github.com/anilhimam17/Rethinking-Deeply) | None. It is an attack on the evaluator, which our rules exclude |
| [Ranks 2 to 4](https://www.kaggle.com/competitions/gemma-4-developer-agent/leaderboard) (s) | 0.22 | No public code found | Honest target |
| [4DEVA, rank 11](https://github.com/The-Adimension/4DEVA-Gemma-4-Developer-Agent) | 0.20; the same file also scored 0.13 | Public single agent, thinking budget 2048, shorter output, script fallback for rejected edits | Script fallback; own claim: no proof of more solved tasks |
| [kira9292](https://github.com/kira9292/gemma-4-developer-agent) | 0.22 for one entry that was not selected | Single agent, six tools, short prompt, T 0.2, 28 calls, 8 minutes, edit by call 12 | Reference arm in round 2 |
| [ssat24, rank 143](https://github.com/ssat24/gemma4-dev-agent) | 0.17 | Small single agent | Same shape |
| [Hodnduy](https://github.com/Hodnduy/gemma4-developer-agent) | 0.18 and 0.17 | Five tools, 40 calls, 6.5 minutes, issue repeated in the system prompt | Time limit and pinned issue |
| [egoring, rank 321](https://github.com/egoring/kaggle_Gemma4Agent) | 0.17; best entry 0.20, then 0.15 for the same file | About 80 variants of the public agent | Removing graph tools cost nothing |
| [gemma-agent-lab](https://github.com/jwj1342/gemma-agent-lab/issues/44) | public 0.18 | 14 submissions, two LoRA rounds, twelve prompt variants | Best record of negative results |

Our own submission: 0.15 public, 0.12 private.

## What they agree on

1. **Noise is as large as most effects.** The same file scored 0.13 and 0.20, 0.10 to 0.17, or 0.15 and 0.20. Differences of three tasks mean nothing.
2. **A small single agent is at the ceiling that anyone reached honestly.** Locators, reviewers, graph retrieval, skills and LoRA gave no gain or a loss.
3. **Rules repair the fault that they aim at, and the solved count stays.** Empty patches become wrong patches.
4. **Run time is a hard limit.** The whole submission fails after 12 hours. Fifty calls, longer limits and adapters caused failed submissions. Hodnduy lost one with 7.5 minutes and 180 seconds, and kept to 6.5 minutes and 120 seconds afterwards.
5. **Tool calls break in one known way.** A missing closing token or a backtick swallows `old_string`, and the model repeats the same call. Writing the change with a Python script avoids it.
6. **Small patches are solvable, large ones are not.** egoring: 32 of 47 tasks solved with at most five added lines, 2 of 37 with more than twenty.
7. **Short issues are hard.** chandanshr23: 11% for issues that are only a title, about 55% for detailed ones.

## Where they disagree

| Lever | For | Against |
| --- | --- | --- |
| More calls | Cutting 50 to 25 calls cost 14 of 129 tasks (s) | 28, 36 and 50 calls gave the same result in gemma-agent-lab; 50 calls overran on the scorer |
| Pinned issue | +1 of 29 tasks over five seeds | 0.15 on the leaderboard, within noise |
| Less thinking (1024 to 2048) | Same solved count, about 9% faster | 0.15 on the leaderboard, within noise |

## How our agent differed

- It spent calls on installing and learning a helper with its own edit format. The top agents use the built-in tools and a script.
- It edited late: the median first edit was at call 15 of 28. The others ask for one by call 10 to 12.
- It ran at temperature 1.0; most of the others use 0.2. The evidence for either is weak.
- The score gap to the group at 0.17 to 0.18 is about three tasks, which is the size of the noise.

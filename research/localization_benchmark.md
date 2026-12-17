# Localization benchmark

```bash
mkdir -p build/repos
for f in .cache/local-data/snapshots/*.tgz; do n=$(basename "$f" .tgz); mkdir -p "build/repos/$n"; tar xzf "$f" -C "build/repos/$n"; done   # 22 GB
python research/analysis/localization.py build/repos --traces results/openrouter-fp8/agent
```

Ground truth is the set of existing, non-test Python files, innermost definitions and lines that the reference patch changes. Patches are read by this script only. Two query sets:

- **issue**: up to eight names taken from the issue by fixed rules (126 tasks).
- **agent**: the model's own first `find` in the E0 run (81 tasks).

| Variant | issue R@1 | R@3 | R@5 | MRR | agent R@1 | R@3 | R@5 | MRR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A original | 0.33 | 0.49 | 0.54 | 0.51 | 0.45 | 0.56 | 0.59 | 0.62 |
| B lexical | 0.32 | 0.43 | 0.50 | 0.50 | 0.43 | 0.55 | 0.61 | 0.63 |
| C exact AST | 0.33 | 0.41 | 0.43 | 0.44 | 0.37 | 0.41 | 0.41 | 0.47 |
| D BM25 | 0.35 | 0.51 | 0.55 | 0.52 | 0.34 | 0.44 | 0.55 | 0.49 |
| E hybrid, no directory prior | 0.42 | 0.57 | 0.63 | 0.60 | 0.48 | 0.55 | 0.61 | 0.64 |
| F hybrid + imports | 0.43 | 0.58 | 0.64 | 0.62 | 0.48 | 0.57 | 0.60 | 0.65 |
| **G hybrid, in `agent/`** | **0.43** | **0.58** | **0.66** | **0.62** | **0.49** | **0.60** | **0.65** | **0.67** |

| `find` output | issue A | issue G | agent A | agent G |
| --- | --- | --- | --- | --- |
| Changed functions named | 0.21 | 0.39 | 0.16 | 0.35 |
| Changed lines displayed | 0.09 | 0.21 | 0.11 | 0.20 |
| Changed lines displayed, G cut to A's size | | 0.11 | | 0.07 |
| Characters | 2,619 | 3,973 | 2,135 | 3,766 |
| Seconds per call, cached index | 0.32 | 0.15 | 0.18 | 0.11 |
| Seconds to build the index | | 1.0 | | 1.0 |

G minus A, with 95% bootstrap intervals over tasks:

| | issue | agent |
| --- | --- | --- |
| MRR | +0.107 [0.044, 0.172] | +0.043 [-0.024, 0.110] |
| R@5 | +0.114 [0.035, 0.195] | +0.063 [-0.010, 0.143] |
| Changed functions named | +0.189 [0.122, 0.261] | +0.195 [0.118, 0.276] |

## Reading the result

- Ranking is clearly better on issue queries. On the model's own queries the gain is small and the interval includes zero.
- The gain is uneven. On agent queries fastapi is flat (MRR 0.54 to 0.53) and rich improves (0.64 to 0.78). Averages weighted equally by repository: 0.57 to 0.70 (issue), 0.73 to 0.77 (agent).
- More changed lines are displayed only because the output is longer. At equal size there is no gain, and on agent queries a small loss (-0.039 [-0.084, -0.004]).
- "Functions named" favours G partly by design: it lists five files instead of three and also names functions around text matches.
- Import propagation did not help, so its weight is 0.
- The weights were set once by hand and not tuned on these results.

Times were measured on a laptop without the sandbox. In the emulated sandbox image the first `find` on rich took 4.3 s and a later one 0.65 s.
Not measured: calls needed to locate the code, which requires model runs.

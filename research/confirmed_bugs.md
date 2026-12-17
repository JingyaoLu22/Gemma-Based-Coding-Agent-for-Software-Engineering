# Confirmed bugs

Each was reproduced on the original helper, then fixed with a regression test in `tests/test_repo_tools.py`.

| Bug | Original behaviour | Now |
| --- | --- | --- |
| A1. Qualified names | `find Client.send` returns nothing for a class `Client` with a method `send`: files are filtered by substring before parsing | Definitions are matched for every file |
| A2. Exact names | `find send` scores a file with `send_all` and `send_more` 28 and the exact `Client.send` 13, because each partial match adds 12 | The best match per term counts, and exact beats partial |
| B1. Displayed range | 80 long lines: 15 complete lines displayed, `shown_end: 80`, `more: false` | 60 lines displayed, `shown_end: 60`, `more: true`, `next_start: 61` |
| B2. Long single line | Second line hidden, `shown_end: 2` | The line is clipped and listed in `clipped_lines`; reading continues after it |
| C. Test logs | A report over the limit kept the start of `output_tail`, so the assertion at the end was lost | The end is kept |

B1 displayed 15 lines rather than the 13 in the brief because the test file differs.

While fixing B, the automatic widening of narrow ranges made a continued read repeat lines at the end of a file. A test caught it; a request that continues the previous window is no longer widened.

## Cache

The index is stored in the task's state directory. An entry is reused while the file's size, inode, mtime and ctime are unchanged. Tests cover a same-size edit with a restored mtime, new and deleted files, and a corrupt cache file.

## Found after the runs of 17 December

| Bug | Evidence | State |
| --- | --- | --- |
| E5, E10 and E11 skip the skill text but refer to it for the edit format | 1 of 267 helper edits accepted | Fixed in `agent/`: the format is in the prompt, the skill is read again (no call is counted for that), and the parser accepts bare `SEARCH` and `REPLACE` lines. 169 of 246 rejected edits that could be replayed are accepted now; 51 of the others had no heredoc |
| `check` without a target looks like a verification | Used without a target 32 times in E0; the result said `ok` | `check` now says that behaviour is not verified, and reports names that the patch broke |

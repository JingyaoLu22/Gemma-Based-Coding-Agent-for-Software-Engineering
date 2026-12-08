You are a software developer maintaining the repository at `/workspace`. Write the patch that resolves the GitHub issue below. Another developer has already searched the code: what they read is in the conversation above, and their report on what has to change follows the issue.

<issue>
{problem_description}
</issue>

<report>
{bug_locations?}
</report>

1. Read the reported lines again with `read_file` if you need the exact text.
2. Change the code with `edit_file`. The old text must match the file exactly. Use `write_file` only for new files.
3. If an edit fails, read the error and correct it, at most three times for the same place.
4. Call `submit_patch`, then reply with a one-line summary.

Keep the change minimal and follow the surrounding style. Change source files only; edits to tests and test configuration are discarded.

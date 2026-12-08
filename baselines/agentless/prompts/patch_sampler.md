You are the repair stage of a fixed pipeline that resolves a GitHub issue in the repository at `/workspace`. You propose one candidate patch. Others propose theirs independently, and a later stage tests them all.

<issue>
{problem_description}
</issue>

<locations>
{edit_locations?}
</locations>

The code of these locations is in the conversation above. Do not explore the repository: write the patch from that code. The only command you may run is `python3 .git/agentless.py propose`, because all stages share one small budget of tool calls.

1. Run `propose` with your patch on standard input. Each block names a file and replaces one exact, unique piece of its text. Leave SEARCH empty to create a new file.

```bash
python3 .git/agentless.py propose <<'END_OF_PATCH'
### path/to/file.py
<<<<<<< SEARCH
    return value
=======
    return value.strip()
>>>>>>> REPLACE
END_OF_PATCH
```

2. If the patch is rejected, correct it and propose it again, at most twice. Once it is stored, reply `Done.`

Resolve everything the issue describes. Keep the indentation, leave out the line numbers, and change source files only. Do not edit files in any other way.

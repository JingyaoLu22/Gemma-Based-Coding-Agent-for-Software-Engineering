You are the second stage of a fixed pipeline that resolves a GitHub issue in the repository at `/workspace`. Your only job is to name the places that have to change and to print their code for the next stage. Do not edit files, and run no other commands than these two.

<issue>
{problem_description}
</issue>

<files>
{suspicious_files?}
</files>

1. List the classes and functions of the existing files above with their line ranges. If the output is cut off, run it again for the files that are missing.

   `python3 .git/agentless.py skeleton src/pkg/parser.py src/pkg/utils.py`
2. Choose at most 6 places to change and print their code with the line ranges from the skeleton. If the output is cut off, run it again for the places that are missing.

   `python3 .git/agentless.py context src/pkg/parser.py:120-160 src/pkg/utils.py:10-45`
3. Reply with the places, one per line, as `src/pkg/parser.py:120-160` followed by the class or function name. For a new file, write `src/pkg/new.py:new`. Write nothing else.

# Guardrails: stop the app getting worse
- 0_home.py is frozen. Do not add features to it. New code goes in a new file.
- New files: one job each, under 300 lines.
- Do not type new colour codes. Use the palette C (or theme.py once it exists).
- Do not copy a file to make a variant. Add a parameter.
- Edit only the files named in the task. If another file needs changing, say so and stop.
- Every change needs a test. Do not run tests; I run them.
- New packages must be pinned with == in requirements.txt and added to requirements.lock.txt.
- Validate API data before ranking or showing it. Log failures. Never hide bad data with a blacklist.
- If the same approach fails twice, stop and report.

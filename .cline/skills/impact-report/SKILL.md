---
name: impact-report
description: Before any code change, reports which files depend on the file(s) to be changed, what data, database and network access they have, and which tests cover them. Use when the user asks what an update will affect, or before editing code.
---

Run this from the project root, replacing FILE with each file you would change, and nothing else:

python .cline/skills/impact-report/impact.py FILE [FILE ...]

Do not read any other files. Report the output, then wait for the user's approval before editing. Then reply "DONE:".

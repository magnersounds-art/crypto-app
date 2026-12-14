---
name: project-docs
description: Generates docs/PROJECT_MAP.md (architecture, internal imports, data and API access, uncached-call flags, env key names). Use when asked to map, document or refresh the project docs. Tests only run if the user asks.
---

Run this exact command from the project root, and nothing else:

python .cline/skills/project-docs/build_docs.py

Add --run-tests only if the user explicitly asks for a refreshed test baseline.

Do not read any other files. Report which files were written, then reply "DONE:".

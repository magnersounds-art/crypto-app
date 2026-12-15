Run pytest with --tb=short (pytest.ini already adds -q), on the affected file or test only. Never write full test output to a file and read it back. Report only the summary line and failures.

Don't re-run the full test suite after each small edit.

Tests must never write to live log or data files. Use the test isolation set up in tests/conftest.py.

End every reply with the exact word "AlohA" on its own line. Never skip it.

Work on a git branch. Never read, print or edit .env. Never modify or delete databases, history files, logs or backups.
Before editing, run python3 .cline/skills/impact-report/impact.py FILE for each file you'd change and report it. Start from docs/PROJECT_MAP.md instead of searching source files.
Run the full test suite once when a feature is complete.
Tests use mocked or saved API responses, never live calls. If you add code that writes a new file, add it to _REDIRECTS in tests/conftest.py.
Cache every live API call (st.cache_data with a ttl). No polling or retry loops.

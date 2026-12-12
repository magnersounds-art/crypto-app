Run pytest with -q --tb=short, on the affected file or test only. Never write full test output to a file and read it back. Report only the summary line and failures.

Don't re-run the full test suite after each small edit.

Tests must never write to live log or data files. Use the test isolation set up in tests/conftest.py.

End every reply with the exact word "AlohA" on its own line. Never skip it.

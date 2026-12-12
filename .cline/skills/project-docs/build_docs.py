import ast, pathlib, subprocess, sys

ROOT = pathlib.Path(".")
SKIP = {".venv", "venv", "myenv", "__pycache__", ".git", "node_modules", "scratch", ".cline"}
DYNAMIC = {"import_module", "__import__", "exec", "eval", "spec_from_file_location", "run_path"}
DB = {"execute", "executemany", "read_sql", "read_sql_query", "to_sql", "connect", "create_engine", "cursor"}
ROUTING = {"Page", "navigation", "switch_page", "page_link"}
DATA_EXT = (".db", ".sqlite", ".csv", ".json", ".parquet", ".log")

files = [p for p in sorted(ROOT.rglob("*.py")) if not SKIP & set(p.parts)]
local = {p.stem for p in files}

def call_name(n):
    f = n.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)

lines = ["# PROJECT_MAP (auto-generated, edit by hand after)", "", "Note: tests/test_home_titles.py and tests/test_home_sections.py are ignored (collect_ignore in tests/conftest.py) because they test the old tile layout.", ""]
pages = sorted(pathlib.Path("pages").glob("*.py")) if pathlib.Path("pages").exists() else []
if pages:
    lines += ["Streamlit page order (pages/): " + ", ".join(p.name for p in pages), ""]

for path in files:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception as e:
        lines.append(f"- {path}: PARSE ERROR {e}")
        continue
    doc = (ast.get_docstring(tree) or "TODO: describe").splitlines()[0][:80]
    imports, flags, data = set(), set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imports.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            imports.add(n.module.split(".")[0])
        elif isinstance(n, ast.Call):
            nm = call_name(n)
            if nm in DYNAMIC: flags.add(f"dynamic:{nm}")
            elif nm in DB: flags.add(f"db:{nm}")
            elif nm in ROUTING: flags.add(f"route:{nm}")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.endswith(DATA_EXT):
            data.add(n.value[:40])
    parts = [doc]
    if imports & local: parts.append("imports: " + ", ".join(sorted(imports & local)))
    if data: parts.append("data: " + ", ".join(sorted(data)))
    if flags: parts.append("flags: " + ", ".join(sorted(flags)))
    lines.append(f"- {path}: " + " | ".join(parts))

try:
    v = subprocess.run([sys.executable, "-m", "vulture", ".", "--exclude", ".venv,venv,myenv,scratch"],
                       capture_output=True, text=True).stdout.strip().splitlines()
    lines += ["", f"Possible dead code: {len(v)} items (run `vulture .` to see them)"]
except Exception:
    pass

pathlib.Path("docs/PROJECT_MAP.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=line", "-rf", "-p", "no:cacheprovider"],
                   capture_output=True, text=True)
out = r.stdout.splitlines()
failed = [l for l in out if l.startswith("FAILED")]
summary = next((l for l in reversed(out) if " passed" in l or " failed" in l), "exit code %d, %d FAILED lines" % (r.returncode, len(failed)))
t = ["# TEST_FAILURE_BASELINE (auto-generated)", "", f"Summary: {summary}", ""]
for f in failed:
    t.append(f"- {f}")
    t.append("  Suspected cause: TODO")
pathlib.Path("docs/TEST_FAILURE_BASELINE.md").write_text("\n".join(t) + "\n", encoding="utf-8")

print("Wrote PROJECT_MAP.md and TEST_FAILURE_BASELINE.md")

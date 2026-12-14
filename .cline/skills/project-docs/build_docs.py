"""Read-only project audit. Writes docs/PROJECT_MAP.md.

Usage: python .cline/skills/project-docs/build_docs.py [--run-tests]
Without --run-tests, an existing TEST_FAILURE_BASELINE.md is left untouched.
Never opens .env or data files; it only parses .py files.
"""
import ast
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(".")
SKIP = {".venv", "venv", "myenv", "__pycache__", ".git", "node_modules", "scratch", ".cline", "docs", "OLD", "New files", "_archive", "backups"}
DYNAMIC = {"import_module", "__import__", "exec", "eval", "spec_from_file_location", "run_path"}
DB = {"execute", "executemany", "read_sql", "read_sql_query", "to_sql", "connect", "create_engine", "cursor"}
ROUTING = {"Page", "navigation", "switch_page", "page_link"}
DATA_EXT = (".db", ".sqlite", ".csv", ".json", ".parquet", ".log")
CACHE = {"cache_data", "cache_resource", "lru_cache", "cache"}
NET_BASES = {"requests", "httpx", "session", "client", "aiohttp", "feedparser"}
NET_ATTRS = {"get", "post", "put", "request", "stream", "parse"}
NET_FUNCS = {"urlopen", "build_payload", "interest_over_time", "interest_by_region",
             "related_queries", "related_topics"}


def skipped(p):
    return bool(SKIP & set(p.parts)) or any("backup" in x.lower() for x in p.parts)


files = [p for p in sorted(ROOT.rglob("*.py")) if not skipped(p)]
local = {p.stem for p in files}


def call_name(n):
    f = n.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def base_name(f):
    while isinstance(f, ast.Attribute):
        f = f.value
    return f.id if isinstance(f, ast.Name) else None


def deco_name(d):
    d = d.func if isinstance(d, ast.Call) else d
    return d.attr if isinstance(d, ast.Attribute) else getattr(d, "id", None)


def const_str(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


class Scan(ast.NodeVisitor):
    def __init__(self):
        self.imports, self.flags, self.data, self.env = set(), set(), set(), set()
        self.fn = []   # stack: is the current function cache-decorated?
        self.loop = 0

    def visit_FunctionDef(self, n):
        self.fn.append(any(deco_name(d) in CACHE for d in n.decorator_list))
        saved, self.loop = self.loop, 0
        self.generic_visit(n)
        self.loop = saved
        self.fn.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_For(self, n):
        self.loop += 1
        self.generic_visit(n)
        self.loop -= 1

    visit_While = visit_For
    visit_AsyncFor = visit_For

    def visit_Import(self, n):
        self.imports.update(a.name.split(".")[0] for a in n.names)

    def visit_ImportFrom(self, n):
        if n.module:
            self.imports.update(n.module.split("."))
            self.imports.update(a.name for a in n.names)

    def visit_Constant(self, n):
        if isinstance(n.value, str) and n.value.endswith(DATA_EXT):
            self.data.add(n.value[:40])

    def visit_Subscript(self, n):
        v = n.value
        if isinstance(v, ast.Attribute) and v.attr in {"environ", "secrets"}:
            s = const_str(n.slice)
            if s:
                self.env.add(s)
        self.generic_visit(n)

    def visit_Call(self, n):
        nm, base = call_name(n), base_name(n.func)
        if nm in DYNAMIC:
            self.flags.add(f"dynamic:{nm}")
        elif nm in DB:
            self.flags.add(f"db:{nm}")
        elif nm in ROUTING:
            self.flags.add(f"route:{nm}")
        if (nm in NET_ATTRS and base in NET_BASES) or nm in NET_FUNCS:
            tag = f"net:{nm}"
            if not (self.fn and self.fn[-1]):
                tag += "(no cache decorator)"
            if self.loop:
                tag += "(in loop)"
            self.flags.add(tag)
        if nm == "getenv" or (nm == "get" and base == "os"):
            s = const_str(n.args[0]) if n.args else None
            if s:
                self.env.add(s)
        self.generic_visit(n)


lines = ["# PROJECT_MAP (auto-generated, read-only audit; edit by hand after)", ""]
lines += ["Flags: net = possible live API call (decorator check is per-function, a caller may cache it);",
          "db = database access; dynamic = import/exec the map cannot follow; env = key NAMES only.", ""]

pages = sorted(ROOT.glob("[0-9]*_*.py")) + sorted(pathlib.Path("pages").glob("*.py"))
if pages:
    lines += ["Page files: " + ", ".join(p.name for p in pages), ""]

for path in files:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception as e:
        lines.append(f"- {path}: PARSE ERROR {e}")
        continue
    doc = (ast.get_docstring(tree) or "TODO: describe").splitlines()[0][:80]
    s = Scan()
    s.visit(tree)
    parts = [doc]
    if s.imports & local:
        parts.append("imports: " + ", ".join(sorted(s.imports & local)))
    if s.data:
        parts.append("data: " + ", ".join(sorted(s.data)))
    if s.env:
        parts.append("env: " + ", ".join(sorted(s.env)))
    if s.flags:
        parts.append("flags: " + ", ".join(sorted(s.flags)))
    lines.append(f"- {path}: " + " | ".join(parts))

try:
    r = subprocess.run([sys.executable, "-m", "vulture", ".", "--exclude",
                        ".venv,venv,myenv,scratch,*backup*"], capture_output=True, text=True)
    if "No module named" in r.stderr:
        lines += ["", "Possible dead code: vulture not installed"]
    else:
        n_items = len(r.stdout.strip().splitlines())
        lines += ["", f"Possible dead code: {n_items} items (report only; run vulture . to see them)"]
except Exception:
    pass

docs = pathlib.Path("docs")
docs.mkdir(exist_ok=True)
(docs / "PROJECT_MAP.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
written = ["PROJECT_MAP.md"]

baseline = docs / "TEST_FAILURE_BASELINE.md"
if "--run-tests" in sys.argv:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=line", "-rf", "-p", "no:cacheprovider"],
                       capture_output=True, text=True)
    out = r.stdout.splitlines()
    failed = [l for l in out if l.startswith("FAILED")]
    summary = next((l for l in reversed(out) if " passed" in l or " failed" in l),
                   "exit code %d, %d FAILED lines" % (r.returncode, len(failed)))
    t = ["# TEST_FAILURE_BASELINE (auto-generated)", "", f"Summary: {summary}", ""]
    for f in failed:
        t += [f"- {f}", "  Suspected cause: TODO"]
    baseline.write_text("\n".join(t) + "\n", encoding="utf-8")
    written.append("TEST_FAILURE_BASELINE.md")
elif not baseline.exists():
    baseline.write_text("# TEST_FAILURE_BASELINE\n\nNot generated yet. Run with --run-tests.\n", encoding="utf-8")
    written.append("TEST_FAILURE_BASELINE.md (stub)")

print("Wrote " + ", ".join(written))

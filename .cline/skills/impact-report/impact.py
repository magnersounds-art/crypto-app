"""Impact report (read-only): what an edit to a file could affect.

Usage: python .cline/skills/impact-report/impact.py FILE [FILE ...]   (run from the project root)
Shows what imports each file, what it touches (data, database, network, env key names)
and which tests import it directly or indirectly. Never opens .env or data files.
"""
import ast
import pathlib
import sys

ROOT = pathlib.Path(".")
SKIP = {".venv", "venv", "myenv", "__pycache__", ".git", "node_modules", "scratch", ".cline", "docs",
        "OLD", "New files", "_archive", "backups"}
DATA_EXT = (".db", ".sqlite", ".csv", ".json", ".parquet", ".log")
CACHE = {"cache_data", "cache_resource", "lru_cache", "cache"}
NET_BASES = {"requests", "httpx", "session", "client", "aiohttp", "feedparser"}
NET_ATTRS = {"get", "post", "put", "request", "stream", "parse"}
NET_FUNCS = {"urlopen", "build_payload", "interest_over_time", "interest_by_region",
             "related_queries", "related_topics"}
DB = {"execute", "executemany", "read_sql", "read_sql_query", "to_sql", "connect", "create_engine", "cursor"}


def skipped(p):
    return bool(SKIP & set(p.parts)) or any("backup" in x.lower() for x in p.parts)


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


class Scan(ast.NodeVisitor):
    def __init__(self, pkg, doc_ids):
        self.pkg, self.doc_ids = pkg, doc_ids
        self.imported, self.pyrefs, self.data, self.env, self.flags = set(), set(), set(), set(), set()
        self.fn, self.loop = [], 0

    def visit_Import(self, n):
        self.imported.update(a.name for a in n.names)

    def visit_ImportFrom(self, n):
        if n.level:
            keep = max(0, len(self.pkg) - (n.level - 1))
            mod = ".".join(self.pkg[:keep] + (n.module.split(".") if n.module else []))
        else:
            mod = n.module or ""
        if mod:
            self.imported.add(mod)
        self.imported.update((mod + "." + a.name) if mod else a.name for a in n.names)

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

    def visit_Constant(self, n):
        if isinstance(n.value, str) and id(n) not in self.doc_ids:
            if n.value.endswith(DATA_EXT):
                self.data.add(n.value[:40])
            if n.value.endswith(".py"):
                self.pyrefs.add(n.value.replace("\\", "/").split("/")[-1])

    def visit_Subscript(self, n):
        v = n.value
        if isinstance(v, ast.Attribute) and v.attr in {"environ", "secrets"}:
            if isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
                self.env.add(n.slice.value)
        self.generic_visit(n)

    def visit_Call(self, n):
        nm, base = call_name(n), base_name(n.func)
        if nm in DB:
            self.flags.add(f"db:{nm}")
        if (nm in NET_ATTRS and base in NET_BASES) or nm in NET_FUNCS:
            tag = f"net:{nm}"
            if not (self.fn and self.fn[-1]):
                tag += "(no cache decorator)"
            if self.loop:
                tag += "(in loop)"
            self.flags.add(tag)
        if nm == "getenv" or (nm == "get" and base == "os"):
            if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                self.env.add(n.args[0].value)
        self.generic_visit(n)


files = [p for p in sorted(ROOT.rglob("*.py")) if not skipped(p)]
file_set = set(files)


def names_for(p):
    parts = p.with_suffix("").parts
    names = {".".join(parts)}
    if parts[-1] == "__init__" and len(parts) > 1:
        names.add(".".join(parts[:-1]))
    if len(parts) == 1 or (parts[0] == "logic" and len(parts) == 2):
        names.add(parts[-1])   # importable by bare name (root, or logic/ on sys.path)
    return names


index, by_file = {}, {}
for p in files:
    for nm in names_for(p):
        index.setdefault(nm, set()).add(p)
    by_file.setdefault(p.name, set()).add(p)

info = {}
for p in files:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except Exception:
        continue
    doc_ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                doc_ids.add(id(first.value))
    s = Scan(list(p.parent.parts) if p.parent != ROOT else [], doc_ids)
    s.visit(tree)
    info[p] = s

deps = {}
for p, s in info.items():
    d = set()
    for nm in s.imported:
        d |= index.get(nm, set())
        sib = p.parent / (nm + ".py")
        if "." not in nm and sib in file_set:
            d.add(sib)
    for ref in s.pyrefs:           # page files, spec_from_file_location, AppTest.from_file ...
        d |= by_file.get(ref, set())
    d.discard(p)
    deps[p] = d

rev = {}
for p, d in deps.items():
    for q in d:
        rev.setdefault(q, set()).add(p)


def is_test(p):
    return p.parts[0] == "tests" and p.name.startswith("test_")


def affected(t):
    direct = set(rev.get(t, ()))
    seen, todo = set(direct), list(direct)
    while todo:
        for y in rev.get(todo.pop(), ()):
            if y != t and y not in seen:
                seen.add(y)
                todo.append(y)
    return direct, seen - direct


def fmt(items, n=12):
    items = sorted(str(x) for x in items)
    if not items:
        return "none"
    return ", ".join(items[:n]) + (f" (+{len(items) - n} more)" if len(items) > n else "")


conftest = pathlib.Path("tests/conftest.py")
conftest_text = conftest.read_text(encoding="utf-8") if conftest.exists() else ""


def report(arg):
    p = pathlib.Path(arg)
    if p not in info:
        found = [q for q in info if q.name == p.name]
        if len(found) != 1:
            print(f"== {arg}: not found or ambiguous ({len(found)} matches)\n")
            return
        p = found[0]
    s = info[p]
    direct, indirect = affected(p)
    td = sorted(x for x in direct if is_test(x))
    ti = sorted(x for x in indirect if is_test(x))
    sd = [x for x in direct if not is_test(x)]
    si = [x for x in indirect if not is_test(x)]
    page_hit = any(x.name[0].isdigit() for x in direct | indirect)
    full = page_hit or len(sd) + len(si) >= 3 or not td
    why = []
    if page_hit:
        why.append("a page file is affected")
    if len(sd) + len(si) >= 3:
        why.append(f"{len(sd) + len(si)} other modules depend on it")
    if not td:
        why.append("no direct test")

    print(f"== {p}")
    print("Imports (project files): " + fmt(deps.get(p, ())))
    print("Imported directly by:    " + fmt(sd))
    print("Indirectly affected:     " + fmt(si))
    print("Data files named:        " + fmt(s.data))
    print("Env key names:           " + fmt(s.env))
    print("Database / network:      " + fmt(s.flags))
    print("Tests that import it:    " + fmt(td))
    print("Tests reaching it:       " + fmt(ti))
    run = td or ti
    if run:
        print("Run first:               pytest -q --tb=short " + " ".join(str(x) for x in run[:15]))
    print("Full suite recommended:  " + ("yes (" + "; ".join(why) + ")" if full else "no"))
    if (s.data or any(f.startswith("db:") for f in s.flags)) and p.stem not in conftest_text:
        print("WARNING: touches data/database but is not in tests/conftest.py. Check test isolation.")
    if any(f.startswith("net:") for f in s.flags):
        print("NOTE: network calls here. Tests must mock them (pytest blocks the network).")
    print()


if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(0)
for a in sys.argv[1:]:
    report(a)

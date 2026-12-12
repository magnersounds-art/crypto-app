"""Mutation check: deliberately break key rules in a temporary copy and confirm the test suite fails.

    python tools/mutation_check.py

Exit code 0 only if every mutant is caught.
"""
import os, pathlib, shutil, subprocess, sys, tempfile
SRC = str(pathlib.Path(__file__).resolve().parent.parent)
WORK = tempfile.mkdtemp(prefix="nsmut_")
MUTS = [
 ("novelty gate ignored", "classification.py", 'significance >= C.BREAKING_MIN_SIGNIFICANCE, "value": significance', None, 'novelty": {"passed": novelty >= C.BREAKING_MIN_NOVELTY', 'novelty": {"passed": True'),
 ("source gate always passes", "classification.py", None, None, '"source_support": {"passed": two_pub or top_tier_source', '"source_support": {"passed": True'),
 ("routine cap removed", "significance.py", None, None, 'pts = min(pts, C.ROUTINE_SIGNIFICANCE_CAP)', 'pts = pts + 20'),
 ("syndicated copies counted", "confirmation.py", None, None, 'reasons = [] if pub.tier == "P" else _copy_evidence(a, pos, others)', 'reasons = []'),
 ("popularity added to score", "scorer.py", None, None, 'total = max(0, min(C.TOTAL_MAX_POINTS, sum(c.points for c in comps.values())))', 'total = max(0, min(C.TOTAL_MAX_POINTS, sum(c.points for c in comps.values()) + int(pop["score"]/10)))'),
 ("clustering ignores conflicts", "clustering.py", None, None, 'if any(r.verdict == "conflict" for _, r in rels):\n                continue', 'pass'),
 ("asset conflict removed", "clustering.py", None, None, 'if a.assets and b.assets and not (a.assets & b.assets):', 'if False:'),
 ("unknown date treated as fresh", "recency.py", None, None, 'return ComponentResult(NAME, 0, MAX, ev, {"date_statuses": dict(statuses), "age_hours": None}), "unknown_date", None', 'return ComponentResult(NAME, 10, MAX, ev, {"date_statuses": dict(statuses), "age_hours": None}), "unknown_date", None'),
 ("ranking counted as confirmation", "confirmation.py", None, None, 'n = len(counted)\n', 'n = len(counted) + 2\n'),
 ("same publisher counted twice", "confirmation.py", None, None, 'if gkey in seen_groups:', 'if False:'),
 ("naive datetime assumed UTC", "dates.py", None, None, 'return None, STATUS_NAIVE', 'dt = dt.replace(tzinfo=timezone.utc)'),
 ("significance clamp removed", "significance.py", None, None, 'pts = max(0, min(MAX, pts))', 'pass'),
 ("no history cap on novelty", "novelty.py", None, None, 'pts, status = C.NOVELTY_NEW_UNVERIFIED, "new_unverified"', 'pts, status = 10, "new_unverified"'),
 ("window not enforced", "scorer.py", None, None, 'if d["window"] == "outside_window" and not include_out_of_window:', 'if False:'),
 ("registry ignores tier P", "credibility.py", None, None, 'pts = C.TIER_POINTS[best]', 'pts = C.TIER_POINTS["2"]'),
]
bad=0
for name, f, _a, _b, old, new in MUTS:
    d=os.path.join(WORK,"copy"); shutil.rmtree(d, ignore_errors=True); shutil.copytree(SRC, d, ignore=shutil.ignore_patterns("__pycache__","tools","docs"))
    p=os.path.join(d,"news_scoring",f); s=open(p).read()
    if old not in s: print("!! pattern missing for", name); bad+=1; continue
    open(p,"w").write(s.replace(old,new,1))
    r=subprocess.run([sys.executable,"-m","unittest","discover","-s","tests","-t","."],cwd=d,capture_output=True,text=True)
    tail=r.stderr.strip().splitlines()[-1]
    caught = r.returncode!=0
    print(("CAUGHT " if caught else "MISSED ")+name+"  ->", tail)
    bad += (not caught)
print("uncaught mutants:", bad)
shutil.rmtree(WORK, ignore_errors=True)
sys.exit(1 if bad else 0)

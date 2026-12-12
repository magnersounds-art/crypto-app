"""Run the fictional example and write examples/example_output.json.

    python examples/run_example.py
"""
import json
import pathlib
import sys
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from news_scoring import run_scoring  # noqa: E402

data = json.loads((ROOT / "examples" / "example_input.json").read_text(encoding="utf-8"))
now = datetime.fromisoformat(data["now"])
report = run_scoring(data["articles"], data["external_signals"], now=now, history=data["history"],
                     include_out_of_window=True)

print("now = %s | stories = %d | out-of-window excluded = %d\n" % (now.isoformat(), len(report.stories), report.excluded_out_of_window))
print("%-15s %5s  %-3s %-3s %-3s %-3s %-3s %-3s  %-4s %-5s  %s" % (
    "CLASS", "SCORE", "SIG", "MKT", "SRC", "CNF", "NOV", "REC", "PUBS", "POPUL", "HEADLINE"))
for s in report.stories:
    c = s.components
    print("%-15s %5d  %-3d %-3d %-3d %-3d %-3d %-3d  %-4d %-5g  %s" % (
        s.classification, s.score, c["significance"].points, c["market_impact"].points, c["source_credibility"].points,
        c["independent_confirmation"].points, c["novelty"].points, c["recency"].points, s.independent_publishers,
        s.popularity["score"], s.headline))

out = {"now": data["now"], "stories": [s.to_dict() for s in report.stories],
       "excluded_out_of_window": report.excluded_out_of_window, "skipped_inputs": report.skipped_inputs}
(ROOT / "examples" / "example_output.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
print("\nWrote examples/example_output.json")

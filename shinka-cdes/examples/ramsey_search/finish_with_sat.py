"""
finish_with_sat.py - the AI gets close, the SAT solver finishes.

Takes the near-miss graph from an evolved program's results, keeps most of it fixed, frees every
friendship that touches a few chosen guests, and asks the exact SAT search to fill those in so the
graph has no triangle and no independent 8-set. Tries the bad set's guests first, then more.

    python finish_with_sat.py results\results_r38_heurica_feedback\gen_6\results\metrics.json
"""
import json, sys, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ramsey_core as core
import sp_lib
from subproblem import Subproblem, solve
from r38_evaluate import examples

path = sys.argv[1]
r, s = 3, 8
rows = json.load(open(path))["private"]["rows"]
n = len(rows)
print(f"Start: {n} guests, mistakes (triangles, independent {s}-sets) = {core.violations(rows, n, r, s)}")
bad = examples(rows, n, s, False, limit=50) + examples(rows, n, r, True, limit=50)
order = []
for grp in bad:
    for v in grp:
        if v not in order:
            order.append(v)
order += [v for v in range(n) if v not in order]          # then everyone else
for k in (2, 4, 6, 8, 10, 12):
    free = order[:k]
    t = time.time()
    res = solve(Subproblem.from_dict(sp_lib.free_vertices(rows, free)), r, s,
                conflicts=None, seconds=60, out_dir=os.path.join(HERE, "results", "finished"))
    print(f"  free guests {free}: {res['status'].upper()} ({time.time() - t:.1f} s)")
    if res["status"] == "sat":
        g = res.get("graph6")
        print(f"\n*** PERFECT {n}-guest party found. graph6: {g}")
        print(f"    saved: {res.get('witness_file')}")
        good = json.load(open(res["witness_file"]))["rows"]
        print(f"    re-check with the checker: {core.violations(good, n, r, s)}  (should be (0, 0))")
        break
else:
    print("No fix found by freeing up to 12 guests.")

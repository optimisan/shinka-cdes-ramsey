"""Try 4 solver settings on one pattern. Usage: python hard_patterns.py r s n k m setting seconds
settings: baseline | degree | short50 | short50+degree   (short50 needs subproblem_select_hook.patch)"""
import sys, time, json
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from subproblem import Subproblem, solve
def shortest(k):
    return lambda fresh, ctx: sorted(range(len(fresh)), key=lambda i: len(fresh[i][0]))[:k]
CFG = {"baseline": dict(), "degree": dict(degree=True),
       "short50": dict(select=shortest(50)), "short50+degree": dict(select=shortest(50), degree=True)}
r, s, n, k, m, name, secs = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), sys.argv[6], float(sys.argv[7])
t = time.time()
res = solve(Subproblem.block_circulant(k, m, n), r, s, conflicts=None, seconds=secs, **CFG[name])
print(json.dumps(dict(inst=f"R({r},{s};{n}) {k}x{m}", cfg=name, status=res["status"], iters=res.get("iterations"),
      conflicts=res.get("conflicts"), sec=round(time.time()-t,1))), flush=True)

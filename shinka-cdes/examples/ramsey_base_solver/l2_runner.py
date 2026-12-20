"""
Fixed harness, Level 2: run an evolved improve(ctx) once, in its own process, under a CPU
budget.

    python l2_runner.py <program_path> <context json file>

Prints one line "RESULT_JSON:{...}" with {"candidates": [...], "log": {...}, "cpu": ...}.
A candidate is {"rows": [int bitmask per vertex], "base": base name or None,
"keep": [base vertex of new vertex 0, of new vertex 1, ...]} (base and keep optional: a claim
that vertices 0..len(keep)-1 induce the base graph on `keep`; the evaluator checks the claim
and then only searches for bad sets that touch the other vertices). NOTHING here is evolved.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import sys
import time
import traceback
from typing import Any, Dict, List, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import base_kernel as bk  # noqa: E402
import checker  # noqa: E402
import cyclotomy  # noqa: E402


class BudgetExceeded(BaseException):
    """CPU budget spent. BaseException so `except Exception` in evolved code cannot swallow it."""


class Base:
    """A certified good graph: no K_r for the instance's r and independence number `alpha`
    (proven by the evaluator before the program runs)."""

    def __init__(self, d: Dict[str, Any]):
        self.name: str = d["name"]
        self.n: int = d["n"]
        self.alpha: int = d["alpha"]
        self.p: Optional[int] = d.get("p")
        self.S: Optional[List[int]] = d.get("S")          # connection set if circulant
        self.rows: List[int] = [int(x) for x in d["rows"]]

    def __repr__(self) -> str:
        return f"Base({self.name}, n={self.n}, alpha={self.alpha})"


def _plain(c: Any) -> Dict[str, Any]:
    if isinstance(c, (list, tuple)):
        c = {"rows": list(c)}
    if not isinstance(c, dict) or "rows" not in c:
        raise TypeError("a candidate must be a dict with 'rows' (or a list of rows)")
    out = {"rows": [int(x) for x in c["rows"]]}
    if c.get("base") is not None:
        out["base"] = str(c["base"])
        out["keep"] = [int(x) for x in c.get("keep", [])]
    return out


class L2Context:
    """Inputs and exact oracles for improve(ctx)."""

    def __init__(self, d: Dict[str, Any]):
        self.r, self.s = d["r"], d["s"]
        self.seed = d["seed"]
        self.budget = d["budget"]
        self.bases: List[Base] = [Base(b) for b in d["bases"]]
        self.kernel = bk.load()
        self.notes: Dict[str, Any] = {}
        self.reported: List[Dict[str, Any]] = []
        self._t0 = time.process_time()

    def time_left(self) -> float:
        return self.budget - (time.process_time() - self._t0)

    def log(self, **kw) -> None:
        self.notes.update({k: v for k, v in kw.items() if isinstance(v, (int, float, str, bool))})

    def report(self, candidate) -> None:
        """Keep a candidate (same format as the return value) in case the budget runs out.
        The last 5 reported are kept."""
        self.reported = (self.reported + [_plain(candidate)])[-5:]

    # ---- helpers from the base solver (exact, trusted) ----
    def graph(self, rows: Sequence[int]) -> "bk.Graph":
        """Kernel graph: find_independent / count_independent / list_independent / find_clique
        ... restricted to a vertex subset (int bitmask), each with a node limit."""
        return self.kernel.graph(list(rows))

    def circulant(self, p: int, S: Sequence[int]) -> "bk.Graph":
        return self.kernel.circulant(p, checker.normalise_S(p, S))

    def cyclotomic(self, p: int, k: int) -> cyclotomy.CyclotomicBase:
        return cyclotomy.CyclotomicBase(p, k)

    def check(self, rows: Sequence[int], certified: Sequence[int] = (), certified_alpha: Optional[int] = None,
              limit: int = 200_000_000) -> Dict[str, Any]:
        """The evaluator's exact check (single process here): valid True/False/None, witness."""
        return checker.check_graph(rows, self.r, self.s, certified, certified_alpha, workers=1, limit=limit)

    def count_violations(self, rows: Sequence[int], certified: Sequence[int] = (),
                         certified_alpha: Optional[int] = None, cap: int = 10_000,
                         limit: int = 50_000_000) -> Dict[str, Any]:
        """#K_r + #independent s-sets (capped)."""
        return checker.count_violations(rows, self.r, self.s, certified, certified_alpha, cap=cap,
                                        workers=1, limit=limit)

    induced = staticmethod(checker.induced_rows)


def _on_budget(signum, frame):
    raise BudgetExceeded()


def main() -> None:
    program_path, ctx_path = sys.argv[1], sys.argv[2]
    with open(ctx_path) as f:
        d = json.load(f)
    out: Dict[str, Any] = {}
    proto_out = sys.stdout
    sys.stdout = sys.stderr
    try:
        spec = importlib.util.spec_from_file_location("evolved_l2", program_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        ctx = L2Context(d)
        if hasattr(signal, "SIGPROF"):  # Linux/macOS only; on Windows the program watches ctx.time_left()
            signal.signal(signal.SIGPROF, _on_budget)
            signal.setitimer(signal.ITIMER_PROF, max(0.1, float(d["budget"])))
        res = None
        try:
            res = mod.improve(ctx)
        except BudgetExceeded:
            out["note"] = "CPU budget spent; used ctx.report()" if ctx.reported else \
                "CPU budget spent and nothing reported"
        finally:
            if hasattr(signal, "SIGPROF"):
                signal.setitimer(signal.ITIMER_PROF, 0)
        if res is None:
            cands = list(ctx.reported)
        elif isinstance(res, dict):
            cands = [_plain(res)]
        else:
            cands = [_plain(c) for c in res]
        out.update(status="ok", candidates=cands, log=ctx.notes, cpu=round(time.process_time() - ctx._t0, 2))
    except BaseException:  # noqa: B902
        out = {"status": "error", "error": traceback.format_exc()[-2000:]}
    proto_out.write("RESULT_JSON:" + json.dumps(out) + "\n")
    proto_out.flush()


if __name__ == "__main__":
    main()

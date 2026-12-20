"""
Fixed harness, Level 1: run an evolved choose_connection_set(ctx) once, in its own process,
under a CPU budget.

    python l1_runner.py <program_path> <context json file>

Prints one line "RESULT_JSON:{...}" with {"S": [...], "log": {...}, "cpu": ...} or an error.
The program never sees the score; it gets an L1Context with the base builder (cyclotomic
classes) and exact circulant oracles from the trusted kernel. NOTHING in this file is evolved.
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


class L1Context:
    """Inputs and exact oracles for choose_connection_set(ctx). Distances are ints in 1..p-1
    (d and p - d mean the same edge); S is any iterable of distances."""

    def __init__(self, d: Dict[str, Any]):
        self.r, self.s, self.p = d["r"], d["s"], d["p"]
        self.seed = d["seed"]
        self.budget = d["budget"]                   # CPU seconds
        self.kernel = bk.load()
        self.g = cyclotomy.primitive_root(self.p)   # smallest primitive root mod p
        self.ks: List[int] = cyclotomy.useful_k(self.p)   # k | p-1 with classes of >= 4 distances
        self.notes: Dict[str, Any] = {}
        self.reported: Optional[List[int]] = None
        self._bases: Dict[int, cyclotomy.CyclotomicBase] = {}
        self._t0 = time.process_time()

    # ---- budget and bookkeeping ----
    def time_left(self) -> float:
        return self.budget - (time.process_time() - self._t0)

    def report(self, S: Sequence[int]) -> None:
        """Keep S as the answer if the budget runs out before choose_connection_set returns."""
        self.reported = checker.normalise_S(self.p, S)

    def log(self, **kw) -> None:
        """Record a few numbers or short strings for the evaluator feedback."""
        self.notes.update({k: v for k, v in kw.items() if isinstance(v, (int, float, str, bool))})

    # ---- base builder ----
    def base(self, k: int) -> cyclotomy.CyclotomicBase:
        """Cyclotomic classes for k | p-1: .classes (lists of distances in 1..(p-1)/2, each
        closed under negation; merged in pairs when -1 is not a k-th power), .class_of(d)."""
        if k not in self._bases:
            self._bases[k] = cyclotomy.CyclotomicBase(self.p, k)
        return self._bases[k]

    def dlog(self, x: int) -> int:
        """Discrete log of x (nonzero mod p) to base ctx.g."""
        return cyclotomy.discrete_log(self.p)[x % self.p]

    # ---- exact circulant oracles (trusted kernel) ----
    def kr_count(self, S: Sequence[int], cap: int = 1, limit: int = 0) -> int:
        """Number of K_r through vertex 0 of C_p(S), capped (0 means K_r-free). ~10 us.
        limit: optional node limit (the count is then a lower bound if it is hit)."""
        return self.kernel.circ_nbhd_cliques(self.p, S, self.r - 1, cap=cap, limit=limit).count

    def graph(self, S: Sequence[int]) -> "bk.Graph":
        """The circulant C_p(S) as a kernel graph (rows, nbrs, find_independent, ...)."""
        return self.kernel.circulant(self.p, checker.normalise_S(self.p, S))

    def residual_search(self, S: Sequence[int], t: int, limit: int = 0) -> "bk.Search":
        """Independent t-set among the non-neighbours of 0 (status found / none / limit).
        t = s - 1 decides the cell: "none" means alpha(C_p(S)) <= s - 1."""
        g = self.graph(S)
        return g.find_independent(t, subset=g.non_nbrs(0), limit=limit)

    def residual_count(self, S: Sequence[int], t: int, cap: int = 10 ** 6, limit: int = 0) -> "bk.Count":
        """Number of independent t-sets among the non-neighbours of 0 (= independent
        (t+1)-sets through vertex 0), capped; exact False if the node limit was hit."""
        g = self.graph(S)
        return g.count_independent(t, subset=g.non_nbrs(0), cap=cap, limit=limit)

    def check(self, S: Sequence[int], limit: int = 50_000_000) -> Dict[str, Any]:
        """The evaluator's exact check (checker.check_circulant) with a node limit:
        valid, k_r, alpha, alpha_exact, alpha_sets, ..."""
        return checker.check_circulant(self.p, S, self.r, self.s, limit=limit, extra_limit=limit)


def _on_budget(signum, frame):
    raise BudgetExceeded()


def main() -> None:
    program_path, ctx_path = sys.argv[1], sys.argv[2]
    with open(ctx_path) as f:
        d = json.load(f)
    out: Dict[str, Any] = {}
    proto_out = sys.stdout
    sys.stdout = sys.stderr          # the program's prints must not reach the result channel
    try:
        spec = importlib.util.spec_from_file_location("evolved_l1", program_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        ctx = L1Context(d)
        if hasattr(signal, "SIGPROF"):  # Linux/macOS only; on Windows the program watches ctx.time_left()
            signal.signal(signal.SIGPROF, _on_budget)
            signal.setitimer(signal.ITIMER_PROF, max(0.1, float(d["budget"])))
        S = None
        try:
            S = mod.choose_connection_set(ctx)
        except BudgetExceeded:
            out["note"] = "CPU budget spent; used ctx.report()" if ctx.reported else \
                "CPU budget spent and nothing reported"
        finally:
            if hasattr(signal, "SIGPROF"):
                signal.setitimer(signal.ITIMER_PROF, 0)
        if S is None:
            S = ctx.reported or []
        S = checker.normalise_S(ctx.p, [int(x) for x in S])
        out.update(status="ok", S=S, log=ctx.notes, cpu=round(time.process_time() - ctx._t0, 2))
    except BaseException:  # noqa: B902  (report everything, including errors at import)
        out = {"status": "error", "error": traceback.format_exc()[-2000:]}
    proto_out.write("RESULT_JSON:" + json.dumps(out) + "\n")
    proto_out.flush()


if __name__ == "__main__":
    main()

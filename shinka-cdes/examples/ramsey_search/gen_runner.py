"""
Fixed harness: run an evolved SUBPROBLEM GENERATOR once, in its own process, under a CPU budget.

    python gen_runner.py <program_path> <context json file>

Prints one line "RESULT_JSON:{...}" with {"specs": [...], "log": {...}} or an error.
The generator never sees the scoring, the SAT solver or the certificate store directly; it gets
a read-only GenContext and returns subproblem specs (plain dicts, see sp_lib.py).

Solve callback: ctx.solve(spec) / ctx.solve_many(specs) send specs to the EVALUATOR process
(one line "SOLVE_JSON:{...}" on stdout) and block on the reply ("REPLY_JSON:{...}" on stdin).
The evaluator solves them exactly through the shared certificate store, charges the conflicts
to a per-rung pool, and records the results for scoring, so nothing the generator does in its
own process can change a result. Solving happens in the evaluator and does not use the
generator's CPU budget. While generate() runs, print() goes to stderr so it cannot disturb
this protocol. Run by hand (no evaluator), the callback is off: ctx.solve_left() is 0.
NOTHING in this file is evolved.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ramsey_kernel  # noqa: E402
from sat_search import from_graph6  # noqa: E402


class BudgetExceeded(BaseException):
    """CPU budget spent. BaseException so `except Exception` in evolved code cannot swallow it."""


class GenContext:
    """Read-only inputs for generate(ctx)."""

    def __init__(self, d: Dict[str, Any]):
        self.r, self.s, self.n = d["r"], d["s"], d["n"]
        self.seed = d["seed"]
        self.max_subproblems = d["max_subproblems"]
        self.conflicts = d["conflicts"]            # SAT conflict budget per subproblem
        self.budget = d["budget"]                  # CPU seconds for generate()
        # good (r, s)-graphs on fewer vertices (list of adjacency-row lists), largest first
        self.seeds: List[List[int]] = [from_graph6(x) for x in d.get("seeds", [])]
        # best near misses at THIS n from earlier subproblems (any generation): (rows, violations)
        self.near_misses = [(from_graph6(g), v) for g, v in d.get("near_misses", [])]
        # what was already decided at this (r, s, n): [{"label", "status", "nvars"}]
        self.tried: List[Dict[str, Any]] = d.get("tried", [])
        self.kernel = ramsey_kernel.load()
        self.notes: Dict[str, Any] = {}
        self._t0 = time.process_time()
        # conflicts left for ctx.solve / ctx.solve_many at this rung (0: callback off)
        self._solve_left = int(d.get("solve_conflicts", 0))
        self._proto_out = None   # set by main(): the real stdout, for SOLVE_JSON requests

    def time_left(self) -> float:
        return self.budget - (time.process_time() - self._t0)

    def solve_left(self) -> int:
        """SAT conflicts left in this rung's pool for ctx.solve / ctx.solve_many."""
        return self._solve_left

    def solve(self, spec, conflicts: Optional[int] = None) -> Dict[str, Any]:
        """Solve one spec exactly now; see solve_many."""
        return self.solve_many([spec], conflicts)[0]

    def solve_many(self, specs, conflicts: Optional[int] = None) -> List[Dict[str, Any]]:
        """Solve specs exactly, in parallel, and return one result dict per spec, in order:
        status ("sat" | "unsat" | "budget" | "invalid" | "error" | "skipped"), label, conflicts,
        cached (answered by the certificate store, costs nothing), reason, nvars,
        start_violations / start_rows (a hinted spec's starting graph), best_violations /
        best_rows (SAT's best other graph, on "budget"), graph (rows, on "sat").
        conflicts: per-spec cap (default and maximum ctx.conflicts, minimum 1000). Each spec is
        charged the conflicts it used (at least 1000; nothing if cached) from ctx.solve_left();
        specs beyond the pool come back "skipped". Results count for the score like returned specs."""
        clean = [_plain(sp) for sp in specs]
        if not clean:
            return []
        if self._proto_out is None or self._solve_left <= 0:
            return [{"status": "skipped", "reason": "solve budget exhausted" if self._proto_out else
                     "no solver attached", "label": sp.get("label", "")} for sp in clean]
        self._proto_out.write("SOLVE_JSON:" + json.dumps({"specs": clean, "conflicts": conflicts}) + "\n")
        self._proto_out.flush()
        line = sys.stdin.readline()
        if not line.startswith("REPLY_JSON:"):
            raise RuntimeError("solve callback: no reply from the evaluator")
        reply = json.loads(line[len("REPLY_JSON:"):])
        self._solve_left = int(reply["left"])
        out = []
        for res in reply["results"]:
            for g6_key, rows_key in (("graph6", "graph"), ("best_graph6", "best_rows"), ("start_graph6", "start_rows")):
                if res.get(g6_key):
                    res[rows_key] = from_graph6(res[g6_key])
            out.append(res)
        return out

    def log(self, **kw) -> None:
        """Record a few numbers for the evaluator feedback."""
        self.notes.update({k: v for k, v in kw.items() if isinstance(v, (int, float, str, bool))})


def _plain(sp) -> Dict[str, Any]:
    if hasattr(sp, "to_dict"):
        sp = sp.to_dict()
    if not isinstance(sp, dict):
        raise TypeError(f"spec of type {type(sp).__name__}; expected dict")
    return json.loads(json.dumps(sp))  # plain JSON only


def _on_budget(signum, frame):
    raise BudgetExceeded()


def main() -> None:
    program_path, ctx_path = sys.argv[1], sys.argv[2]
    with open(ctx_path) as f:
        d = json.load(f)
    out: Dict[str, Any] = {}
    proto_out = sys.stdout
    sys.stdout = sys.stderr          # the generator's prints must not reach the protocol channel
    try:
        spec = importlib.util.spec_from_file_location("evolved_generator", program_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        ctx = GenContext(d)
        ctx._proto_out = proto_out if d.get("solve_conflicts") else None
        signal.signal(signal.SIGPROF, _on_budget)
        signal.setitimer(signal.ITIMER_PROF, max(0.1, float(d["budget"])))
        try:
            specs = mod.generate(ctx)
        except BudgetExceeded:
            specs = getattr(ctx, "partial", None)
            out["note"] = "CPU budget spent inside generate(); used ctx.partial" if specs else \
                "CPU budget spent inside generate() and no ctx.partial set"
        finally:
            signal.setitimer(signal.ITIMER_PROF, 0)
        if specs is None:
            specs = []
        if not isinstance(specs, list):
            raise TypeError(f"generate() must return a list of spec dicts, got {type(specs).__name__}")
        clean = [_plain(sp) for sp in specs]
        out.update(status="ok", specs=clean, log=ctx.notes, cpu=round(time.process_time() - ctx._t0, 2))
    except BaseException:  # noqa: B902  (report everything, including budget errors at import)
        out = {"status": "error", "error": traceback.format_exc()[-2000:]}
    proto_out.write("RESULT_JSON:" + json.dumps(out) + "\n")
    proto_out.flush()


if __name__ == "__main__":
    main()

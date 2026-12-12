"""
Fixed harness: run ONE Ramsey search task with an evolved solver, in its own process.

    python task_runner.py <program_path> '<task json>'

Prints a single JSON line (prefixed with RESULT_JSON:) describing the outcome.

Why a separate process per task:
  * hard isolation: a hung, leaking or crashing solver cannot take the evaluator down,
  * a CPU-time budget (ITIMER_PROF) that is robust to other evaluation jobs sharing the box,
  * the evolved code never sees the instance list, the scoring, or the other tasks.

NOTHING in this file is evolved.
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import signal
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ramsey_core as core  # noqa: E402
import ramsey_kernel  # noqa: E402


class BudgetExceeded(BaseException):
    """Raised inside the solver when its CPU budget is spent.

    Subclasses BaseException (not Exception) so `except Exception:` inside an evolved
    solver cannot swallow it.
    """


class Task:
    """Read-only description of one instance, handed to solve(task, ctx)."""

    __slots__ = ("r", "s", "n", "base", "m", "seed", "budget", "kind")

    def __init__(self, r: int, s: int, n: int, base: List[int], seed: int, budget: float, kind: str):
        self.r, self.s, self.n = r, s, n
        self.base = list(base)       # adjacency rows of the fixed induced prefix (may be empty)
        self.m = len(self.base)      # vertices 0..m-1 are fixed; only pairs touching >= m may change
        self.seed = seed             # use random.Random(task.seed); results must be reproducible
        self.budget = budget         # CPU seconds for this task
        self.kind = kind             # "free" or "extend" (informational only)

    def __repr__(self) -> str:
        return f"Task(R({self.r},{self.s}), n={self.n}, m={self.m}, kind={self.kind}, budget={self.budget}s)"


class SearchContext:
    """Services the harness offers to the solver."""

    def __init__(self, task: Task, t_start: float):
        self._task = task
        k = ramsey_kernel.load()
        # Compiled primitives (see ramsey_kernel.py), or None when unavailable or n > 64.
        # Solvers MUST work when this is None.
        self.kernel = k if (k is not None and k.supports(task.n)) else None
        self._count = self._count_fast if self.kernel is not None else self._count_py
        self._t0 = t_start
        self._best_adj: Optional[List[int]] = None
        self._best_viol: Optional[int] = None
        self._best_split = (None, None)
        self._n_reports = 0
        self._stats: Dict[str, Any] = {}
        self._trace: List[List[float]] = []   # (cpu_time, best_violations) checkpoints

    # -- budget -----------------------------------------------------------------
    def elapsed(self) -> float:
        return time.process_time() - self._t0

    def time_left(self) -> float:
        return self._task.budget - self.elapsed()

    # -- anytime reporting -----------------------------------------------------
    def report(self, adj: List[int]) -> int:
        """Hand the harness a candidate. It is checked (cost is charged to your budget)
        and kept if it is the best so far. Returns its true violation count
        (#K_r + #I_s, capped). Call it when you improve, not every step."""
        t = self._task
        self._n_reports += 1
        err = core.check_shape(adj, t.n) or (core.check_prefix(adj, t.base) if t.m else None)
        if err:
            raise ValueError(f"ctx.report got an invalid graph: {err}")
        kr, is_ = self._count(adj, 5000)
        v = kr + is_
        if self._best_viol is None or v < self._best_viol:
            self._best_viol, self._best_adj, self._best_split = v, list(adj), (kr, is_)
            self._trace.append([round(self.elapsed(), 3), v])
        return v

    def count_violations(self, adj: List[int], cap: int = 5000):
        """Reference (K_r count, I_s count) for a full graph. Slow-ish; charged to your budget."""
        return self._count(adj, cap)

    def _count_py(self, adj, cap):
        t = self._task
        return core.violations(adj, t.n, t.r, t.s, cap=cap)

    def _count_fast(self, adj, cap):
        t = self._task
        return self.kernel.graph(adj, limit=0).count(t.r, t.s, cap)

    # -- diagnostics fed back to the LLM ---------------------------------------
    def log(self, **stats: Any) -> None:
        """Record solver statistics (iterations, restarts, phase times, ...). Last value wins.
        These appear, truncated, in the text feedback shown to the next mutation."""
        for k, v in stats.items():
            if isinstance(v, (int, float, str, bool)) or v is None:
                self._stats[str(k)[:40]] = v if not isinstance(v, str) else v[:120]


def _load(program_path: str):
    spec = importlib.util.spec_from_file_location("program", program_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["program"] = module
    spec.loader.exec_module(module)
    return module


def run_task(program_path: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    task = Task(spec["r"], spec["s"], spec["n"], spec.get("base", []), spec["seed"],
                float(spec["budget"]), spec.get("kind", "free"))
    out: Dict[str, Any] = {"id": spec.get("id"), "status": "unsolved"}
    wall0 = time.time()
    try:
        module = _load(program_path)
        solve = getattr(module, "solve")
    except BaseException as e:  # noqa: BLE001
        out.update(status="error", error="import failed: " + "".join(
            traceback.format_exception_only(type(e), e)).strip()[-1500:])
        return out

    def _on_budget(signum, frame):
        raise BudgetExceeded()

    random.seed(task.seed)
    ctx = SearchContext(task, time.process_time())
    grace = 0.25 + 0.05 * task.budget
    signal.signal(signal.SIGPROF, _on_budget)
    signal.setitimer(signal.ITIMER_PROF, task.budget + grace)
    returned = None
    try:
        returned = solve(task, ctx)
    except BudgetExceeded:
        out["budget_exceeded"] = True
    except RecursionError as e:
        out.update(status="error", error="RecursionError: " + str(e)[:300])
    except MemoryError:
        out.update(status="error", error="MemoryError")
    except BaseException as e:  # noqa: BLE001
        tb = traceback.format_exc()
        out.update(status="error", error=tb[-1500:])
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, signal.SIG_DFL)

    cpu = ctx.elapsed()
    out["cpu"] = round(cpu, 3)
    out["wall"] = round(time.time() - wall0, 3)
    out["kernel"] = ctx.kernel is not None
    out["n_reports"] = ctx._n_reports
    out["stats"] = ctx._stats
    out["trace"] = ctx._trace[-8:]
    if out["status"] == "error":
        return out

    # Pick the final candidate: the returned graph if well-formed, else best reported.
    cand = None
    if returned is not None:
        err = core.check_shape(returned, task.n)
        if err is None and task.m:
            err = core.check_prefix(returned, task.base)
        if err:
            out.update(status="invalid_output", error=f"solve() returned a malformed graph: {err}")
            return out
        cand = list(returned)
    if cand is None and ctx._best_adj is not None:
        cand = ctx._best_adj
    if cand is None:
        out["status"] = "no_candidate"
        return out

    kr, is_ = ctx._count(cand, 100_000)
    if ctx._best_adj is not None and ctx._best_viol is not None and ctx._best_viol < kr + is_:
        cand, (kr, is_) = ctx._best_adj, ctx._count(ctx._best_adj, 100_000)
    out["viol_kr"], out["viol_is"] = kr, is_
    out["edges"] = sum(row.bit_count() for row in cand) // 2
    if kr + is_ == 0:
        out["status"] = "solved"
        out["adj"] = cand
        # solved but past budget (inside grace) still counts, at zero speed bonus
        out["cpu"] = round(min(cpu, task.budget), 3)
    return out


def main() -> None:
    program_path, spec_json = sys.argv[1], sys.argv[2]
    spec = json.loads(spec_json)
    res = run_task(program_path, spec)
    sys.stdout.flush()
    print("RESULT_JSON:" + json.dumps(res), flush=True)


if __name__ == "__main__":
    main()

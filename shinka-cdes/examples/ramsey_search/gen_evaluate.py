#!/usr/bin/env python3
"""
Evaluator for evolved SUBPROBLEM GENERATORS (evolution + SAT; see REPORT.md "Next steps").

The evolved program defines generate(ctx) -> list of subproblem specs (sp_lib.py). For each cell
R(r, s) and each rung n in (L-2, L-1, L), L = the known lower bound (so n = L is open):
  1. run generate(ctx) in a CPU-limited subprocess (gen_runner.py);
  2. solve every returned spec EXACTLY (subproblem.solve: CEGAR + CaDiCaL, degree bounds,
     deterministic conflict budget), in parallel, through a certificate store shared by the
     whole run (results/certs.sqlite): a spec already decided, or refining a family already
     proven empty, is answered from the store at no cost;
  3. any witness is verified twice (ramsey_core + networkx) and becomes a seed for the next rung.
While generate() runs it may also call ctx.solve(spec) / ctx.solve_many(specs): the evaluator
(SolveService) solves them the same way, at once, from a per-rung pool of
RAMSEY_GEN_SOLVE_CONFLICTS conflicts. Each spec is charged the conflicts it used, at least 1000,
and nothing if the store answers it. Those results are scored exactly like the returned specs,
so a generator can run its own loop (for example many small repairs that move the freed window).

Score per rung: 1.0 for a verified witness. Otherwise (see rung_value) the sum of
  - near-miss credit 0.5*exp(-ln(1+v)/3), where v is the fewest violations among the graphs this
    program produced (SAT's graphs and the starting graphs of its hinted specs), paid only if v is
    below the best near miss handed to it in ctx.near_misses. Returning a stored near miss, or a
    repair SAT cannot improve, earns nothing. (A hinted spec's first SAT model is usually the
    starting graph itself; solve() reports it as start_violations and keeps it out of
    best_violations.)
  - UNSAT credit 0.1 * (newly proven empty specs) / max_specs, for specs decided now (not from the
    store) with at least 1000 conflicts.
Rung weights (1, 2, 4): the top rung is a new lower bound. combined_score = sum over cells and
rungs. Deterministic for a given program and store (conflict budgets, not seconds; generator
randomness from ctx.seed). The near-miss reference comes from the shared store, so a score is
relative to the store's state when the program ran.

Environment:
  RAMSEY_GEN_CELLS      "4,6"          cells, ';'-separated "r,s" pairs
  RAMSEY_GEN_RUNGS      "-2,-1,0"      n = L + offset
  RAMSEY_GEN_USE_SEEDS  "0"            1: give known record graphs as seeds (off = calibration)
  RAMSEY_GEN_CONFLICTS  "500000"       SAT conflicts per subproblem
  RAMSEY_GEN_MAX_SPECS  "6"            subproblems per rung
  RAMSEY_GEN_CPU        "60"           CPU seconds for generate() per rung
  RAMSEY_GEN_SOLVE_CONFLICTS "3000000" conflict pool per rung for ctx.solve (0 turns it off)
  RAMSEY_EVAL_WORKERS   min(4, cores)  subproblems solved in parallel
  RAMSEY_CERTS          results/certs.sqlite
"""

from __future__ import annotations

import argparse
import contextlib
import select
import time
import json
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter
from multiprocessing import Pool
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ramsey_kernel  # noqa: E402
from evaluate import SOTA_LOWER, _save  # noqa: E402
from sat_search import load_graphs, to_graph6  # noqa: E402
from subproblem import CertStore, Subproblem, solve  # noqa: E402

RUNNER = os.path.join(HERE, "gen_runner.py")
RUNG_WEIGHTS = {-2: 1.0, -1: 2.0, 0: 4.0}
UNSAT_CREDIT = 0.1          # per rung, when every spec is a newly proven empty subproblem
UNSAT_MIN_CONFLICTS = 1000  # an UNSAT found with fewer conflicts is too easy to count
SOLVE_MIN_CHARGE = 1000     # least conflicts charged per spec solved through ctx.solve
SOLVE_MAX_SPECS = 2000      # most specs solved through ctx.solve per rung
SOLVE_FEEDBACK_LINES = 8    # ctx.solve results listed in the feedback, per rung
SEED_FILES = {(4, 6): "r46_35some.g6", (3, 13): "r3_13_60_alphaevolve.g6", (3, 12): "r3_12_52_alphaevolve.g6"}
SEED_DIR = os.path.join(HERE, "results", "sat", "seeds")


def near_credit(v: Optional[int]) -> float:
    return 0.0 if v is None else 0.5 * math.exp(-math.log1p(v) / 3)


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


_STORES: Dict[str, CertStore] = {}


def _store(path: str) -> CertStore:
    """One store connection per process: its parsed empty families are loaded once, then incrementally."""
    if path not in _STORES:
        _STORES[path] = CertStore(path)
    return _STORES[path]


def _solve_job(args) -> dict:
    spec, r, s, conflicts, certs_path, out_dir = args
    try:
        sp = Subproblem.from_dict(spec)
    except Exception as e:  # noqa: BLE001
        return {"status": "invalid", "error": f"{type(e).__name__}: {e}"[:300], "label": spec.get("label", "")}
    try:
        res = solve(sp, r, s, conflicts=conflicts, seconds=None, certs=_store(certs_path), out_dir=out_dir)
    except Exception as e:  # noqa: BLE001  (harness problem on this spec: report, do not crash the run)
        return {"status": "error", "error": f"{type(e).__name__}: {e}"[:300], "label": sp.name()}
    res["label"] = sp.name()
    res["free_groups"] = sp.nvars
    res["fixed_pairs"] = len(sp.fixed_edges) + len(sp.fixed_nonedges)
    return res


def _store_context(store: CertStore, r: int, s: int, n: int, limit: int = 40) -> Tuple[list, list]:
    """Recent results (tried) and the five best distinct near-miss graphs in the store: SAT's best
    graphs from budget-outs and the starting graphs (projected hints) of any spec."""
    tried, near = [], {}
    rows = store.db.execute("SELECT status, result FROM certs WHERE r=? AND s=? AND n=? ORDER BY created DESC",
                            (r, s, n)).fetchall()
    for status, result in rows[:limit]:
        res = json.loads(result)
        tried.append({"label": res.get("family", ""), "status": status, "nvars": res.get("nvars")})
    for status, result in rows:
        res = json.loads(result)
        for g6, v in ((res.get("best_graph6"), res.get("best_violations")),
                      (res.get("start_graph6"), res.get("start_violations"))):
            if g6 is not None and v is not None and v < near.get(g6, v + 1):
                near[g6] = v
    best = sorted(near.items(), key=lambda x: x[1])[:5]
    return tried, [list(x) for x in best]


def rung_value(results: List[dict], v_ref: Optional[int], max_specs: int) -> Tuple[float, dict]:
    """Value of one rung without a witness, and its parts.

    near: near_credit(v) for the fewest violations v among graphs this program produced (SAT's
          graphs and its own starting graphs; results answered from the store are not its own),
          and only if v is below v_ref, the best near miss the program was given. Handing back a
          graph from ctx.near_misses, or a repair that SAT cannot improve, earns nothing.
    unsat: UNSAT_CREDIT per newly decided empty spec (solved now, not from the store, and taking
          at least UNSAT_MIN_CONFLICTS conflicts), as a fraction of max_specs.
    """
    own = [x[k] for x in results if not x.get("cached")
           for k in ("best_violations", "start_violations") if x.get(k) is not None]
    v_own = min(own, default=None)
    improved = v_own is not None and (v_ref is None or v_own < v_ref)
    near = near_credit(v_own) if improved else 0.0
    new_unsat = sum(1 for x in results if x.get("status") == "unsat" and not x.get("cached")
                    and not x.get("reason") and (x.get("conflicts") or 0) >= UNSAT_MIN_CONFLICTS)
    unsat = UNSAT_CREDIT * min(new_unsat, max_specs) / max(1, max_specs)
    return near + unsat, dict(v_own=v_own, v_ref=v_ref, near=round(near, 4), new_unsat=new_unsat,
                              unsat=round(unsat, 4))


class SolveService:
    """Answers ctx.solve / ctx.solve_many for one rung: exact solving through the certificate
    store, in the evaluator's worker pool, charged to a deterministic conflict pool."""

    def __init__(self, pool, r: int, s: int, conflicts: int, total: int, certs_path: str, out_dir: str):
        self.pool, self.r, self.s = pool, r, s
        self.cap, self.left = conflicts, total
        self.certs_path, self.out_dir = certs_path, out_dir
        self.store = _store(certs_path)
        self.results: List[dict] = []   # every callback result, in order (scored like returned specs)
        self.calls = self.seconds = 0.0

    def _lookup(self, spec, conflicts: int) -> Optional[dict]:
        try:
            sp = Subproblem.from_dict(spec)
        except Exception:  # noqa: BLE001  (invalid: reported by the solve job)
            return None
        hit = self.store.lookup(sp, self.r, self.s, conflicts)
        if hit is not None:
            hit.update(label=sp.name(), free_groups=sp.nvars,
                       fixed_pairs=len(sp.fixed_edges) + len(sp.fixed_nonedges))
        return hit

    def handle(self, req: dict) -> dict:
        t0 = time.time()
        self.calls += 1
        specs = req.get("specs") or []
        want = req.get("conflicts")
        try:
            per = self.cap if want is None else max(SOLVE_MIN_CHARGE, min(self.cap, int(want)))
        except (TypeError, ValueError):
            per = self.cap
        out: List[Optional[dict]] = [None] * len(specs)
        jobs, idx, budgets = [], [], []
        reserved = 0
        for i, sp in enumerate(specs):
            label = sp.get("label", "") if isinstance(sp, dict) else ""
            if len(self.results) + len(jobs) >= SOLVE_MAX_SPECS:   # store answers count here too
                out[i] = {"status": "skipped", "reason": f"more than {SOLVE_MAX_SPECS} specs", "label": label}
                continue
            hit = self._lookup(sp, per)
            if hit is not None:             # the store knows the answer: free, even with the pool spent
                hit.update(charged=0, via="solve")
                self.results.append(hit)
                out[i] = hit
                continue
            avail = self.left - reserved
            if avail < SOLVE_MIN_CHARGE:
                out[i] = {"status": "skipped", "reason": "solve budget exhausted", "label": label}
                continue
            c = min(per, avail)
            reserved += c
            jobs.append((sp, self.r, self.s, c, self.certs_path, self.out_dir))
            idx.append(i)
            budgets.append(c)
        done = self.pool.map(_solve_job, jobs) if jobs else []
        for i, c, res in zip(idx, budgets, done):
            if res.get("status") == "invalid":
                charge = 0
            elif res.get("cached"):
                charge = 0
            else:
                charge = min(c, max(SOLVE_MIN_CHARGE, int(res.get("conflicts") or 0)))
            self.left -= charge
            res["charged"] = charge
            res["via"] = "solve"
            self.results.append(res)
            out[i] = res
        self.seconds += time.time() - t0
        keep = ("status", "label", "conflicts", "cached", "reason", "nvars", "free_groups", "fixed_pairs",
                "start_violations", "start_graph6", "best_violations", "best_graph6", "graph6", "error",
                "charged")
        return {"results": [{k: x[k] for k in keep if k in x} for x in out], "left": self.left}


def _run_generator(program_path: str, ctx: dict, service: Optional[SolveService] = None) -> dict:
    """Run generate(ctx) in gen_runner.py. Answer its solve requests (SOLVE_JSON lines) through
    `service`. Wall limit: 2 x CPU budget + 30 s, not counting time spent solving."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(ctx, f)
        path = f.name
    err = tempfile.TemporaryFile("w+")
    p = subprocess.Popen([sys.executable, RUNNER, program_path, path], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=err, text=True, cwd=HERE, bufsize=1)
    t0 = time.time()
    result = None
    try:
        while True:
            spent = service.seconds if service else 0.0
            left = t0 + ctx["budget"] * 2 + 30 + spent - time.time()
            if left <= 0:
                p.kill()
                return {"status": "error", "error": "generator wall timeout"}
            ready, _, _ = select.select([p.stdout], [], [], min(left, 5.0))
            if not ready:
                continue
            line = p.stdout.readline()
            if not line:
                break
            if line.startswith("SOLVE_JSON:") and service is not None:
                try:
                    reply = service.handle(json.loads(line[len("SOLVE_JSON:"):]))
                except (ValueError, TypeError, AttributeError) as e:
                    reply = {"results": [], "left": service.left, "error": f"bad request: {e}"}
                try:
                    p.stdin.write("REPLY_JSON:" + json.dumps(reply) + "\n")
                    p.stdin.flush()
                except BrokenPipeError:
                    pass
            elif line.startswith("RESULT_JSON:"):
                result = json.loads(line[len("RESULT_JSON:"):])
        p.wait(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
        os.unlink(path)
    if result is not None:
        return result
    err.seek(0)
    tail = err.read()[-1500:]
    return {"status": "error", "error": tail or f"exit code {p.returncode}, no result"}


def evaluate(program_path: str, results_dir: str):
    # "r,s" uses the known bound L from evaluate.SOTA_LOWER; "r,s,L" sets L explicitly (tests, calibration)
    cells = [tuple(int(x) for x in c.split(",")) for c in _env("RAMSEY_GEN_CELLS", "4,6").split(";") if c]
    offsets = [int(x) for x in _env("RAMSEY_GEN_RUNGS", "-2,-1,0").split(",")]
    use_seeds = _env("RAMSEY_GEN_USE_SEEDS", "0") == "1"
    conflicts = int(_env("RAMSEY_GEN_CONFLICTS", "500000"))
    max_specs = int(_env("RAMSEY_GEN_MAX_SPECS", "6"))
    gen_cpu = float(_env("RAMSEY_GEN_CPU", "60"))
    solve_pool = int(_env("RAMSEY_GEN_SOLVE_CONFLICTS", "3000000"))
    workers = int(_env("RAMSEY_EVAL_WORKERS", str(min(4, os.cpu_count() or 1))))
    certs_path = _env("RAMSEY_CERTS", os.path.join(HERE, "results", "certs.sqlite"))
    program_path = os.path.abspath(program_path)
    os.makedirs(results_dir, exist_ok=True)
    wit_dir = os.path.join(results_dir, "witnesses")
    if ramsey_kernel.load() is None:
        raise RuntimeError("compiled kernel unavailable")
    store = _store(certs_path)

    combined = 0.0
    errors: List[str] = []
    per: Dict[str, Any] = {}
    fb: List[str] = []
    hits = []
    # one worker pool per evaluation: workers keep their store cache across rungs
    pool_all = Pool(max(1, workers))
    for cell in cells:
        r, s = cell[0], cell[1]
        L = cell[2] if len(cell) > 2 else SOTA_LOWER[(r, s)]
        found: Dict[int, List[int]] = {}
        known = []
        if use_seeds and (r, s) in SEED_FILES and os.path.exists(os.path.join(SEED_DIR, SEED_FILES[(r, s)])):
            known = load_graphs(os.path.join(SEED_DIR, SEED_FILES[(r, s)]))
        for off in sorted(offsets):
            n = L + off
            seeds = [g for m, g in sorted(found.items(), reverse=True) if m < n]
            seeds += [g for g in known if len(g) < n]
            tried, near = _store_context(store, r, s, n)
            ctx = dict(r=r, s=s, n=n, seed=1000 * r + 10 * s + n, max_subproblems=max_specs,
                       conflicts=conflicts, budget=gen_cpu, seeds=[to_graph6(g) for g in seeds[:8]],
                       near_misses=near, tried=tried, solve_conflicts=solve_pool)
            tag = f"R({r},{s};{n})"
            with contextlib.nullcontext(pool_all) as pool:
                service = SolveService(pool, r, s, conflicts, solve_pool, certs_path, wit_dir)
                gen = _run_generator(program_path, ctx, service)
                if gen.get("status") != "ok":
                    errors.append(f"{tag}: generate() failed: {gen.get('error', '')[-800:]}")
                    per[tag] = {"error": gen.get("error", "")[-300:]}
                    fb.append(f"{tag}: generate() FAILED:\n{gen.get('error', '')[-600:]}")
                    continue
                specs = gen["specs"][:max_specs]
                dropped = len(gen["specs"]) - len(specs)
                jobs = [(sp, r, s, conflicts, certs_path, wit_dir) for sp in specs]
                returned = pool.map(_solve_job, jobs) if jobs else []
            results = service.results + returned
            wit = next((x for x in results if x.get("status") == "sat"), None)
            v_ref = min((v for _, v in near), default=None)
            partial, parts = rung_value(results, v_ref, max_specs)
            best_v = parts["v_own"]
            value = 1.0 if wit else partial
            w = RUNG_WEIGHTS.get(off, 1.0)
            combined += w * value
            if wit:
                from sat_search import from_graph6
                found[n] = from_graph6(wit["graph6"])
                if off >= 0:
                    hits.append({"r": r, "s": s, "n": n, "graph6": wit["graph6"], "label": wit["label"]})
            invalid = [x for x in results if x.get("status") in ("invalid", "error")]
            per[tag] = {"value": round(value, 4), "weight": w, "witness": bool(wit), "best_violations": best_v,
                        "reference_violations": v_ref, "near": parts["near"], "new_unsat": parts["new_unsat"],
                        "unsat": parts["unsat"],
                        "specs": len(specs), "invalid": len(invalid), "gen_cpu": gen.get("cpu"),
                        "statuses": [x.get("status") for x in returned],
                        "solve_specs": len(service.results), "solve_calls": int(service.calls),
                        "solve_conflicts": solve_pool - service.left,
                        "solve_statuses": dict(Counter(x.get("status") for x in service.results))}
            ref_txt = "none" if v_ref is None else str(v_ref)
            own_txt = "none" if best_v is None else str(best_v)
            lines = [f"{tag} [{'SOLVED' if wit else 'open'}] value {value:.3f} x weight {w:g}; "
                     f"{len(specs)} specs" + (f" ({dropped} over the limit ignored)" if dropped else "")
                     + (f"; generator log {gen.get('log')}" if gen.get("log") else "")]
            if not wit:
                lines.append(f"  near miss: best given in ctx.near_misses = {ref_txt}, best of your own = {own_txt}"
                             f" -> credit {parts['near']:.3f} (only a graph with fewer violations than the"
                             f" best given counts); newly proven empty specs: {parts['new_unsat']}"
                             f" -> credit {parts['unsat']:.3f}")
            if service.results:
                cr = service.results
                st_counts = Counter(x.get("status") + ("(cached)" if x.get("cached") else "") for x in cr)
                lines.append(f"  ctx.solve: {len(cr)} specs in {int(service.calls)} calls, "
                             f"{solve_pool - service.left} of {solve_pool} conflicts used; "
                             + ", ".join(f"{k} {v}" for k, v in sorted(st_counts.items())))
                notable = sorted(range(len(cr)), key=lambda i: (cr[i].get("status") != "sat",
                                 min(v for v in (cr[i].get("best_violations"), cr[i].get("start_violations"),
                                                 10 ** 9) if v is not None), i))[:SOLVE_FEEDBACK_LINES]
                lines.append(f"  ctx.solve results shown: {len(notable)} best (witnesses, then fewest violations)"
                             + (f", then returned specs" if returned else ""))
                show = [cr[i] for i in sorted(notable)] + returned
            else:
                show = returned
                if solve_pool:
                    lines.append("  ctx.solve: not used")
            for x in show:
                st = x.get("status")
                extra = (f" start_violations={x['start_violations']}" if x.get("start_violations") is not None
                         else "")
                extra += (f" best_violations={x['best_violations']}" if x.get("best_violations") is not None
                          else "")
                why = f" ({x['reason']})" if x.get("reason") else ""
                err = f" {x['error']}" if x.get("error") else ""
                lines.append(f"  - {'[solve] ' if x.get('via') else ''}{x.get('label', '?')}: {st}{why}{err}; groups={x.get('free_groups', x.get('nvars'))}"
                             f" fixed_pairs={x.get('fixed_pairs', '?')} conflicts={x.get('conflicts', 0)}{extra}"
                             + (" [cached]" if x.get("cached") else ""))
            fb.append("\n".join(lines))
    pool_all.close()
    pool_all.join()
    counts = store.count()
    fb.append(f"Certificate store: {counts.get('unsat', 0)} subproblems proven empty, "
              f"{counts.get('budget', 0)} undecided at budget, {counts.get('sat', 0)} with witnesses "
              "(re-proposing a decided spec, or a refinement of an empty family, is answered from the store).")
    correct = not errors
    if errors:
        combined = 0.0
    metrics = {
        "combined_score": round(combined, 6),
        "public": {"rungs_solved": sum(1 for v in per.values() if v.get("witness")),
                   "rungs": len(per), "frontier_hits": len(hits)},
        "private": {"per_rung": per, "program": program_path, "conflicts": conflicts, "max_specs": max_specs,
                    "use_seeds": use_seeds, "cells": [",".join(map(str, c)) for c in cells], "certs": certs_path},
        "text_feedback": "\n".join(fb),
    }
    if hits:
        with open(os.path.join(results_dir, "FRONTIER_HITS.json"), "w") as f:
            json.dump(hits, f, indent=1)
    return metrics, correct, ("; ".join(errors)[:2000] if errors else None)


def main(program_path: str, results_dir: str) -> None:
    print(f"Evaluating generator: {program_path}")
    try:
        metrics, correct, error = evaluate(program_path, results_dir)
    except Exception:  # harness bug: report as a failed evaluation
        import traceback
        metrics = {"combined_score": 0.0, "text_feedback": "evaluator error"}
        correct, error = False, "evaluator error: " + traceback.format_exc()[-1500:]
    _save(results_dir, metrics, correct, error)
    print(f"correct={correct} combined_score={metrics['combined_score']}")
    if error:
        print("error:", error[:500])
    print(metrics.get("text_feedback", ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Evaluate an evolved subproblem generator")
    ap.add_argument("--program_path", default="initial_generator.py")
    ap.add_argument("--results_dir", default="results/gen_smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

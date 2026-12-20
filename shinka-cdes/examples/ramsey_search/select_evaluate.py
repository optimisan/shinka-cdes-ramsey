"""
select_evaluate.py - evaluator for evolving the CLAUSE-SELECTION rule inside the SAT (CEGAR) loop.

Every round, the loop finds violated sets (triangles / independent 10-sets) in SAT's current graph
and turns each into a clause. The evolved function select(fresh, ctx) chooses WHICH of those clauses
to add. Any choice is sound (each clause is a real violation), so every UNSAT answer is a real proof;
the rule only changes how fast the solver gets there.

Benchmark: the narrowest still-UNDECIDED cycle types from cycle_sweep (R(3,10), n = 40), frozen in
results/select_benchmark.json on the first evaluation so every program sees the same instances.
Plus 2 WARM-UP instances: the slowest types cycle_sweep already proved empty, scored by speed so
every program gets a signal even when nothing new is decided.
Score = sum over warm-ups of (1 - time/budget) [0..2]  +  3 * (number of undecided types decided).
Every instance decided here is a NEW proof; it is appended to results/select_decided.csv.

    python select_evaluate.py --program_path initial_select.py
Env: RAMSEY_SEL_K (instances, default 4), RAMSEY_SEL_SECONDS (per instance, default 45),
     RAMSEY_SEL_TYPES ("8-8-8-8-8;4-4-...", overrides the benchmark), RAMSEY_EVAL_WORKERS (2).
"""
from __future__ import annotations

import argparse, csv, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BENCH = os.path.join(HERE, "results", "select_benchmark.json")
SWEEP = os.path.join(HERE, "results", "cycle_sweep_R3_10_n40.csv")
DECIDED = os.path.join(HERE, "results", "select_decided.csv")


def _env(k, d):
    return os.environ.get(k, d)


def benchmark(k: int) -> dict:
    """{"warmup": [types already proven empty, slowest first], "open": [undecided types]}"""
    if _env("RAMSEY_SEL_TYPES", ""):
        return {"warmup": [t for t in _env("RAMSEY_SEL_WARMUP", "").split(";") if t],
                "open": [t for t in _env("RAMSEY_SEL_TYPES", "").split(";") if t]}
    if os.path.exists(BENCH):
        return json.load(open(BENCH))
    if not os.path.exists(SWEEP):
        raise RuntimeError("run cycle_sweep.py --n 40 --pow2 first (it lists the undecided cycle types)")
    rows = list(csv.DictReader(open(SWEEP)))
    und = sorted((r for r in rows if r["status"] == "budget"), key=lambda r: int(r["orbits"]))
    done = sorted((r for r in rows if r["status"] == "unsat"), key=lambda r: -float(r["seconds"] or 0))
    b = {"warmup": [r["type"] for r in done[:2]], "open": [r["type"] for r in und[:k]]}
    os.makedirs(os.path.dirname(BENCH), exist_ok=True)
    json.dump(b, open(BENCH, "w"), indent=1)
    return b


def job(args):
    program_path, tkey, seconds = args
    import importlib.util
    from cycle_sweep import perm_of
    from pattern_evaluate import pair_orbits
    from subproblem import Subproblem, solve
    spec = importlib.util.spec_from_file_location("evolved_select", program_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    t = tuple(int(x) for x in tkey.split("-"))
    n = sum(t)
    sp = Subproblem(n, pair_orbits(n, [perm_of(t)]), label=f"cycles_{tkey}")

    def select(fresh, ctx):
        idx = mod.select(fresh, ctx)
        return [i for i in idx if isinstance(i, int) and 0 <= i < len(fresh)]

    t0 = time.time()
    try:
        res = solve(sp, 3, 10, conflicts=None, seconds=seconds, degree=True, select=select,
                    out_dir=os.path.join(HERE, "results", "cycle_witnesses"))
    except Exception as e:  # a crashing select() is the program's fault
        return dict(type=tkey, status="error", error=repr(e)[:300], seconds=round(time.time() - t0, 2))
    return dict(type=tkey, status=res["status"], seconds=round(time.time() - t0, 2),
                conflicts=res.get("conflicts"), iterations=res.get("iterations"),
                clauses=res.get("clauses"), witness=res.get("witness_file", ""))


def evaluate(program_path, results_dir):
    k = int(_env("RAMSEY_SEL_K", "4"))
    seconds = float(_env("RAMSEY_SEL_SECONDS", "45"))
    workers = int(_env("RAMSEY_EVAL_WORKERS", "2"))
    b = benchmark(k)
    warm, types = b["warmup"], b["open"]
    program_path = os.path.abspath(program_path)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(job, [(program_path, t, seconds) for t in warm + types]))
    for r, kind in zip(results, ["warm-up"] * len(warm) + ["OPEN"] * len(types)):
        r["kind"] = kind
    errors = [r for r in results if r["status"] == "error"]
    decided = [r for r in results if r["kind"] == "OPEN" and r["status"] in ("sat", "unsat")]
    warm_val = sum(max(0.0, 1 - r["seconds"] / seconds) for r in results
                   if r["kind"] == "warm-up" and r["status"] in ("sat", "unsat"))
    score = 0.0 if errors else warm_val + 3.0 * len(decided)
    fb = [f"Warm-up speed {warm_val:.3f} (max {len(warm)}); decided {len(decided)}/{len(types)} UNDECIDED "
          f"R(3,10) n=40 cycle types ({seconds:.0f} s each). Score {score:.3f}."]
    for r in results:
        if r["status"] == "error":
            fb.append(f"  ({r['type']}): select() CRASHED: {r['error']}")
        else:
            fb.append(f"  [{r['kind']}] ({r['type']}): {r['status'].upper()} in {r['seconds']} s, {r.get('conflicts')} conflicts, "
                      f"{r.get('iterations')} rounds, {r.get('clauses')} clauses added")
    if decided:
        new = not os.path.exists(DECIDED)
        with open(DECIDED, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["type", "status", "seconds", "conflicts", "program", "witness"])
            for r in decided:
                w.writerow([r["type"], r["status"], r["seconds"], r.get("conflicts"), program_path, r.get("witness", "")])
    metrics = {"combined_score": round(score, 6),
               "public": {"decided": len(decided), "instances": len(types)},
               "private": {"results": results, "benchmark": types},
               "text_feedback": "\n".join(fb)}
    return metrics, not errors, ("select() crashed" if errors else None)


def main(program_path, results_dir):
    os.makedirs(results_dir, exist_ok=True)
    try:
        metrics, correct, error = evaluate(program_path, results_dir)
    except Exception:
        import traceback
        metrics, correct, error = {"combined_score": 0.0, "text_feedback": "evaluator error"}, False, traceback.format_exc()[-1500:]
    json.dump(metrics, open(os.path.join(results_dir, "metrics.json"), "w"), indent=2)
    json.dump({"correct": correct, "error": error}, open(os.path.join(results_dir, "correct.json"), "w"), indent=2)
    print(f"correct={correct} combined_score={metrics['combined_score']}")
    if error:
        print("error:", error[:800])
    print(metrics.get("text_feedback", ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--program_path", default="initial_select.py")
    ap.add_argument("--results_dir", default="results/select_smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

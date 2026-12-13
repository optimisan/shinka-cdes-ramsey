#!/usr/bin/env python3
"""
Level 1 evaluator: score an evolved choose_connection_set(ctx) on circulant instances.

Each instance is a cell (r, s) and a prime p. The program runs once per instance in a
CPU-limited process (l1_runner.py) and returns a connection set S. The fixed base solver then
checks C_p(S) exactly (checker.check_circulant): no K_r through vertex 0, and no independent
(s-1)-set in the residual of vertex 0 (BBMC). Score per instance (checker.level1_value):
    1.0  valid (proves R(r, s) > p)
    0.5 * 0.5^(alpha - s) * f   K_r-free but alpha >= s; f in [0.5, 1] falls with the number of
                                independent alpha-sets through vertex 0
    0.1 / (1 + log2(1 + #K_r))  has K_r
    0    unknown (verification hit its node limit) or program error
combined_score = sum of weight * value. Valid sets are saved to witnesses/.

Environment:
  L1_SUITE        "calibration" (default) | "r420" | "r419" | "frontier" | "all"   (see SUITES)
  L1_INSTANCES    explicit "r,s,p,weight;..." (overrides L1_SUITE)
  L1_CPU          CPU seconds per instance for the program (default 120)
  L1_WORKERS      instances run in parallel (default: min(#instances, 4))
  L1_VERIFY_LIMIT node limit of each search that decides validity (default 2e10, ~1 h)
  L1_CREDIT_LIMIT node limit of each search done only for partial credit (default 1e8, ~20 s)
  L1_SEED_EPOCH   shifts every instance seed (default 0)
  L1_SCORING      "v1" (default; halving per unit of alpha above s) | "v2" (gentler: see
                  checker.level1_value). l1.yaml sets v2. Never change it inside a live run.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from multiprocessing import Pool
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import checker  # noqa: E402
import cyclotomy  # noqa: E402

RUNNER = os.path.join(HERE, "l1_runner.py")
WITNESS_DIR = os.path.join(HERE, "witnesses")

# (r, s, p, weight). Calibration: Yu's two circulants (R(4,20) >= 252 on 251 vertices, and
# R(4,21) >= 242 on 241 vertices). Frontier: a valid graph would be a NEW lower bound, assuming
# R(4,20) >= 252 (Yu) and R(4,19) >= 219 are still the records: check before announcing one.
# Primes are chosen for rich p - 1 (many class choices): 257 = 2^8 + 1, 271 (270 = 2*27*5),
# 281 (280 = 8*5*7), 229 (228 = 4*3*19), 233 (232 = 8*29).
SUITES = {
    "calibration": [(4, 20, 251, 1.0), (4, 21, 241, 2.0)],
    "r420": [(4, 20, 257, 4.0), (4, 20, 271, 4.0), (4, 20, 281, 4.0)],
    "r419": [(4, 19, 229, 3.0), (4, 19, 233, 3.0)],
}
SUITES["frontier"] = SUITES["r420"] + SUITES["r419"]
SUITES["all"] = SUITES["calibration"] + SUITES["frontier"]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def instances() -> List[Tuple[int, int, int, float]]:
    raw = _env("L1_INSTANCES", "")
    if raw:
        out = []
        for part in raw.split(";"):
            if part.strip():
                x = part.split(",")
                out.append((int(x[0]), int(x[1]), int(x[2]), float(x[3]) if len(x) > 3 else 1.0))
        return out
    return SUITES[_env("L1_SUITE", "calibration")]


def _save(results_dir: str, metrics: Dict[str, Any], correct: bool, error: Optional[str]) -> None:
    """Same files/format as shinka.core.wrap_eval.save_json_results."""
    try:
        from shinka.core.wrap_eval import save_json_results  # type: ignore
        save_json_results(results_dir, metrics, correct, error)
        return
    except Exception:  # noqa: BLE001  (shinka not importable: write the files directly)
        pass
    os.makedirs(results_dir, exist_ok=True)
    with open(os.path.join(results_dir, "correct.json"), "w") as f:
        json.dump({"correct": correct, "error": error}, f, indent=4)
    with open(os.path.join(results_dir, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=4)


def run_program(program_path: str, ctx: dict) -> dict:
    """Run choose_connection_set in l1_runner.py. Wall limit: 2 x CPU budget + 60 s."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(ctx, f)
        path = f.name
    try:
        p = subprocess.run([sys.executable, RUNNER, program_path, path], capture_output=True, text=True,
                           cwd=HERE, timeout=ctx["budget"] * 2 + 60)
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "program wall timeout (a kernel call without a node limit?)"}
    finally:
        os.unlink(path)
    for line in p.stdout.splitlines():
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:"):])
    return {"status": "error", "error": (p.stderr[-1500:] or f"exit code {p.returncode}, no result")}


def composition(p: int, S: List[int]) -> str:
    """How S sits in the cyclotomic classes: the k (<= 10 classes) where S is most concentrated."""
    if not S:
        return "empty"
    best = None
    for k in cyclotomy.useful_k(p):
        b = cyclotomy.CyclotomicBase(p, k)
        if len(b.classes) > 10 or len(b.classes) < 2:
            continue
        cnt = Counter(b.class_of(d) for d in S)
        ent = -sum(c / len(S) * math.log(c / len(S)) for c in cnt.values())
        if best is None or ent < best[0] - 1e-9:
            hist = ", ".join(f"D{i}:{cnt.get(i, 0)}/{len(b.classes[i])}" for i in range(len(b.classes)))
            best = (ent, f"k={k} [{hist}]")
    return best[1] if best else "no small k"


def _instance_job(args) -> dict:
    program_path, (r, s, p, w), budget, seed, limit, extra, results_dir, scoring = args
    t0 = time.time()
    ctx = dict(r=r, s=s, p=p, seed=seed, budget=budget)
    res = run_program(program_path, ctx)
    out = dict(r=r, s=s, p=p, weight=w, run=res, wall_program=round(time.time() - t0, 1))
    if res.get("status") != "ok":
        return out
    # keep the candidate before the (possibly long) exact check, in case the evaluation is killed
    cdir = os.path.join(results_dir, "candidates")
    os.makedirs(cdir, exist_ok=True)
    with open(os.path.join(cdir, f"r{r}_s{s}_p{p}.json"), "w") as f:
        json.dump({"r": r, "s": s, "p": p, "S": res["S"], "log": res.get("log")}, f)
    t1 = time.time()
    chk = checker.check_circulant(p, res["S"], r, s, limit=limit, extra_limit=extra)
    if chk.get("valid") is None:   # undecided within the node limit: keep it for an offline check
        os.makedirs(WITNESS_DIR, exist_ok=True)
        with open(os.path.join(WITNESS_DIR, "l1_unverified.jsonl"), "a") as f:
            f.write(json.dumps({"r": r, "s": s, "p": p, "S": res["S"], "reason": chk.get("reason"),
                                "program": program_path, "time": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n")
    out["check"] = {k: v for k, v in chk.items() if k != "S"}
    out["value"] = checker.level1_value(chk, scoring=scoring)
    out["wall_check"] = round(time.time() - t1, 1)
    return out


def _save_witness(r: int, s: int, p: int, S: List[int], chk: dict) -> str:
    os.makedirs(WITNESS_DIR, exist_ok=True)
    path = os.path.join(WITNESS_DIR, f"l1_r{r}_s{s}_p{p}.json")
    data = {"r": r, "s": s, "p": p, "sets": []}
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
    if S not in [x["S"] for x in data["sets"]]:
        data["sets"].append({"S": S, "degree": chk.get("degree"), "alpha": chk.get("alpha"),
                             "found": time.strftime("%Y-%m-%d %H:%M:%S")})
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    return path


def evaluate(program_path: str, results_dir: str):
    insts = instances()
    budget = float(_env("L1_CPU", "120"))
    workers = int(_env("L1_WORKERS", str(min(len(insts), 4))))
    limit = int(float(_env("L1_VERIFY_LIMIT", "2e10")))
    extra = int(float(_env("L1_CREDIT_LIMIT", "1e8")))
    epoch = int(_env("L1_SEED_EPOCH", "0"))
    scoring = _env("L1_SCORING", "v1")
    program_path = os.path.abspath(program_path)
    os.makedirs(results_dir, exist_ok=True)
    jobs = [(program_path, inst, budget, 1000 * inst[1] + inst[2] + 7919 * epoch, limit, extra,
             os.path.abspath(results_dir), scoring) for inst in insts]
    with Pool(max(1, workers)) as pool:
        results = pool.map(_instance_job, jobs, chunksize=1)

    combined, errors, fb, per, found = 0.0, [], [], {}, []
    for x in results:
        r, s, p, w = x["r"], x["s"], x["p"], x["weight"]
        tag = f"R({r},{s}) p={p}"
        run = x["run"]
        if run.get("status") != "ok":
            errors.append(f"{tag}: {run.get('error', '')[-600:]}")
            fb.append(f"{tag}: PROGRAM FAILED:\n{run.get('error', '')[-800:]}")
            per[tag] = {"error": run.get("error", "")[-300:]}
            continue
        chk, v = x["check"], x["value"]
        combined += w * v
        S = run["S"]
        if chk.get("valid") is True:
            path = _save_witness(r, s, p, S, chk)
            found.append({"r": r, "s": s, "p": p, "S": S, "file": os.path.relpath(path, HERE)})
        per[tag] = {"value": round(v, 4), "weight": w, "valid": chk.get("valid"), "size": len(S),
                    "degree": chk.get("degree"), "k_r": chk.get("k_r"), "alpha": chk.get("alpha"),
                    "alpha_exact": chk.get("alpha_exact"), "alpha_sets": chk.get("alpha_sets"),
                    "cpu": run.get("cpu"), "check_s": x.get("wall_check"), "log": run.get("log")}
        state = {True: "VALID", False: "invalid", None: "UNKNOWN (verification node limit)"}[chk.get("valid")]
        lines = [f"{tag} [{state}] value {v:.3f} x weight {w:g}: |S|={len(S)} (degree {chk.get('degree')}), "
                 f"CPU {run.get('cpu')} of {budget:g} s" + (f"; {run['note']}" if run.get("note") else "")]
        if chk.get("k_r"):
            lines.append(f"  has K_{r}: {chk['k_r']} through vertex 0 (N(0) contains K_{r - 1})")
        elif chk.get("valid") is False:
            lines.append(f"  K_{r}-free, but alpha {'=' if chk.get('alpha_exact') else '>='} {chk.get('alpha')} "
                         f"(need <= {s - 1}); independent {chk.get('alpha')}-sets through vertex 0: "
                         f"{chk.get('alpha_sets', '?')}"
                         + ("" if chk.get("alpha_sets_exact", True) else " (capped)"))
            if (chk.get("alpha") or 0) >= 2 * s:
                lines.append(f"  NEAR-BIPARTITE TRAP: alpha {chk.get('alpha')} is far above s = {s} at degree "
                             f"{chk.get('degree')}. A large S with a triangle-free N(0) is forced towards a "
                             f"bipartite-like graph whose independent sets are huge. Maximising |S| alone leads "
                             f"here: optimise the number of independent (s-1)-sets in the residual instead, and "
                             f"keep |S| near the size where that count is smallest (about a quarter of the "
                             f"(p-1)/2 distances at p ~ 250, not half or more).")
        elif chk.get("valid") is True:
            lines.append(f"  proves R({r},{s}) > {p}: no K_{r}, alpha = {chk.get('alpha', '<= ' + str(s - 1))}")
        lines.append(f"  classes: {composition(p, S)}")
        if run.get("log"):
            lines.append(f"  program log: {run['log']}")
        lines.append(f"  S = {S}")
        fb.append("\n".join(lines))
    correct = not errors
    metrics = {
        "combined_score": round(combined if correct else 0.0, 6),
        "public": {"valid": len(found), "instances": len(results)},
        "private": {"per_instance": per, "program": program_path, "budget": budget, "found": found,
                    "scoring": scoring},
        "text_feedback": "\n".join(fb),
    }
    if found:
        with open(os.path.join(results_dir, "FOUND.json"), "w") as f:
            json.dump(found, f, indent=1)
    return metrics, correct, ("; ".join(errors)[:2000] if errors else None)


def main(program_path: str, results_dir: str) -> None:
    print(f"Evaluating Level 1 program: {program_path}")
    try:
        metrics, correct, error = evaluate(program_path, results_dir)
    except Exception:  # noqa: BLE001  (harness bug: report as a failed evaluation)
        import traceback
        metrics = {"combined_score": 0.0, "text_feedback": "evaluator error"}
        correct, error = False, "evaluator error: " + traceback.format_exc()[-1500:]
    _save(results_dir, metrics, correct, error)
    print(f"correct={correct} combined_score={metrics['combined_score']}")
    if error:
        print("error:", error[:500])
    print(metrics.get("text_feedback", ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Evaluate a Level 1 connection-set program")
    ap.add_argument("--program_path", default="initial_l1.py")
    ap.add_argument("--results_dir", default="results/l1_smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

"""
Evaluator for EVOLVED RAMSEY SEARCH ALGORITHMS (shinka-evolve / shinka-cdes compatible).

The candidate program defines solve(task, ctx). It is run, one process per task, on a
fixed suite of Ramsey instances under a CPU budget, and scored like a SAT-competition
entry: how many instances it solves and how fast, with partial credit for low-violation
near misses. A held-out set is evaluated and REPORTED (metrics["private"]) but does NOT
enter combined_score: evolution selects on combined_score, so anything that fed it would no
longer be held out. Use it, and fresh RAMSEY_SEED_EPOCH values, to audit the finished run.

Usage (what the shinka runner calls):
    python evaluate.py --program_path initial.py --results_dir results/smoke

Writes results_dir/metrics.json, results_dir/correct.json, results_dir/extra.json.
metrics["text_feedback"] carries per-instance diagnostics (conflict signals) that
shinka passes to the next mutation when use_text_feedback is true.

Environment knobs:
    RAMSEY_EVAL_WORKERS   parallel task processes (default: min(4, cpu_count))
    RAMSEY_SEED_EPOCH     integer; shifts every seed and extension relabelling. Bump it
                          between runs (or mid-run) to re-randomise the suite.
    RAMSEY_BUDGET_SCALE   multiply every CPU budget (default 1.0)
    RAMSEY_REPLICAS       run every instance with this many distinct seeds (default 1); use >1
                          for low-noise comparisons of finished solvers, not during evolution
    RAMSEY_NO_KERNEL      "1" disables the compiled kernel (ctx.kernel is None)
    RAMSEY_SUITE          "default" | "quick" | "calibration" | "stepping" | "milestone" | "open"
                          (stepping = frontier TRAINING suite: a two-rung ladder per open cell)
                          (calibration = long-budget KNOWN cells, no bonus;
                           milestone = known record cells one size below the open frontier, from
                           scratch, no bonus: the stepping stone to "open";
                           open = genuinely open cells, FRONTIER_BONUS per verified hit.
                           Use "default" for evolution.)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ramsey_core as core  # noqa: E402
import ramsey_kernel  # noqa: E402

RUNNER = os.path.join(HERE, "task_runner.py")
POOL_PATH = os.path.join(HERE, "instance_pool.json")

TRAIN_WEIGHT = 10.0      # combined_score = TRAIN_WEIGHT * train_mean
FRONTIER_BONUS = 100.0   #                 + FRONTIER_BONUS per verified hit on an OPEN cell (suite "open")
PARTIAL_CREDIT = 0.4     # max credit for an unsolved instance (solved >= 1.0)
SPEED_BONUS = 0.5        # solved: 1 + SPEED_BONUS * (1 - cpu/budget)

# (tier weight, CPU budget seconds)
TIERS = {"A": (1.0, 3.0), "B": (2.0, 8.0), "C": (4.0, 20.0), "D": (6.0, 30.0), "H": (1.0, 12.0),
         "F": (1.0, 60.0), "M": (1.0, 120.0), "O": (1.0, 600.0),
         "S": (1.0, 60.0), "T": (2.0, 90.0)}   # S/T = stepping-stone rungs, see build_suite("stepping")

# Tiers scored with the fine-grained near-miss credit instead of the coarse one (see _task_score).
FRONTIER_TIERS = {"S", "T", "M", "O"}
FRONTIER_PARTIAL = 0.9    # max credit for an unsolved instance in a frontier tier (solved >= 1.0)
FRONTIER_DECAY = 3.0      # credit = 0.9 * exp(-log1p(violations) / 3): v=1 .71, 10 .40, 50 .25, 150 .17

# State-of-the-art two-colour lower bounds L: R(r, s) >= L, i.e. an (r, s)-good graph on L-1
# vertices is known. A witness on n = L vertices would be a NEW record. Values are those of the
# AlphaEvolve table (ramsey-sota-numbers.png), except R(4,20) >= 252, which supersedes the
# table's 237 (arXiv 2608.18169). Verify against Radziszowski's survey before claiming anything.
SOTA_LOWER = {(3, 10): 40, (3, 11): 47, (3, 13): 61, (4, 6): 36, (4, 20): 252}

# Cells searched by the "open" suite (those the kernel can handle, n <= 64).
OPEN_CELLS = [(3, 10), (4, 6), (3, 11), (3, 13)]


# ---------------------------------------------------------------------------- suite

def _load_pool() -> Dict[str, List[List[int]]]:
    if not os.path.exists(POOL_PATH):
        return {}
    with open(POOL_PATH) as f:
        return json.load(f).get("witnesses", {})


def _extension(pool, r, s, n, m, seed) -> Optional[List[int]]:
    """Random induced prefix on m vertices of a known (r,s;n) witness, relabelled by seed.
    Guaranteed extendable (the witness itself is an extension)."""
    ws = pool.get(f"{r},{s},{n}")
    if not ws:
        return None
    rng = random.Random(seed * 7919 + n)
    w = ws[rng.randrange(len(ws))]
    perm = list(range(n))
    rng.shuffle(perm)
    g = core.permute(w, perm)
    return core.induced(g, list(range(m)))


def build_suite(name: str, epoch: int, scale: float, replicas: int = 1) -> List[Dict[str, Any]]:
    pool = _load_pool()
    E = 1000 * epoch
    spec: List[Tuple[str, str, int, int, int, int, int]] = []
    #            (split, tier, r, s, n, m, seed)   m = 0 -> free instance
    if name in ("default", "quick"):
        spec += [
            # tier A: sanity (should stay solved)
            ("train", "A", 3, 5, 13, 0, 1), ("train", "A", 4, 4, 17, 0, 1), ("train", "A", 3, 6, 17, 0, 1),
            # tier B: extremal R(3,7), near-extremal R(3,8), extension with many free vertices
            ("train", "B", 3, 7, 22, 0, 1), ("train", "B", 3, 7, 22, 0, 2), ("train", "B", 3, 8, 25, 0, 1),
            ("train", "B", 3, 6, 17, 6, 1), ("train", "B", 3, 7, 22, 11, 1), ("train", "B", 4, 4, 17, 8, 1),
            # tier C: extremal R(3,8) free/extension, plus R(3,9) and R(4,5) as EXTENSIONS. The free
            # R(3,9;35) and R(4,5;24) cells are circulant: the seed solves them in <0.1 s, so they
            # measure nothing and were removed from training (the random prefix breaks the shortcut).
            ("train", "C", 3, 8, 27, 0, 1), ("train", "C", 3, 8, 27, 0, 2),
            ("train", "C", 3, 8, 27, 14, 1), ("train", "C", 3, 8, 27, 14, 2), ("train", "C", 3, 8, 26, 12, 1),
            ("train", "C", 3, 9, 35, 24, 3), ("train", "C", 4, 5, 24, 12, 3),
            # tier D: hard but known-feasible (few fixed vertices, no circulant shortcut)
            ("train", "D", 3, 8, 27, 8, 3), ("train", "D", 4, 5, 23, 0, 2),
            ("train", "D", 3, 9, 35, 12, 2), ("train", "D", 4, 5, 24, 6, 2),
            # held-out: monitored in metrics["private"] only, NEVER part of combined_score
            ("holdout", "H", 4, 5, 23, 0, 1), ("holdout", "H", 4, 5, 24, 12, 1),
            ("holdout", "H", 3, 9, 33, 0, 1), ("holdout", "H", 3, 9, 35, 20, 1),
        ]
        if name == "quick":
            spec = [x for x in spec if x[1] in ("A", "B")][:8]
    elif name in ("calibration", "frontier"):
        # Long-budget runs on hard KNOWN cells: a sanity check before spending compute on open ones.
        # No bonus: these sizes are known to be solvable.
        spec += [("train", "F", 3, 8, 27, 0, 1), ("train", "F", 3, 9, 35, 0, 1),
                 ("train", "F", 4, 5, 24, 0, 1), ("train", "F", 3, 8, 27, 18, 2)]
    elif name == "stepping":
        # Training suite for the frontier: for every open cell, two rungs of a ladder that ends at
        # the record. Rung S is n = L-2, rung T is n = L-1, the known record size (a subgraph of a
        # record graph is good, so both are feasible). Measured with initial_symmetric.py: circulants
        # alone solve R(3,10;38) and R(3,11;45) at once (sanity rungs), while R(4,6;34) and
        # R(3,13;58) are already out of reach in 60 s (real gradient). L-4 was tried and is trivial.
        # Credit for near misses is fine-grained (FRONTIER_TIERS), so 50 vs 150 violations shows.
        for r, s in OPEN_CELLS:
            L = SOTA_LOWER[(r, s)]
            spec += [("train", "S", r, s, L - 2, 0, 1), ("train", "T", r, s, L - 1, 0, 1)]
    elif name == "milestone":
        # Known record cells ONE SIZE BELOW the frontier (n = SOTA lower bound - 1), from scratch.
        # A solver that cannot do these will not do the open cells. No bonus.
        spec += [("train", "M", r, s, SOTA_LOWER[(r, s)] - 1, 0, 1) for r, s in OPEN_CELLS]
    elif name == "open":
        # Genuinely OPEN cells: n = current best lower bound, so a witness improves it.
        spec += [("train", "O", r, s, SOTA_LOWER[(r, s)], 0, 1) for r, s in OPEN_CELLS]
    # replicas: extra seeds for every instance; each instance's weight is split across them
    spec = [(sp, t, r, s, n, m, seed + 100 * k) for (sp, t, r, s, n, m, seed) in spec for k in range(replicas)]
    tasks = []
    for split, tier, r, s, n, m, seed in spec:
        weight, budget = TIERS[tier]
        weight = weight / replicas
        base: List[int] = []
        kind = "free"
        if m:
            base = _extension(pool, r, s, n, m, seed + E)
            if base is None:
                continue  # no witness in the pool for this cell; skip the extension task
            kind = "extend"
        tid = f"{split[0]}{tier}-R{r}{s}-n{n}" + (f"-m{m}" if m else "") + f"-s{seed}"
        tasks.append(dict(id=tid, split=split, tier=tier, weight=weight, r=r, s=s, n=n,
                          base=base, seed=seed + E, budget=round(budget * scale, 3), kind=kind))
    return tasks


# ---------------------------------------------------------------------------- running

def _run_one(program_path: str, task: Dict[str, Any]) -> Dict[str, Any]:
    spec = {k: task[k] for k in ("id", "r", "s", "n", "base", "seed", "budget", "kind")}
    timeout = task["budget"] * 1.5 + 20
    try:
        p = subprocess.run([sys.executable, RUNNER, program_path, json.dumps(spec)],
                           capture_output=True, text=True, timeout=timeout, cwd=HERE)
    except subprocess.TimeoutExpired:
        return {"id": task["id"], "status": "killed", "error": f"wall timeout {timeout:.0f}s"}
    for line in reversed(p.stdout.splitlines()):
        if line.startswith("RESULT_JSON:"):
            try:
                return json.loads(line[len("RESULT_JSON:"):])
            except json.JSONDecodeError:
                break
    err = (p.stderr or "")[-1500:] or f"runner exited with code {p.returncode} and no result"
    return {"id": task["id"], "status": "error", "error": err}


def _task_score(task: Dict[str, Any], res: Dict[str, Any]) -> float:
    st = res.get("status")
    if st == "solved":
        frac = min(1.0, max(0.0, res.get("cpu", task["budget"]) / task["budget"]))
        return 1.0 + SPEED_BONUS * (1.0 - frac)
    if st == "unsolved" and "viol_kr" in res and task["tier"] in FRONTIER_TIERS:
        v = res["viol_kr"] + res["viol_is"]
        return FRONTIER_PARTIAL * math.exp(-math.log1p(v) / FRONTIER_DECAY)
    if st == "unsolved" and "viol_kr" in res:
        v = res["viol_kr"] + res["viol_is"]
        ev = core.expected_violations(task["n"], task["r"], task["s"])
        prox = max(0.0, 1.0 - math.log1p(v) / math.log1p(max(ev, 1.0)))
        return PARTIAL_CREDIT * prox
    return 0.0


def _verify_solution(task: Dict[str, Any], res: Dict[str, Any]) -> bool:
    """Re-verify a claimed solution in the evaluator process (defence in depth)."""
    adj = res.get("adj")
    if adj is None or core.check_shape(adj, task["n"]):
        return False
    if task["base"] and core.check_prefix(adj, task["base"]):
        return False
    return sum(core.violations(adj, task["n"], task["r"], task["s"], cap=1)) == 0


# ---------------------------------------------------------------------------- feedback

def _diagnose(task: Dict[str, Any], res: Dict[str, Any]) -> str:
    st = res.get("status")
    if st in ("error", "invalid_output"):
        return "CRASH: " + res.get("error", "").strip().splitlines()[-1][:300] if res.get("error") else "CRASH"
    if st == "killed":
        return "KILLED: ignored the CPU budget badly (wall timeout)"
    if st == "no_candidate":
        return "returned None and never called ctx.report -> no credit"
    if st == "solved":
        return ""
    kr, is_ = res.get("viol_kr", 0), res.get("viol_is", 0)
    hints = []
    if res.get("n_reports", 0) == 0:
        hints.append("never called ctx.report (progress lost on interrupt)")
    if is_ > 3 * max(kr, 1):
        hints.append(f"independent {task['s']}-sets dominate ({is_} vs {kr} K{task['r']}): too sparse / poorly spread")
    elif kr > 3 * max(is_, 1):
        hints.append(f"K{task['r']} dominate ({kr} vs {is_} I{task['s']}): too dense")
    tr = res.get("trace") or []
    if len(tr) >= 2 and tr[-1][0] < 0.5 * task["budget"]:
        hints.append(f"no improvement after {tr[-1][0]:.1f}s of {task['budget']:.0f}s (stagnation)")
    return "; ".join(hints)


def _feedback(tasks, results, scores, summary) -> str:
    lines = [
        f"Solved {summary['train_solved']}/{summary['train_total']} training instances "
        "(" + ", ".join(f"tier {k} {v}" for k, v in summary["by_tier"].items()) + ").",
        "Per training instance: id | status | cpu/budget | violations K_r/I_s | solver stats | diagnosis",
    ]
    for t, r, sc in zip(tasks, results, scores):
        if t["split"] != "train":
            continue
        viol = f"{r.get('viol_kr', '-')}/{r.get('viol_is', '-')}"
        stats = json.dumps(r.get("stats", {}))[:160]
        lines.append(f"{t['id']} | {r.get('status')} | {r.get('cpu', '-')}/{t['budget']} | {viol} | "
                     f"{stats} | {_diagnose(t, r)}")
    errs = [(t, r) for t, r in zip(tasks, results) if r.get("status") in ("error", "invalid_output")]
    if errs:
        t, r = errs[0]
        lines.append(f"First crash ({t['id']}):\n{r.get('error', '')[-900:]}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- main

def evaluate(program_path: str, results_dir: str) -> Tuple[Dict[str, Any], bool, Optional[str]]:
    epoch = int(os.environ.get("RAMSEY_SEED_EPOCH", "0"))
    scale = float(os.environ.get("RAMSEY_BUDGET_SCALE", "1.0"))
    suite = os.environ.get("RAMSEY_SUITE", "default")
    workers = int(os.environ.get("RAMSEY_EVAL_WORKERS", str(min(4, os.cpu_count() or 1))))
    replicas = max(1, int(os.environ.get("RAMSEY_REPLICAS", "1")))
    tasks = build_suite(suite, epoch, scale, replicas)
    program_path = os.path.abspath(program_path)
    kernel_ok = ramsey_kernel.load() is not None  # build once here so task processes only dlopen

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        results = list(ex.map(lambda t: _run_one(program_path, t), tasks))

    for t, r in zip(tasks, results):
        if r.get("status") == "solved" and not _verify_solution(t, r):
            r["status"], r["error"] = "invalid_output", "harness re-verification failed"
    scores = [_task_score(t, r) for t, r in zip(tasks, results)]

    def wmean(split):
        ws = [(t["weight"], sc) for t, sc in zip(tasks, scores) if t["split"] == split]
        tot = sum(w for w, _ in ws)
        return sum(w * sc for w, sc in ws) / tot if tot else 0.0

    def solved(pred):
        return sum(1 for t, r in zip(tasks, results) if pred(t) and r.get("status") == "solved")

    frontier_hits = solved(lambda t: t["tier"] == "O")
    train_mean, holdout_mean = wmean("train"), wmean("holdout")
    combined = TRAIN_WEIGHT * train_mean  # held-out deliberately excluded (see module docstring)
    if suite == "open":
        combined += FRONTIER_BONUS * frontier_hits

    summary = {
        "train_solved": solved(lambda t: t["split"] == "train"),
        "train_total": sum(1 for t in tasks if t["split"] == "train"),
        "by_tier": {tr: f"{solved(lambda t, tr=tr: t['tier'] == tr)}/{sum(1 for t in tasks if t['tier'] == tr)}"
                    for tr in sorted({t["tier"] for t in tasks if t["split"] == "train"})},
    }
    holdout = {
        "holdout_solved": solved(lambda t: t["split"] == "holdout"),
        "holdout_total": sum(1 for t in tasks if t["split"] == "holdout"),
        "holdout_mean": round(holdout_mean, 4),
    }
    bad = [(t, r) for t, r in zip(tasks, results) if r.get("status") in ("error", "invalid_output")]
    correct = not bad
    error = None
    if bad:
        t, r = bad[0]
        error = f"{t['id']} ({r.get('status')}): {r.get('error', '')[-1200:]}"
        combined = 0.0  # a solver that crashes or breaks the contract is not a valid solver

    metrics: Dict[str, Any] = {
        "combined_score": round(combined, 6),
        "public": {
            **summary,
            "train_mean": round(train_mean, 4),
            "mean_cpu_solved": round(sum(r.get("cpu", 0) for r in results if r.get("status") == "solved")
                                     / max(1, sum(1 for r in results if r.get("status") == "solved")), 3),
        },
        "private": {
            "per_task": {t["id"]: {"status": r.get("status"), "score": round(sc, 4),
                                   "cpu": r.get("cpu"), "viol": [r.get("viol_kr"), r.get("viol_is")]}
                         for t, r, sc in zip(tasks, results, scores)},
            **holdout,   # audit only: never shown to the model, never part of combined_score
            "program": program_path, "kernel": kernel_ok, "replicas": replicas,
            "suite": suite, "epoch": epoch, "budget_scale": scale,
            "frontier_hits": frontier_hits,
        },
        "text_feedback": _feedback(tasks, results, scores, summary),
    }

    os.makedirs(results_dir, exist_ok=True)
    extra = {"solutions": {t["id"]: {"r": t["r"], "s": t["s"], "n": t["n"], "adj": r["adj"]}
                           for t, r in zip(tasks, results) if r.get("status") == "solved"}}
    with open(os.path.join(results_dir, "extra.json"), "w") as f:
        json.dump(extra, f)
    if frontier_hits:
        with open(os.path.join(results_dir, "FRONTIER_HITS.json"), "w") as f:
            json.dump({k: v for k, v in extra["solutions"].items() if "O-" in k}, f)
    return metrics, correct, error


def _save(results_dir: str, metrics: Dict[str, Any], correct: bool, error: Optional[str]) -> None:
    """Same files/format as shinka.core.wrap_eval.save_json_results."""
    try:
        from shinka.core.wrap_eval import save_json_results  # type: ignore
        save_json_results(results_dir, metrics, correct, error)
        return
    except Exception:  # shinka not importable here, or an older API: write the files directly
        pass
    os.makedirs(results_dir, exist_ok=True)
    with open(os.path.join(results_dir, "correct.json"), "w") as f:
        json.dump({"correct": correct, "error": error}, f, indent=4)
    with open(os.path.join(results_dir, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=4)


def main(program_path: str, results_dir: str) -> None:
    print(f"Evaluating solver: {program_path}")
    try:
        metrics, correct, error = evaluate(program_path, results_dir)
    except Exception as e:  # harness bug: report as a failed evaluation, never crash silently
        import traceback
        metrics = {"combined_score": 0.0, "text_feedback": "evaluator error"}
        correct, error = False, "evaluator error: " + traceback.format_exc()[-1500:]
    _save(results_dir, metrics, correct, error)
    print(f"correct={correct} combined_score={metrics['combined_score']}")
    if error:
        print("error:", error[:500])
    print(metrics.get("text_feedback", ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Evaluate an evolved Ramsey search algorithm")
    ap.add_argument("--program_path", default="initial.py")
    ap.add_argument("--results_dir", default="results/smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

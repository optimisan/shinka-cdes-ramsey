#!/usr/bin/env python3
"""
Level 2 evaluator: score an evolved improve(ctx) that thins and extends a certified base graph.

Bases come from Level 1 witnesses (witnesses/l1_r*_s*_p*.json). Before the program runs, each
base circulant is re-checked exactly and its independence number computed (checker.
check_circulant). The program (l2_runner.py, CPU budget) returns up to 5 candidate graphs. The
slow checker verifies them exactly, largest first (checker.check_graph, rooted subproblems in
a process pool). When a candidate claims that its first vertices induce a base graph (base,
keep) and the claim holds, only bad sets that touch the other vertices are searched for.

Score per instance: (n_valid - n_base) + near, where n_valid is the largest verified
candidate (the base itself counts, so returning it scores 0), and near = 0.9 / (1 + log2(1 + v))
for a candidate with exactly n_valid + 1 vertices and v violations (#K_r + #independent s-sets,
capped). combined_score = sum of weight * value. Verified graphs larger than the base are saved
to witnesses/.

Environment:
  L2_SUITE        "all" (default) | "calibration" | "frontier"
  L2_INSTANCES    explicit "r,s,witness file,weight;..." (overrides L2_SUITE)
  L2_WITNESS_DIR  where base witness files are read (default witnesses/)
  L2_CPU          CPU seconds for the program per instance (default 300)
  L2_WORKERS      processes for verification (default min(8, cores))
  L2_VERIFY_LIMIT node limit per rooted subproblem (default 2e10)
  L2_SEED_EPOCH   shifts the program seed (default 0)
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import checker  # noqa: E402
from l1_evaluate import WITNESS_DIR, _save  # noqa: E402

RUNNER = os.path.join(HERE, "l2_runner.py")

# (r, s, base file, weight). Calibration: R(4,21) from the 251-vertex (4,20) circulant (others
# reached 266 this way). Frontier: R(4,20) itself; any verified graph above 251 vertices beats
# Yu's R(4,20) >= 252.
SUITES = {
    "calibration": [(4, 21, "l1_r4_s20_p251.json", 1.0)],
    "frontier": [(4, 20, "l1_r4_s20_p251.json", 4.0)],
}
SUITES["all"] = SUITES["calibration"] + SUITES["frontier"]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def suite() -> List[Tuple[int, int, str, float]]:
    raw = _env("L2_INSTANCES", "")
    if raw:
        out = []
        for part in raw.split(";"):
            if part.strip():
                x = part.split(",")
                out.append((int(x[0]), int(x[1]), x[2].strip(), float(x[3]) if len(x) > 3 else 1.0))
        return out
    return SUITES[_env("L2_SUITE", "all")]


def load_bases(r: int, s: int, fname: str, limit: int) -> List[Dict[str, Any]]:
    """Certify every circulant in a Level 1 witness file for (r, s): no K_r and alpha <= s-1."""
    path = os.path.join(_env("L2_WITNESS_DIR", WITNESS_DIR), fname)
    if not os.path.exists(path):
        raise FileNotFoundError(f"{path}: run Level 1 first (l1_evaluate.py saves valid circulants there)")
    with open(path) as f:
        data = json.load(f)
    p = data["p"]
    out = []
    for i, item in enumerate(data["sets"][:4]):
        chk = checker.check_circulant(p, item["S"], r, s, limit=limit)
        if chk.get("valid") is not True or not chk.get("alpha_exact"):
            continue
        out.append(dict(name=f"C{p}_{i}", n=p, p=p, S=chk["S"], alpha=chk["alpha"],
                        rows=[str(x) for x in checker.circulant_rows(p, chk["S"])]))
    if not out:
        raise RuntimeError(f"no base in {fname} is ({r},{s})-good")
    return out


def run_program(program_path: str, ctx: dict) -> dict:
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


def _certified(cand: dict, bases: Dict[str, dict]) -> Tuple[List[int], Optional[int], str]:
    """Vertices certified by a valid base claim, and their alpha bound."""
    b = bases.get(cand.get("base") or "")
    keep = cand.get("keep") or []
    if b is None or not keep:
        return [], None, "no base claim"
    rows = cand["rows"]
    if len(set(keep)) != len(keep) or len(keep) > len(rows) or not all(0 <= v < b["n"] for v in keep):
        return [], None, "base claim malformed: ignored"
    m = len(keep)
    want = checker.induced_rows([int(x) for x in b["rows"]], keep)
    mask = (1 << m) - 1
    if any((rows[i] & mask) != want[i] for i in range(m)):
        return [], None, "base claim false: ignored"
    return list(range(m)), b["alpha"], f"vertices 0..{m - 1} = {b['name']} minus {b['n'] - m}"


def _well_formed(rows: List[int]) -> Optional[str]:
    n = len(rows)
    if n < 1 or n > 4096:
        return f"n = {n} out of range"
    for u, x in enumerate(rows):
        if x < 0 or x >> n or (x >> u) & 1:
            return f"row {u} has bits outside 0..n-1 or a loop"
    for u in range(n):
        x = rows[u]
        while x:
            low = x & -x
            v = low.bit_length() - 1
            x ^= low
            if not (rows[v] >> u) & 1:
                return f"not symmetric at ({u},{v})"
    return None


def evaluate(program_path: str, results_dir: str):
    insts = suite()
    budget = float(_env("L2_CPU", "300"))
    workers = int(_env("L2_WORKERS", str(min(8, os.cpu_count() or 1))))
    limit = int(float(_env("L2_VERIFY_LIMIT", "2e10")))
    epoch = int(_env("L2_SEED_EPOCH", "0"))
    program_path = os.path.abspath(program_path)
    os.makedirs(results_dir, exist_ok=True)
    combined, errors, fb, per, found = 0.0, [], [], {}, []
    for r, s, fname, w in insts:
        tag = f"R({r},{s}) from {fname}"
        bases = load_bases(r, s, fname, limit)
        n0 = max(b["n"] for b in bases)
        ctx = dict(r=r, s=s, seed=1000 * s + 17 * r + 7919 * epoch, budget=budget, bases=bases)
        t0 = time.time()
        run = run_program(program_path, ctx)
        if run.get("status") != "ok":
            errors.append(f"{tag}: {run.get('error', '')[-600:]}")
            fb.append(f"{tag}: PROGRAM FAILED:\n{run.get('error', '')[-800:]}")
            per[tag] = {"error": run.get("error", "")[-300:]}
            continue
        bmap = {b["name"]: b for b in bases}
        cands = []
        for c in run["candidates"][:5]:
            c["rows"] = [int(x) for x in c["rows"]]
            cands.append(c)
        cands.sort(key=lambda c: -len(c["rows"]))
        n_valid, lines, near, near_v = 0, [], 0.0, None
        t1 = time.time()
        for c in cands:
            n = len(c["rows"])
            bad = _well_formed(c["rows"])
            if bad:
                lines.append(f"  - n={n}: MALFORMED ({bad})")
                continue
            if n <= n_valid:
                continue
            cert, calpha, note = _certified(c, bmap)
            chk = checker.check_graph(c["rows"], r, s, cert, calpha, workers=workers, limit=limit)
            state = {True: "VALID", False: "invalid", None: "UNKNOWN (node limit)"}[chk.get("valid")]
            line = f"  - n={n}: {state} ({chk.get('reason')}; {note}; {chk.get('subproblems', 0)} subproblems)"
            if chk.get("valid") is True:
                n_valid = n
                if n > n0:
                    os.makedirs(WITNESS_DIR, exist_ok=True)
                    path = os.path.join(WITNESS_DIR, f"l2_r{r}_s{s}_n{n}_{int(time.time())}.json")
                    os.makedirs(WITNESS_DIR, exist_ok=True)
                    with open(path, "w") as f:
                        json.dump({"r": r, "s": s, "n": n, "rows": [str(x) for x in c["rows"]]}, f)
                    found.append({"r": r, "s": s, "n": n, "file": os.path.relpath(path, HERE)})
            elif chk.get("valid") is False:
                cv = checker.count_violations(c["rows"], r, s, cert, calpha, cap=1_000_000, workers=workers,
                                              limit=500_000_000)
                line += f"; violations: {cv['k_r']} K_{r} + {cv['i_s']} independent {s}-sets" + \
                        ("" if cv["exact"] else " (capped)")
                c["_v"] = cv["violations"]
            lines.append(line)
        for c in cands:
            if len(c["rows"]) == n_valid + 1 and c.get("_v") is not None:
                q = 0.9 / (1 + math.log2(1 + c["_v"]))
                if q > near:
                    near, near_v = q, c["_v"]
        value = max(0, n_valid - n0) + near
        combined += w * value
        per[tag] = {"value": round(value, 4), "weight": w, "n_base": n0, "n_valid": n_valid,
                    "near_violations": near_v, "cpu": run.get("cpu"), "log": run.get("log"),
                    "verify_s": round(time.time() - t1, 1), "program_s": round(t1 - t0, 1)}
        head = (f"{tag} value {value:.3f} x weight {w:g}: largest verified graph {n_valid} vertices "
                f"(base {n0}, so +{max(0, n_valid - n0)})"
                + (f"; near miss at {n_valid + 1} vertices with {near_v} violations" if near_v is not None else "")
                + f"; CPU {run.get('cpu')} of {budget:g} s" + (f"; {run['note']}" if run.get("note") else ""))
        fb.append("\n".join([head] + lines + ([f"  program log: {run['log']}"] if run.get("log") else [])))
    correct = not errors
    metrics = {
        "combined_score": round(combined if correct else 0.0, 6),
        "public": {"found": len(found)},
        "private": {"per_instance": per, "program": program_path, "budget": budget, "found": found},
        "text_feedback": "\n".join(fb),
    }
    if found:
        with open(os.path.join(results_dir, "FOUND.json"), "w") as f:
            json.dump(found, f, indent=1)
    return metrics, correct, ("; ".join(errors)[:2000] if errors else None)


def main(program_path: str, results_dir: str) -> None:
    print(f"Evaluating Level 2 program: {program_path}")
    try:
        metrics, correct, error = evaluate(program_path, results_dir)
    except Exception:  # noqa: BLE001
        import traceback
        metrics = {"combined_score": 0.0, "text_feedback": "evaluator error"}
        correct, error = False, "evaluator error: " + traceback.format_exc()[-1500:]
    _save(results_dir, metrics, correct, error)
    print(f"correct={correct} combined_score={metrics['combined_score']}")
    if error:
        print("error:", error[:500])
    print(metrics.get("text_feedback", ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Evaluate a Level 2 thinning/extension program")
    ap.add_argument("--program_path", default="initial_l2.py")
    ap.add_argument("--results_dir", default="results/l2_smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

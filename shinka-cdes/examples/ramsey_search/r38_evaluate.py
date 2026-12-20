"""
r38_evaluate.py - evaluator for evolving a GRAPH SEARCH program for R(3,8) on 27 vertices
(the early 'AI searches by itself' experiment, rebuilt in this repo).

The program defines construct_graph(n, r, s, seed, time_budget) -> list of n adjacency bitmasks.
Score = 1 / (1 + violations), violations = #triangles + #independent 8-sets (1.0 = a good graph).
With RAMSEY_R38_FEEDBACK=1 (default) the evaluator also writes text feedback explaining WHY the
graph failed (counts, example violating sets, degrees); with 0 it gives the score only.

    python r38_evaluate.py --program_path initial_r38.py
"""
import argparse, itertools, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
RUNNER = r"""
import json, sys, importlib.util
spec = importlib.util.spec_from_file_location("evolved_r38", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
a = json.loads(sys.argv[2])
rows = mod.construct_graph(a["n"], a["r"], a["s"], a["seed"], a["time_budget"])
sys.stdout.write("RESULT_JSON:" + json.dumps([int(x) for x in rows]) + "\n")
"""


def examples(rows, n, size, want_edges, limit=3):
    """A few vertex sets of `size` that are all-edges (want_edges) or all-non-edges."""
    out = []

    def ok(u, v):
        return bool(rows[u] >> v & 1) == want_edges

    def rec(cur, start):
        if len(out) >= limit:
            return
        if len(cur) == size:
            out.append(list(cur))
            return
        for v in range(start, n):
            if all(ok(u, v) for u in cur):
                cur.append(v)
                rec(cur, v + 1)
                cur.pop()
                if len(out) >= limit:
                    return
    rec([], 0)
    return out


def evaluate(program_path):
    n, r, s = (int(os.environ.get(k, d)) for k, d in (("R38_N", "27"), ("R38_R", "3"), ("R38_S", "8")))
    budget = float(os.environ.get("R38_SECONDS", "30"))
    feedback = os.environ.get("RAMSEY_R38_FEEDBACK", "1") == "1"
    import ramsey_core as core
    args = json.dumps(dict(n=n, r=r, s=s, seed=0, time_budget=budget))
    try:
        p = subprocess.run([sys.executable, "-c", RUNNER, os.path.abspath(program_path), args],
                           capture_output=True, text=True, timeout=budget + 30)
    except subprocess.TimeoutExpired:
        return None, f"construct_graph took longer than {budget + 30:.0f} s"
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT_JSON:")), None)
    if line is None:
        return None, "program failed:\n" + (p.stderr or "")[-1500:]
    rows = json.loads(line[len("RESULT_JSON:"):])
    bad = core.check_shape(rows, n)
    if bad:
        return None, bad
    kr, ind = core.violations(rows, n, r, s)
    v = kr + ind
    score = 1.0 / (1 + v)
    fb = ""
    if feedback:
        degs = [bin(x).count("1") for x in rows]
        lines = [f"Graph on {n} vertices: {kr} triangles (K_{r}) and {ind} independent {s}-sets "
                 f"-> {v} violations, score {score:.4f}.",
                 f"Degrees: min {min(degs)}, max {max(degs)}, mean {sum(degs) / n:.2f} "
                 f"(a good graph needs every degree <= {s - 1}, since a vertex's neighbours must be independent)."]
        if kr:
            lines.append("Example triangles: " + "; ".join(map(str, examples(rows, n, r, True))))
        if ind:
            lines.append(f"Example independent {s}-sets: " + "; ".join(map(str, examples(rows, n, s, False))))
        if v == 0:
            lines.append("PERFECT: this graph proves R(3,8) > 27.")
        fb = "\n".join(lines)
    return dict(combined_score=round(score, 6), public={"violations": v, "triangles": kr, "independent_sets": ind},
                private={"rows": rows}, text_feedback=fb), None


def main(program_path, results_dir):
    os.makedirs(results_dir, exist_ok=True)
    t = time.time()
    try:
        metrics, err = evaluate(program_path)
    except Exception:
        import traceback
        metrics, err = None, traceback.format_exc()[-1500:]
    if metrics is None:
        metrics = {"combined_score": 0.0, "text_feedback": f"ERROR: {err}"}
    json.dump(metrics, open(os.path.join(results_dir, "metrics.json"), "w"), indent=2)
    json.dump({"correct": err is None, "error": err}, open(os.path.join(results_dir, "correct.json"), "w"), indent=2)
    print(f"correct={err is None} combined_score={metrics['combined_score']} ({time.time() - t:.0f} s)")
    print(metrics.get("text_feedback", "") or "(no text feedback)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--program_path", default="initial_r38.py")
    ap.add_argument("--results_dir", default="results/r38_smoke")
    a = ap.parse_args()
    main(a.program_path, a.results_dir)

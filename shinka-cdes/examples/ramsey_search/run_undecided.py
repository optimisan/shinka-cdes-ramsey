"""Re-run the layouts in results/sat/undecided_layouts.json with a longer time limit.

    python run_undecided.py --time 3600 --jobs 8 --out results/sat/campaign2

Layouts run from the smallest SAT variable count up. Each result is appended to
<out>/undecided_runs.jsonl as soon as it finishes; the old campaign logs are not touched.
"""
import argparse
import json
import os
from multiprocessing import Pool

from sat_search import HERE, _job


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--time", type=float, default=3600.0, help="seconds per layout")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--solver", default="cadical195")
    ap.add_argument("--queue", default=os.path.join(HERE, "results", "sat", "undecided_layouts.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "results", "sat", "campaign2"))
    a = ap.parse_args()
    layouts = sorted(json.load(open(a.queue))["layouts"], key=lambda x: x["nvars"])
    jobs = [(x["r"], x["s"], x["n"], x["k"], x["m"], a.time, a.solver, a.out) for x in layouts]
    os.makedirs(a.out, exist_ok=True)
    log = os.path.join(a.out, "undecided_runs.jsonl")
    print(f"{len(jobs)} layouts, {a.time:.0f}s each, {a.jobs} jobs", flush=True)
    with Pool(max(1, a.jobs)) as pool, open(log, "a") as f:
        for res in pool.imap_unordered(_job, jobs):
            print(json.dumps({k: v for k, v in res.items() if k != "graph6"}), flush=True)
            f.write(json.dumps(res) + "\n")
            f.flush()
            if res.get("status") == "sat":
                print(f"*** WITNESS FOUND: {res.get('witness_file')}", flush=True)


if __name__ == "__main__":
    main()

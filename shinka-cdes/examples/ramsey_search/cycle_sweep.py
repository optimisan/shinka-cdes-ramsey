"""
cycle_sweep.py - systematic, pruned search over ONE-PERMUTATION symmetries.

Key fact: the family "graphs on n vertices invariant under permutation g" depends (up to renaming
the vertices) only on the CYCLE TYPE of g, e.g. (8,8,8,8,8) or (6,6,6,6,6,6,2,1). So instead of
trying many rules that are secretly the same, we try each cycle type ONCE.

Pruning (skip work that cannot change the answer):
  1. one run per cycle type (all permutations with the same type give the same family);
  2. IMPLIED EMPTY: if g^k's family is proven empty, g's family is empty too (a graph with symmetry g
     also has symmetry g^k), so g is skipped;
  3. --pow2: only types whose order is a power of 2 (recent public notes on (3,10;40)-graphs claim
     every automorphism has power-of-2 order, and no involution fixes more than 30 vertices);
  4. results are saved in a CSV and reloaded, so a second run never redoes decided types.

    python cycle_sweep.py --n 39 --only 6,6,6,6,6,6,2,1           (re-find the 39-guest party)
    python cycle_sweep.py --n 40 --pow2 --seconds 20              (the open problem)
"""
import argparse, csv, math, os, sys
from concurrent.futures import ProcessPoolExecutor
from functools import reduce

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pattern_evaluate import pair_orbits  # noqa: E402


def cycle_types(n, parts):
    def rec(m, mx):
        if m == 0:
            yield ()
            return
        for p in parts:
            if p <= mx and p <= m:
                for rest in rec(m - p, p):
                    yield (p,) + rest
    return [t for t in rec(n, max(parts)) if any(x > 1 for x in t)]


def perm_of(t):
    g, s = [], 0
    for L in t:
        g += [s + (i + 1) % L for i in range(L)]
        s += L
    return g


def power_type(t, k):
    """Cycle type of g^k when g has cycle type t."""
    out = []
    for L in t:
        d = math.gcd(L, k)
        out += [L // d] * d
    return tuple(sorted(out, reverse=True))


def order(t):
    return reduce(lambda a, b: a * b // math.gcd(a, b), t, 1)


def key(t):
    return "-".join(map(str, t))


def job(args):
    r, s, n, t, seconds = args
    from subproblem import Subproblem, solve
    groups = pair_orbits(n, [perm_of(t)])
    sp = Subproblem(n, groups, label=f"cycles_{key(t)}")
    res = solve(sp, r, s, conflicts=None, seconds=seconds, degree=True,
                out_dir=os.path.join(HERE, "results", "cycle_witnesses"))
    return dict(type=key(t), orbits=len(groups), order=order(t), status=res["status"],
                conflicts=res.get("conflicts"), seconds=res.get("seconds"), note="",
                witness=res.get("witness_file", ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--r", type=int, default=3)
    ap.add_argument("--s", type=int, default=10)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seconds", type=float, default=20, help="per cycle type")
    ap.add_argument("--min", type=int, default=40, help="fewest orbits to try")
    ap.add_argument("--max", type=int, default=260, help="most orbits to try")
    ap.add_argument("--pow2", action="store_true", help="only power-of-2 orders (see notes above)")
    ap.add_argument("--only", help="comma-separated cycle type to try alone, e.g. 8,8,8,8,8")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    n = a.n
    path = os.path.join(HERE, "results", f"cycle_sweep_R{a.r}_{a.s}_n{n}.csv")
    done = {}
    if os.path.exists(path):
        with open(path) as f:
            for row in csv.DictReader(f):
                done[row["type"]] = row
    empty = {k for k, v in done.items() if v["status"] in ("unsat", "implied-unsat")}

    if a.only:
        cands = [tuple(sorted((int(x) for x in a.only.split(",")), reverse=True))]
    else:
        parts = [32, 16, 8, 4, 2, 1] if a.pow2 else list(range(n, 0, -1))
        cands = cycle_types(n, parts)
        if a.pow2:   # public claim: no involution of a (3,10;40)-graph fixes more than 30 vertices
            cands = [t for t in cands if not (max(t) == 2 and t.count(1) > 30)]
    sized = []
    for t in cands:
        k = len(pair_orbits(n, [perm_of(t)]))
        if a.only or a.min <= k <= a.max:
            sized.append((k, t))
    sized.sort()   # narrow (fast) families first

    rows = list(done.values())
    todo, skipped_done, implied = [], 0, 0
    for k, t in sized:
        if key(t) in done:
            skipped_done += 1
            continue
        imp = next((power_type(t, j) for j in range(2, order(t)) if key(power_type(t, j)) in empty), None)
        if imp is not None:
            implied += 1
            row = dict(type=key(t), orbits=k, order=order(t), status="implied-unsat", conflicts="",
                       seconds=0, note=f"g^k has type {key(imp)}, already proven empty", witness="")
            rows.append(row)
            empty.add(key(t))
            continue
        todo.append((a.r, a.s, n, t, a.seconds))
    print(f"R({a.r},{a.s}) n={n}: {len(sized)} cycle types in range; {skipped_done} already decided earlier, "
          f"{implied} implied empty, {len(todo)} to run (worst case ~{len(todo) * a.seconds / a.workers / 60:.0f} min)",
          flush=True)

    def save():
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["type", "orbits", "order", "status", "conflicts", "seconds", "note", "witness"])
            w.writeheader()
            w.writerows(rows)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for row in ex.map(job, todo):
            rows.append(row)
            if row["status"] == "unsat":
                empty.add(row["type"])
            print(f"  cycle type ({row['type']}): {row['orbits']} orbits -> {row['status'].upper()} ({row['seconds']} s)"
                  + ("   *** FOUND: " + row["witness"] if row["status"] == "sat" else ""), flush=True)
            save()
    save()
    st = [x["status"] for x in rows]
    print(f"\nTotal so far: {st.count('sat')} FOUND, {st.count('unsat')} proven empty, "
          f"{st.count('implied-unsat')} implied empty, "
          f"{len(st) - st.count('sat') - st.count('unsat') - st.count('implied-unsat')} undecided. Saved {path}")


if __name__ == "__main__":
    main()

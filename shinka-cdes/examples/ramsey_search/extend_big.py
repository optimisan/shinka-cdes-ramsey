"""Exact extension of a Ramsey witness of any size: delete d vertices, add d+1, solve by SAT.

    python extend_big.py --cell 4,11 --d 0             # best witness of R(4,11) in the witness file
    python extend_big.py --cell 3,17 --d 2 --attempts 50 --time 120 --jobs 2

A (r,s)-good graph G on n vertices is given. Delete a set D of d vertices and add d+1 new vertices.
Pairs among the kept vertices stay fixed. Every pair touching a new vertex is a SAT variable.
Any K_r or independent s-set of the result must contain a new vertex, because G is good. So the
search is CEGAR: solve, then for each new vertex w look for a clique of size r-1 inside N(w) and
an independent set of size s-1 inside the non-neighbours of w (exact bitset branch and bound,
no size limit), add one clause per violation found, and repeat. It ends with
  sat    a graph on n+1 vertices, checked again from scratch: a new lower bound R(r,s) >= n+2,
  unsat  no way to re-add d+1 vertices after deleting this D,
  timeout.
UNSAT for one D says nothing about other deletion sets. With d = 0 the result is exact: UNSAT
means G cannot be extended by one vertex.

Results go to results/extend_big/<cell>.jsonl; a witness is also written as graph6 + JSON.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "witnesses"))
from build_witnesses import from_graph6, to_graph6  # noqa: E402

WITNESS_FILE = os.path.join(HERE, "witnesses", "frontier_witnesses.json")


class Timeout(Exception):
    pass


def find_clique(rows, cand: int, k: int, deadline: float):
    """A clique of size k inside the vertex set `cand` (bitmask), as a list, or None. Exact."""
    if k <= 0:
        return []
    calls = [0]
    stack = []

    def colours(c: int):
        out, colour, left = [], 0, c
        while left:
            colour += 1
            avail = left
            while avail:
                low = avail & -avail
                v = low.bit_length() - 1
                avail &= ~low & ~rows[v]
                left &= ~low
                out.append((v, colour))
        return out

    def expand(c: int) -> bool:
        calls[0] += 1
        if calls[0] & 1023 == 0 and time.time() > deadline:
            raise Timeout
        for v, col in reversed(colours(c)):
            if len(stack) + col < k:
                return False
            stack.append(v)
            if len(stack) >= k or expand(c & rows[v]):
                return True
            stack.pop()
            c &= ~(1 << v)
        return False

    return list(stack) if expand(cand) else None


def greedy_clique(rows, cand: int, k: int, rng: random.Random, tries: int):
    """Cheap heuristic: randomized greedy cliques inside `cand`; one of size k, or None."""
    for _ in range(tries):
        c, q = cand, []
        while c and len(q) < k:
            # pick among the candidates with most neighbours left in c (random tie-break, sampled)
            vs = []
            x = c
            while x:
                low = x & -x
                vs.append(low.bit_length() - 1)
                x ^= low
            sample = vs if len(vs) <= 24 else rng.sample(vs, 24)
            best = max(sample, key=lambda v: (bin(rows[v] & c).count("1"), rng.random()))
            q.append(best)
            c &= rows[best]
        if len(q) >= k:
            return q
    return None


def small_cliques(rows, k: int, limit: int):
    """All cliques of size k (k <= 3) among the rows, or None if there are more than `limit`."""
    n = len(rows)
    out = []
    if k == 1:
        return [[v] for v in range(n)]
    for u in range(n):
        x = rows[u] >> (u + 1) << (u + 1)
        while x:
            low = x & -x
            v = low.bit_length() - 1
            x ^= low
            if k == 2:
                out.append([u, v])
            else:
                y = rows[u] & rows[v] >> (v + 1) << (v + 1)
                while y:
                    lw = y & -y
                    out.append([u, v, lw.bit_length() - 1])
                    y ^= lw
            if len(out) > limit:
                return None
    return out


def complement(rows):
    n = len(rows)
    full = (1 << n) - 1
    return [(~rows[u] & full) & ~(1 << u) for u in range(n)]


def is_good(rows, r, s, deadline) -> bool:
    full = (1 << len(rows)) - 1
    return find_clique(rows, full, r, deadline) is None and \
        find_clique(complement(rows), full, s, deadline) is None


def extend(rows, r, s, drop, seconds, max_rounds=100000):
    """CEGAR extension: delete `drop`, add len(drop)+1 vertices. Returns a result dict."""
    from pysat.solvers import Cadical195

    t0 = time.time()
    deadline = t0 + seconds
    n = len(rows)
    keep = [v for v in range(n) if v not in set(drop)]
    m = len(keep)                       # kept vertices are 0..m-1
    a = len(drop) + 1                   # new vertices are m..m+a-1
    N = m + a
    pos = {v: i for i, v in enumerate(keep)}
    base = [0] * N
    for v in keep:
        x = rows[v]
        while x:
            low = x & -x
            u = low.bit_length() - 1
            x ^= low
            if u in pos:
                base[pos[v]] |= 1 << pos[u]
    var = {}
    for w in range(m, N):
        for u in range(w):
            var[(u, w)] = len(var) + 1

    def vid(u, v):
        return var.get((u, v) if u < v else (v, u))

    sol = Cadical195()
    rng = random.Random(len(drop) * 1000003 + n)
    rounds = clauses = 0
    # K_r made of one new vertex and an (r-1)-clique of kept vertices: add all of them now when few
    # (r = 3: edges, r = 4: triangles). The lazy loop still finds the K_r with several new vertices.
    if r - 1 <= 3:
        kc = small_cliques(base[:m], r - 1, 400000 // a)
        if kc is not None:
            for w in range(m, N):
                for q in kc:
                    sol.add_clause([-vid(x, w) for x in q])
            clauses += len(kc) * a
    status = "timeout"
    graph = None
    try:
        while rounds < max_rounds:
            rounds += 1
            if time.time() > deadline:
                raise Timeout
            if not sol.solve():
                status = "unsat"
                break
            model = set(l for l in sol.get_model() if l > 0)
            g = list(base)
            for (u, w), i in var.items():
                if i in model:
                    g[u] |= 1 << w
                    g[w] |= 1 << u
            gc = complement(g)
            added = 0
            for exact in (False, True):     # cheap greedy pass first; exact search only if it finds nothing
                for w in range(m, N):
                    for rows_, k, sign in ((g, r - 1, -1), (gc, s - 1, 1)):
                        q = (find_clique(rows_, rows_[w], k, deadline) if exact
                             else greedy_clique(rows_, rows_[w], k, rng, 8))
                        if q is not None:
                            Q = q + [w]
                            sol.add_clause([sign * vid(x, y) for i, x in enumerate(Q) for y in Q[i + 1:]
                                            if vid(x, y)])
                            added += 1
                if added:
                    break
            clauses += added
            if added == 0:
                if is_good(g, r, s, time.time() + 3600):   # independent re-check from scratch
                    status, graph = "sat", g
                else:
                    status = "error: final check failed"
                break
    except Timeout:
        pass
    finally:
        sol.delete()
    return dict(status=status, rounds=rounds, clauses=clauses, nvars=len(var),
                seconds=round(time.time() - t0, 2), graph=graph)


def _job(args):
    r, s, rows, drop, seconds, out_dir, tag = args
    res = extend(rows, r, s, drop, seconds)
    out = {k: v for k, v in res.items() if k != "graph"}
    out.update(cell=f"{r},{s}", n_from=len(rows), d=len(drop), drop=sorted(drop), source=tag)
    if res["graph"] is not None:
        g = res["graph"]
        stem = os.path.join(out_dir, f"R{r}_{s}_n{len(g)}_{int(time.time())}")
        with open(stem + ".g6", "w") as f:
            f.write(to_graph6(g) + "\n")
        with open(stem + ".json", "w") as f:
            json.dump(dict(r=r, s=s, n=len(g), bound=f"R({r},{s}) >= {len(g) + 1}",
                           rows_hex=[format(x, "x") for x in g], **out), f)
        out["witness_file"] = stem + ".g6"
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", required=True, help="r,s")
    ap.add_argument("--graph6", help="graph6 file to extend instead of the best witness in the witness file")
    ap.add_argument("--index", type=int, help="witness index in the witness file (default: best for the cell)")
    ap.add_argument("--d", type=int, default=0)
    ap.add_argument("--attempts", type=int, default=1, help="random deletion sets (ignored for d = 0)")
    ap.add_argument("--time", type=float, default=600.0, help="seconds per attempt")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(HERE, "results", "extend_big"))
    a = ap.parse_args()
    r, s = map(int, a.cell.split(","))
    if a.graph6:
        rows, tag = from_graph6(open(a.graph6).read().split()[0]), a.graph6
    else:
        doc = json.load(open(WITNESS_FILE))
        idx = a.index if a.index is not None else doc["cells"][f"{r},{s}"]["witness_index"]
        w = doc["witnesses"][idx]
        assert (w["r"], w["s"]) == (r, s), "witness index is for another cell"
        rows, tag = from_graph6(w["graph6"]), w["url"]
    n = len(rows)
    os.makedirs(a.out, exist_ok=True)
    rng = random.Random(a.seed)
    drops = [[]] if a.d == 0 else [rng.sample(range(n), a.d) for _ in range(a.attempts)]
    jobs = [(r, s, rows, dr, a.time, a.out, tag) for dr in drops]
    log = os.path.join(a.out, f"R{r}_{s}.jsonl")
    print(f"R({r},{s}) from n={n}: d={a.d}, {len(jobs)} attempts, {a.time:.0f}s each, {a.jobs} jobs", flush=True)
    with Pool(max(1, a.jobs)) as pool, open(log, "a") as f:
        for res in pool.imap_unordered(_job, jobs):
            print(json.dumps(res), flush=True)
            f.write(json.dumps(res) + "\n")
            f.flush()
            if res["status"] == "sat":
                print(f"*** NEW WITNESS: {res['witness_file']}", flush=True)


if __name__ == "__main__":
    main()

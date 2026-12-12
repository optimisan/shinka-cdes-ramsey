#!/usr/bin/env python3
"""
Complete search for Ramsey (r, s; n) graphs inside a SYMMETRY FAMILY, by SAT with lazily added
constraints (CEGAR). NOT evolved; a standalone frontier tool.

Family: block-circulant graphs with k blocks of size m (vertex (i, a) = i*m + a, Z_m acting in
every block), on N = k*m vertices, of which the first n are kept (an induced subgraph of a good
graph is good). One boolean variable per edge ORBIT:
    diagonal block i, distance d in 1..m//2      (i,a) ~ (i,a+-d)
    blocks i < j,     difference d in 0..m-1      (i,a) ~ (j,a+d)
so there are k*(m//2) + C(k,2)*m variables instead of C(n,2).

Loop: the SAT solver proposes an assignment -> build the graph (kernel) -> list violated K_r and
independent s-sets -> each becomes a clause over orbit variables ("not all these orbits are
edges" / "not all are non-edges") -> repeat. Ends with
    SAT    a verified witness (saved as graph6 + JSON under --out), or
    UNSAT  a proof that NO graph in this family is (r, s)-good (exhaustive for the family), or
    TIMEOUT.

Backends: python-sat (CaDiCaL, incremental; needed for real cells) or a small built-in DPLL
that only handles tiny families (for tests).

    python sat_search.py --r 3 --s 7 --n 22 --k 2 --m 11
    python sat_search.py --r 4 --s 6 --n 36 --auto --time 1800 --jobs 6     # every family N in [n, n+6]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import threading
import time
from multiprocessing import Pool
from typing import Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ramsey_core as core  # noqa: E402
import ramsey_kernel  # noqa: E402


# ----------------------------------------------------------------------------- family

class BlockCirculant:
    def __init__(self, k: int, m: int, n_keep: int):
        if not (1 <= k <= 8 and m >= 2 and n_keep <= k * m <= 64 and n_keep >= 2):
            raise ValueError(f"unsupported family k={k} m={m} n={n_keep}")
        self.k, self.m, self.n = k, m, n_keep
        self.vars: List[Tuple[int, int, int]] = []          # var id - 1 -> (i, j, d)
        self.index: Dict[Tuple[int, int, int], int] = {}
        for i in range(k):
            for j in range(i, k):
                for d in (range(1, m // 2 + 1) if i == j else range(m)):
                    self.index[(i, j, d)] = len(self.vars) + 1
                    self.vars.append((i, j, d))

    @property
    def nvars(self) -> int:
        return len(self.vars)

    def var_of_pair(self, u: int, v: int) -> int:
        m = self.m
        i, a = divmod(u, m)
        j, b = divmod(v, m)
        if i == j:
            d = (b - a) % m
            return self.index[(i, i, min(d, m - d))]
        if i > j:
            i, a, j, b = j, b, i, a
        return self.index[(i, j, (b - a) % m)]

    def masks(self, true_vars) -> List[int]:
        k = self.k
        masks = [0] * (k * k)
        for v in true_vars:
            i, j, d = self.vars[v - 1]
            masks[i * k + j] |= 1 << d
        return masks

    def name(self) -> str:
        return f"bc_k{self.k}_m{self.m}_N{self.k * self.m}_n{self.n}"

    def rows(self, model, K) -> List[int]:
        return K.blockcirc_rows(self.k, self.m, self.masks(model), self.n)

    def symmetry_clauses(self) -> List[List[int]]:
        """Sound symmetry breaking. Rotating a fully kept block j >= 1 by t, (j,a) -> (j,a+t),
        maps the family to itself and keeps the kept vertex set, and shifts every block-(0,j)
        difference by t. So WLOG, if blocks 0 and j are joined at all, difference 0 is an edge."""
        out = []
        if self.m > self.n:
            return out
        full = [j for j in range(1, self.k) if (j + 1) * self.m <= self.n]
        for j in full:
            x0 = self.index[(0, j, 0)]
            for d in range(1, self.m):
                out.append([-self.index[(0, j, d)], x0])
        # Blocks 1..k-1 that are fully kept are interchangeable (the rotation rule above is
        # invariant under permuting them), so WLOG their diagonal masks are lex non-decreasing.
        # Lex a <= b with auxiliary "prefix equal" variables numbered above nvars.
        aux = self.nvars
        for j, j2 in zip(full, full[1:]):
            a = [self.index[(j, j, d)] for d in range(1, self.m // 2 + 1)]
            b = [self.index[(j2, j2, d)] for d in range(1, self.m // 2 + 1)]
            e_prev = None
            for ai, bi in zip(a, b):
                pre = [] if e_prev is None else [-e_prev]
                out.append(pre + [-ai, bi])
                aux += 1
                e = aux
                out.append(pre + [ai, bi, e])
                out.append(pre + [-ai, -bi, e])
                e_prev = e
        return out


class Extension:
    """Fixed (r, s)-good graph on n0 vertices plus t NEW vertices whose incident pairs are free:
    one variable per pair (new, old) and (new, new). Every violation in the whole graph must use a
    free pair (the fixed part is good), so each clause is over free variables only.
    Delete vertices from a base graph first (induced_rows) to get an 'n - t, re-add t+1' move."""

    def __init__(self, base_rows: Sequence[int], t: int):
        self.n0 = len(base_rows)
        self.t = t
        self.n = self.n0 + t
        if self.n > 64:
            raise ValueError("n > 64")
        self.base = list(base_rows)
        self.pairs: List[Tuple[int, int]] = []
        self.index: Dict[Tuple[int, int], int] = {}
        for x in range(self.n0, self.n):
            for u in range(x):
                self.index[(u, x)] = len(self.pairs) + 1
                self.pairs.append((u, x))

    @property
    def nvars(self) -> int:
        return len(self.pairs)

    def var_of_pair(self, u: int, v: int) -> int:
        if u > v:
            u, v = v, u
        return self.index.get((u, v), 0)

    def rows(self, model, K=None) -> List[int]:
        rows = self.base + [0] * self.t
        for v in model:
            u, x = self.pairs[v - 1]
            rows[u] |= 1 << x
            rows[x] |= 1 << u
        return rows

    def name(self) -> str:
        return f"ext_n0{self.n0}_t{self.t}_n{self.n}"


def induced_rows(rows: Sequence[int], keep: Sequence[int]) -> List[int]:
    keep = list(keep)
    pos = {v: i for i, v in enumerate(keep)}
    out = []
    for v in keep:
        x = 0
        for u, i in pos.items():
            if (rows[v] >> u) & 1:
                x |= 1 << i
        out.append(x)
    return out


# ----------------------------------------------------------------------------- SAT backends

class PySatBackend:
    def __init__(self, nvars: int, solver_name: str):
        from pysat.solvers import Solver  # type: ignore
        self.s = Solver(name=solver_name)
        self.nvars = nvars
        # CaDiCaL in pysat has no interrupt(); bound it with conflict-budget chunks instead.
        self.chunked = solver_name.startswith("cadical")
        self.chunk = 20_000

    def add(self, clause: Sequence[int]) -> None:
        self.s.add_clause(list(clause))

    def solve(self, seconds: float) -> Optional[Optional[List[int]]]:
        """Returns ("sat", true vars) / ("unsat", None) / ("timeout", None)."""
        if self.chunked:
            deadline = time.time() + seconds
            res = None
            while True:
                t0 = time.time()
                self.s.conf_budget(self.chunk)
                res = self.s.solve_limited()
                dt = time.time() - t0
                if res is not None:
                    break
                left = deadline - time.time()
                if left <= 0:
                    break
                # aim for ~2 s per chunk so the deadline is respected to within a few seconds
                if dt < 0.5:
                    self.chunk = min(self.chunk * 2, 5_000_000)
                elif dt > 4:
                    self.chunk = max(self.chunk // 2, 1000)
        else:
            timer = threading.Timer(max(0.01, seconds), self.s.interrupt)
            timer.start()
            try:
                res = self.s.solve_limited(expect_interrupt=True)
            finally:
                timer.cancel()
            self.s.clear_interrupt()
        if res is None:
            return ("timeout", None)
        if res is False:
            return ("unsat", None)
        return ("sat", [x for x in self.s.get_model() if x > 0])


class TinyDPLL:
    """Plain DPLL with unit propagation and phase saving. Re-solves from scratch each call.
    Only for tiny families (tests, sanity); use python-sat for anything real."""

    def __init__(self, nvars: int, seed: int = 1):
        self.nvars = nvars
        self.clauses: List[List[int]] = []
        self.phase = {v: False for v in range(1, nvars + 1)}
        self.rng = random.Random(seed)

    def add(self, clause):
        self.clauses.append(sorted(set(clause)))

    def solve(self, seconds: float):
        deadline = time.time() + seconds
        assign: Dict[int, bool] = {}

        def propagate(assign):
            changed = True
            while changed:
                changed = False
                for c in self.clauses:
                    unassigned, sat = None, False
                    n_un = 0
                    for lit in c:
                        val = assign.get(abs(lit))
                        if val is None:
                            n_un += 1
                            unassigned = lit
                        elif val == (lit > 0):
                            sat = True
                            break
                    if sat:
                        continue
                    if n_un == 0:
                        return False
                    if n_un == 1:
                        assign[abs(unassigned)] = unassigned > 0
                        changed = True
            return True

        def rec(assign):
            if time.time() > deadline:
                raise TimeoutError
            if not propagate(assign):
                return None
            free = [v for v in range(1, self.nvars + 1) if v not in assign]
            if not free:
                return assign
            v = free[0]
            for val in (self.phase[v], not self.phase[v]):
                a2 = dict(assign)
                a2[v] = val
                r = rec(a2)
                if r is not None:
                    return r
            return None

        try:
            res = rec(assign)
        except TimeoutError:
            return ("timeout", None)
        if res is None:
            return ("unsat", None)
        for v, val in res.items():
            self.phase[v] = val
        return ("sat", [v for v, val in res.items() if val])


def make_backend(nvars: int, prefer: str):
    if prefer != "tiny":
        try:
            return PySatBackend(nvars, prefer), "pysat:" + prefer
        except ImportError:
            pass
    return TinyDPLL(nvars), "tiny-dpll"


# ----------------------------------------------------------------------------- graph6 / output

def to_graph6(rows: Sequence[int]) -> str:
    n = len(rows)
    out = [chr(n + 63)] if n < 63 else ["~", chr(((n >> 12) & 63) + 63), chr(((n >> 6) & 63) + 63),
                                        chr((n & 63) + 63)]
    bits = [(rows[i] >> j) & 1 for j in range(1, n) for i in range(j)]
    bits += [0] * (-len(bits) % 6)
    for p in range(0, len(bits), 6):
        x = 0
        for b in bits[p:p + 6]:
            x = (x << 1) | b
        out.append(chr(x + 63))
    return "".join(out)


def from_graph6(line: str) -> List[int]:
    data = [ord(c) - 63 for c in line.strip()]
    if data[0] == 63:
        n = (data[1] << 12) | (data[2] << 6) | data[3]
        data = data[4:]
    else:
        n = data[0]
        data = data[1:]
    bits = [(x >> (5 - i)) & 1 for x in data for i in range(6)]
    rows = [0] * n
    p = 0
    for j in range(1, n):
        for i in range(j):
            if bits[p]:
                rows[i] |= 1 << j
                rows[j] |= 1 << i
            p += 1
    return rows


def load_graph(path: str) -> List[int]:
    """graph6 file (first line) or a witness JSON with 'rows'."""
    return load_graphs(path)[0]


def load_graphs(path: str) -> List[List[int]]:
    """All graphs in a graph6 file (one per line), or the one graph of a witness JSON.
    (graph6 of a 60-vertex graph starts with '{', so JSON is detected by parsing, not by '{'.)"""
    text = open(path).read().strip()
    if text.startswith('{"') or text.startswith("{\n"):
        try:
            return [json.loads(text)["rows"]]
        except (ValueError, KeyError):
            pass
    return [from_graph6(x) for x in text.splitlines() if x.strip()]


def save_witness(out_dir: str, r: int, s: int, rows: List[int], meta: dict) -> str:
    os.makedirs(out_dir, exist_ok=True)
    n = len(rows)
    path = os.path.join(out_dir, f"R{r}_{s}_n{n}_{meta['family']}.json")
    with open(path, "w") as f:
        json.dump({"r": r, "s": s, "n": n, "graph6": to_graph6(rows), "rows": rows, **meta}, f)
    return path


# ----------------------------------------------------------------------------- CEGAR loop

def cegar(r: int, s: int, n: int, k: int, m: int, seconds: float, solver: str = "cadical195",
          cuts: int = 200, out_dir: Optional[str] = None, verbose: bool = False) -> dict:
    res = solve_family(BlockCirculant(k, m, n), r, s, seconds, solver, cuts, out_dir, verbose)
    res.update(k=k, m=m)
    return res


def solve_family(fam, r: int, s: int, seconds: float, solver: str = "cadical195", cuts: int = 200,
                 out_dir: Optional[str] = None, verbose: bool = False, symmetry: bool = True) -> dict:
    K = ramsey_kernel.load()
    if K is None:
        raise RuntimeError("compiled kernel unavailable")
    n = fam.n
    sat, backend = make_backend(fam.nvars, solver)
    if symmetry and hasattr(fam, "symmetry_clauses"):
        for cl in fam.symmetry_clauses():
            sat.add(cl)
    t0 = time.time()
    iters = n_clauses = 0
    seen = set()
    status = "timeout"
    witness = None
    while time.time() - t0 < seconds:
        iters += 1
        st, model = sat.solve(seconds - (time.time() - t0))
        if st != "sat":
            status = st
            break
        model = [x for x in model if x <= fam.nvars]  # drop auxiliary variables
        rows = fam.rows(model, K)
        g = K.graph(rows, limit=20_000_000)
        new = 0
        for indep, size in ((False, r), (True, s)):
            for c in g.list_sets(size, indep, cuts, seed=iters * 2 + indep):
                vs = {fam.var_of_pair(c[a], c[b]) for a in range(size) for b in range(a + 1, size)}
                vs.discard(0)  # fixed pairs (Extension)
                if not vs:
                    raise AssertionError("violation inside the fixed part: base graph is not good")
                cl = tuple(sorted(vs)) if indep else tuple(sorted(-v for v in vs))
                if cl not in seen:
                    seen.add(cl)
                    sat.add(cl)
                    new += 1
        n_clauses += new
        if verbose and iters % 50 == 0:
            print(f"  [{fam.name()}] iter {iters} clauses {n_clauses} t={time.time() - t0:.1f}s", flush=True)
        if new == 0:
            # no violation listed: confirm exactly with the TRUSTED pure-Python counter
            kr, is_ = core.violations(rows, n, r, s, cap=1)
            if kr == 0 and is_ == 0:
                status, witness = "sat", rows
                break
            if g.aborted():
                status = "error: node limit hit while listing violations"
                break
            raise AssertionError("kernel listed no violation but the trusted check found one")
    res = dict(r=r, s=s, n=n, family=fam.name(), nvars=fam.nvars, status=status,
               iterations=iters, clauses=n_clauses, seconds=round(time.time() - t0, 2), backend=backend)
    if witness is not None:
        res["graph6"] = to_graph6(witness)
        if out_dir:
            res["witness_file"] = save_witness(out_dir, r, s, witness, res)
    return res


def extend_search(r: int, s: int, rows: Sequence[int], d: int, attempts: int, seconds: float,
                  solver: str = "cadical195", seed: int = 0, out_dir: Optional[str] = None,
                  log=None) -> Optional[dict]:
    """Grow a good graph by one vertex: repeatedly delete d vertices (random choice) and solve for
    d + 1 new ones. d = 0 is the plain one-vertex extension (one attempt suffices)."""
    rng = random.Random(seed)
    n0 = len(rows)
    tried = set()
    for a in range(attempts if d > 0 else 1):
        drop = tuple(sorted(rng.sample(range(n0), d)))
        if drop in tried:
            continue
        tried.add(drop)
        keep = [v for v in range(n0) if v not in drop]
        fam = Extension(induced_rows(rows, keep), d + 1)
        res = solve_family(fam, r, s, seconds, solver, out_dir=out_dir)
        res.update(drop=list(drop), attempt=a)
        if log:
            log(res)
        if res["status"] == "sat":
            return res
    return None


def families(n: int, extra: int = 6, kmax: int = 8) -> List[Tuple[int, int]]:
    out = []
    for N in range(n, min(64, n + extra) + 1):
        for k in range(1, kmax + 1):
            if N % k == 0 and N // k >= 3:
                out.append((k, N // k))
    out.sort(key=lambda t: (t[0] * t[1] - n, t[0]))
    return out


def _job(args):
    r, s, n, k, m, seconds, solver, out_dir = args
    try:
        return cegar(r, s, n, k, m, seconds, solver, out_dir=out_dir)
    except Exception as e:  # noqa: BLE001
        return dict(r=r, s=s, n=n, k=k, m=m, status=f"error: {e!r}"[:300])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--r", type=int, required=True)
    ap.add_argument("--s", type=int, required=True)
    ap.add_argument("--n", type=int, help="target order (block-circulant mode)")
    ap.add_argument("--extend", help="seed graph (graph6 or witness JSON): grow it by one vertex")
    ap.add_argument("--d", type=int, default=0, help="extension: delete d vertices, re-add d+1")
    ap.add_argument("--attempts", type=int, default=100, help="extension: deletion sets per job")
    ap.add_argument("--rounds", type=int, default=1, help="extension: tasks per seed graph")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--k", type=int)
    ap.add_argument("--m", type=int)
    ap.add_argument("--auto", action="store_true", help="every block-circulant family with N in [n, n+extra]")
    ap.add_argument("--extra", type=int, default=6)
    ap.add_argument("--time", type=float, default=600.0, help="seconds per family")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--solver", default="cadical195", help="python-sat solver name, or 'tiny'")
    ap.add_argument("--out", default=os.path.join(HERE, "results", "sat"))
    a = ap.parse_args()
    if a.extend:
        return main_extend(a)
    if a.n is None:
        ap.error("--n is required unless --extend")
    if a.auto:
        fams = families(a.n, a.extra)
    elif a.k and a.m:
        fams = [(a.k, a.m)]
    else:
        ap.error("give --k and --m, or --auto")
    jobs = [(a.r, a.s, a.n, k, m, a.time, a.solver, a.out) for k, m in fams]
    log = os.path.join(a.out, f"log_R{a.r}_{a.s}_n{a.n}.jsonl")
    os.makedirs(a.out, exist_ok=True)
    print(f"R({a.r},{a.s}) n={a.n}: {len(jobs)} families, {a.time:.0f}s each, {a.jobs} jobs", flush=True)
    with Pool(max(1, a.jobs)) as pool, open(log, "a") as f:
        for res in pool.imap_unordered(_job, jobs):
            print(json.dumps({k: v for k, v in res.items() if k != "graph6"}), flush=True)
            f.write(json.dumps(res) + "\n")
            f.flush()
            if res.get("status") == "sat":
                print(f"*** WITNESS FOUND: {res.get('witness_file')}", flush=True)


def _ext_job(args):
    r, s, rows, d, attempts, seconds, solver, out_dir, seed = args
    stats = {"unsat": 0, "timeout": 0}
    timeouts = []
    try:
        def log(res):
            stats[res["status"]] = stats.get(res["status"], 0) + 1
            if res["status"] == "timeout":
                timeouts.append(res["drop"])
        res = extend_search(r, s, rows, d, attempts, seconds, solver, seed, out_dir, log)
    except Exception as e:  # noqa: BLE001
        return dict(seed=seed, status=f"error: {e!r}"[:300])
    out = dict(seed=seed, d=d, n=len(rows) + 1, g6=to_graph6(rows)[:12], status="sat" if res else "none",
               **stats)
    out["timeout_drops"] = timeouts
    if res:
        out.update(witness_file=res.get("witness_file"), drop=res["drop"])
    return out


def main_extend(a) -> None:
    graphs = load_graphs(a.extend)
    n0 = len(graphs[0])
    for rows in graphs:
        kr, is_ = core.violations(rows, len(rows), a.r, a.s, cap=1)
        if kr or is_ or len(rows) != n0:
            raise SystemExit(f"seed graph is not ({a.r},{a.s})-good on {n0}: {kr} K{a.r}, {is_} I{a.s}")
    os.makedirs(a.out, exist_ok=True)
    # one task per (graph, round); each task samples `attempts` deletion sets of that graph
    reps = max(1, a.rounds) if a.d > 0 else 1
    jobs = [(a.r, a.s, graphs[g], a.d, a.attempts, a.time, a.solver, a.out, a.seed + 1000 * rd + g)
            for rd in range(reps) for g in range(len(graphs))]
    log = os.path.join(a.out, f"ext_R{a.r}_{a.s}_n{n0 + 1}.jsonl")
    print(f"extend R({a.r},{a.s}) {n0}->{n0 + 1}: delete {a.d}, add {a.d + 1}; "
          f"{len(graphs)} seed graphs, {len(jobs)} tasks x {a.attempts} attempts, {a.time:.0f}s each", flush=True)
    with Pool(max(1, a.jobs)) as pool, open(log, "a") as f:
        for res in pool.imap_unordered(_ext_job, jobs):
            print(json.dumps(res), flush=True)
            f.write(json.dumps(res) + "\n")
            f.flush()
            if res.get("status") == "sat":
                print(f"*** WITNESS FOUND: {res.get('witness_file')}", flush=True)


if __name__ == "__main__":
    main()

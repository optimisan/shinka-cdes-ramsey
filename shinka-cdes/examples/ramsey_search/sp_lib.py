"""
Helpers for evolved SUBPROBLEM GENERATORS (see gen_evaluate.py). Fixed harness code: not evolved.

A generator returns subproblem specs (plain dicts, see subproblem.Subproblem):
    {"n": n, "groups": [[(u,v), ...], ...], "fixed_edges": [...], "fixed_nonedges": [...],
     "clauses": [...], "clauses_kind": "symmetry"|"restriction", "label": "..."}
Every pair (u, v), u < v < n, must be in exactly one group or fixed. All pairs of a group share
one SAT variable. The harness solves each spec EXACTLY with SAT (conflict budget), so the
generator's job is only to choose WHERE to search: which pairs to fix, which to tie together.

Rough capacity of the SAT harness (CaDiCaL, measured): up to ~60 group variables when every
group is large (block layouts), or ~200-400 singleton groups when most pairs are fixed
(extensions / repairs). Larger specs usually run out of budget.
"""

from __future__ import annotations

import random
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import ramsey_kernel
from subproblem import Subproblem, degree_bounds  # noqa: F401  (re-exported for generators)

Pair = Tuple[int, int]


def _spec(sp: Subproblem) -> dict:
    return sp.to_dict()


# ----------------------------------------------------------------------------- symmetric layouts

def block_circulant(k: int, m: int, n: int, symmetry: bool = True) -> dict:
    """k blocks of m vertices, Z_m acting in every block; the first n of the k*m vertices kept.
    Groups: (block i, block j, difference d). Includes sound symmetry-breaking clauses."""
    return _spec(Subproblem.block_circulant(k, m, n, symmetry))


def cyclic_orbits(N: int, n: int, multipliers: Sequence[int] = (), label: str = "") -> dict:
    """Circulant graph on Z_N whose connection set is a union of orbits of {+-d} under
    multiplication by the given units mod N (a Cayley graph with extra symmetry; fewer variables
    than a plain circulant). Keeps the first n vertices."""
    from math import gcd
    mults = [x % N for x in multipliers if gcd(x, N) == 1]
    seen, orbits = set(), []
    for d in range(1, N // 2 + 1):
        if d in seen:
            continue
        orb, stack = set(), [d]
        while stack:
            x = stack.pop()
            y = min(x % N, (-x) % N)
            if y in orb or y == 0:
                continue
            orb.add(y)
            stack += [(y * u) % N for u in mults]
        seen |= orb
        orbits.append(orb)
    dist_group = {d: gi for gi, orb in enumerate(orbits) for d in orb}
    groups: List[List[Pair]] = [[] for _ in orbits]
    for v in range(n):
        for u in range(v):
            dd = (v - u) % N
            groups[dist_group[min(dd, N - dd)]].append((u, v))
    groups = [g for g in groups if g]
    return _spec(Subproblem(n, groups, label=label or f"cyc_N{N}_n{n}_x{'-'.join(map(str, mults)) or '1'}"))


# ----------------------------------------------------------------------------- around a known graph

def free_pairs(rows: Sequence[int], free: Iterable[Pair], label: str = "") -> dict:
    """Keep the graph `rows` except the given pairs, each of which becomes its own variable."""
    n = len(rows)
    free = {(min(u, v), max(u, v)) for u, v in free}
    edges, non = [], []
    for v in range(n):
        for u in range(v):
            if (u, v) in free:
                continue
            (edges if (rows[u] >> v) & 1 else non).append((u, v))
    return _spec(Subproblem(n, [[p] for p in sorted(free)], edges, non, label=label or f"free{len(free)}_n{n}",
                            hint=list(rows)))


def free_vertices(rows: Sequence[int], verts: Iterable[int], label: str = "") -> dict:
    """Keep the graph but re-solve every pair that touches one of `verts`."""
    n = len(rows)
    vs = set(verts)
    pairs = [(u, v) for v in range(n) for u in range(v) if u in vs or v in vs]
    return free_pairs(rows, pairs, label=label or f"freev{len(vs)}_n{n}")


def extend(rows: Sequence[int], drop: Iterable[int] = (), add: int = 1, label: str = "") -> dict:
    """Delete the vertices `drop` from a graph, then add `add` new vertices whose pairs are free.
    With a good graph on n0 vertices, add = len(drop) + 1 asks for a good graph on n0 + 1."""
    drop = set(drop)
    keep = [v for v in range(len(rows)) if v not in drop]
    base = induced(rows, keep)
    return _spec(Subproblem.extension(base, add, label=label or f"ext_n0{len(rows)}_d{len(drop)}_t{add}"))


def induced(rows: Sequence[int], keep: Sequence[int]) -> List[int]:
    pos = {v: i for i, v in enumerate(keep)}
    out = []
    for v in keep:
        x = 0
        for u, i in pos.items():
            if (rows[v] >> u) & 1:
                x |= 1 << i
        out.append(x)
    return out


def relabel(spec: dict, label: str) -> dict:
    return dict(spec, label=label)


# ----------------------------------------------------------------------------- graph utilities

def violations(rows: Sequence[int], r: int, s: int, max_sets: int = 200, seed: int = 0) -> List[List[int]]:
    """Up to max_sets violated vertex sets (K_r first, then independent s-sets)."""
    K = ramsey_kernel.load()
    g = K.graph(list(rows))
    return g.list_sets(r, False, max_sets, seed) + g.list_sets(s, True, max_sets, seed + 1)


def count_violations(rows: Sequence[int], r: int, s: int, cap: int = 100_000) -> int:
    K = ramsey_kernel.load()
    return sum(K.graph(list(rows)).count(r, s, cap))


def local_search(r: int, s: int, n: int, steps: int, seed: int = 0, start: Optional[Sequence[int]] = None,
                 density: Optional[float] = None) -> Tuple[List[int], int]:
    """Plain tabu local search with the compiled kernel; returns (best rows, violations).
    Use it to make near-miss graphs whose violations a SAT repair (free_vertices) can then fix."""
    K = ramsey_kernel.load()
    rng = random.Random(seed)
    if start is None:
        lo, hi = degree_bounds(r, s, n)
        p = density if density is not None else (lo + hi) / 2 / max(1, n - 1)
        rows = [0] * n
        for v in range(n):
            for u in range(v):
                if rng.random() < p:
                    rows[u] |= 1 << v
                    rows[v] |= 1 << u
    else:
        rows = list(start)
    g = K.graph(rows)
    best = sum(g.count(r, s, 5000))
    best_rows = g.rows()
    tabu: Dict[Pair, int] = {}
    for step in range(steps):
        kc = g.find_clique(r, rng.getrandbits(62))
        ic = g.find_independent(s, rng.getrandbits(62))
        if kc is None and ic is None:
            return g.rows(), 0
        is_k = kc is not None and (ic is None or rng.random() < 0.5)
        c = kc if is_k else ic
        pairs = [(c[a], c[b]) for a in range(len(c)) for b in range(a + 1, len(c))]
        counts = g.pair_counts(pairs, r, s, 200)
        choice, best_d = None, None
        for p, (ck, ci) in zip(pairs, counts):
            if tabu.get(p, -1) > step:
                continue
            d = (ci - ck) if is_k else (ck - ci)
            if best_d is None or d < best_d or (d == best_d and rng.random() < 0.5):
                choice, best_d = p, d
        choice = choice or rng.choice(pairs)
        g.flip(*choice)
        tabu[choice] = step + 5 + rng.randrange(10)
        if step % 200 == 199:
            e = sum(g.count(r, s, 5000))
            if e < best:
                best, best_rows = e, g.rows()
    e = sum(g.count(r, s, 5000))
    if e < best:
        best, best_rows = e, g.rows()
    return best_rows, best


def cover_vertices(sets: Sequence[Sequence[int]], limit: int, rng: Optional[random.Random] = None) -> List[int]:
    """Greedy small vertex set hitting the given violated sets (at most `limit` vertices)."""
    rng = rng or random.Random(0)
    left = [set(c) for c in sets]
    chosen: List[int] = []
    while left and len(chosen) < limit:
        freq: Dict[int, int] = {}
        for c in left:
            for v in c:
                freq[v] = freq.get(v, 0) + 1
        top = max(freq.values())
        v = rng.choice([x for x, f in freq.items() if f == top])
        chosen.append(v)
        left = [c for c in left if v not in c]
    return chosen

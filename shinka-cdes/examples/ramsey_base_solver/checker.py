"""
Exact checkers of the base solver (fixed, not evolved). A graph is (r, s)-good if it has no
K_r and no independent set of size s; a good graph on n vertices proves R(r, s) > n.

Fast checker, circulants (vertex-transitive): every K_r and every independent s-set can be
moved onto vertex 0, so
    no K_r      <=> N(0) has no K_(r-1)
    alpha <= s-1 <=> the residual V - N[0] has no independent (s-1)-set.

Slow checker, any graph: the whole-graph search is split into independent ROOTED subproblems.
An independent s-set is charged to its last vertex u in a fixed order; its other s-1 vertices
are non-neighbours of u that come earlier. With certified vertices (an induced copy of a graph
already known to be good) placed first, only uncertified roots are needed. Without them the
order is the greedy colouring order of the complement, and roots whose colour is below s are
skipped (BBMC's root step). Subproblems run in a process pool.

Every answer is exact; a search that hits its node limit is reported as "unknown" and the
scorers treat it as a failure.
"""

from __future__ import annotations

import math
import os
from multiprocessing import Pool
from typing import Dict, List, Optional, Sequence

import base_kernel as bk

DEFAULT_LIMIT = 20_000_000_000   # search nodes (~1 h); per call


def normalise_S(p: int, S: Sequence[int]) -> List[int]:
    out = set()
    for d in S:
        d = int(d) % p
        if d:
            out.add(min(d, p - d))
    return sorted(out)


# ------------------------------------------------------------------ fast checker (circulants)

def check_circulant(p: int, S: Sequence[int], r: int, s: int, limit: int = DEFAULT_LIMIT,
                    exact_alpha: bool = True, count_cap: int = 100_000,
                    extra_limit: int = 100_000_000) -> Dict:
    """Exact check of the circulant C_p(S) for the cell (r, s).

    `limit` bounds the searches that decide validity. `extra_limit` bounds each search done
    only for partial credit (the exact alpha of an invalid graph, and the count of its
    alpha-sets); when one hits it, alpha is reported as a lower bound (alpha_exact False).

    Returns a dict: valid (True / False / None = unknown), degree, k_r (number of K_r through
    vertex 0, capped), alpha (independence number when known, else a lower bound with
    alpha_exact False), alpha_sets (independent alpha-sets through vertex 0, capped), and the
    search node counts."""
    K = bk.load()
    S = normalise_S(p, S)
    g = K.circulant(p, S)
    out: Dict = dict(p=p, r=r, s=s, S=S, degree=g.degree(0), nodes=0)
    kr = g.count_cliques(r - 1, subset=g.nbrs(0), cap=10 ** 6, limit=limit)
    out["k_r"] = kr.count
    out["nodes"] += kr.nodes
    if not kr.exact:
        out.update(valid=None, reason="K_r count hit the node limit")
        return out
    if kr.count:
        out.update(valid=False, reason=f"{kr.count} K_{r} through vertex 0")
        return out
    res = g.non_nbrs(0)
    out["residual"] = bin(res).count("1")
    d = g.find_independent(s - 1, subset=res, limit=limit)
    out["nodes"] += d.nodes
    if d.status == "none":
        out.update(valid=True, alpha_bound=s - 1, reason="no K_r, alpha <= s-1")
        if exact_alpha:   # walk down: alpha_res < t is proven; find the largest t' < t that exists
            t = s - 2
            while t >= 1:
                lo = g.find_independent(t, subset=res, limit=limit)
                out["nodes"] += lo.nodes
                if lo.status == "found":
                    out.update(alpha=t + 1, alpha_exact=True)
                    break
                if lo.status == "limit":
                    break
                out["alpha_bound"] = t
                t -= 1
            else:
                out.update(alpha=1, alpha_exact=True)    # empty residual: complete graph
        return out
    if d.status == "limit":
        out.update(valid=None, reason=f"alpha search hit the node limit ({limit})")
        return out
    # alpha >= s: find it exactly (each step proves or finds one size more)
    out.update(valid=False, witness=[0] + d.verts)
    a = s - 1                       # residual has an independent a-set
    exact = True
    while True:
        nxt = g.find_independent(a + 1, subset=res, limit=extra_limit)
        out["nodes"] += nxt.nodes
        if nxt.status == "found":
            a += 1
            continue
        exact = nxt.status == "none"
        break
    out.update(alpha=a + 1, alpha_exact=exact, reason=f"alpha {'=' if exact else '>='} {a + 1} >= s")
    if exact:
        c = g.count_independent(a, subset=res, cap=count_cap, limit=extra_limit)
        out["nodes"] += c.nodes
        out.update(alpha_sets=c.count, alpha_sets_exact=c.exact and c.count < count_cap)
    return out


def level1_value(chk: Dict, count_cap: int = 100_000, scoring: str = "v1") -> float:
    """Score of one circulant for its cell (r, s), in [0, 1].
       1.0                         valid (no K_r, alpha <= s - 1), proven
       no K_r but alpha >= s, with f in [0.5, 1] falling with the number of independent
       alpha-sets through vertex 0:
         v1: 0.5 * 0.5^(alpha - s) * f       (halves per extra unit of alpha)
         v2: 0.5 * f / (1 + (alpha - s))     (same at alpha = s, s + 1; gentler beyond, so
                                              progress from a far-off graph stays visible)
       0.1 / (1 + log2(1 + #K_r))  has K_r
       0                           unknown (a search hit its node limit)"""
    v = chk.get("valid")
    if v is True:
        return 1.0
    if v is None:
        return 0.0
    if chk.get("k_r"):
        return 0.1 / (1 + math.log2(1 + chk["k_r"]))
    alpha = chk.get("alpha", chk["s"])
    c = chk.get("alpha_sets", count_cap) if chk.get("alpha_exact") else count_cap
    f = 1.0 - 0.5 * math.log1p(c) / math.log1p(count_cap)
    excess = max(0, alpha - chk["s"])
    if scoring == "v2":
        return 0.5 * f / (1 + excess)
    if scoring != "v1":
        raise ValueError(f"unknown scoring {scoring!r}")
    return 0.5 * 0.5 ** excess * f


# ------------------------------------------------------------------ slow checker (any graph)

_W: Dict = {}
SPLIT_SIZE = 140      # rooted subproblems with more candidates than this are split again


def _init_worker(rows):
    _W["g"] = bk.load().graph(rows)


def _rooted_job(args):
    prefix, cand, t, limit = args
    g = _W["g"]
    res = g.find_independent(t, subset=cand, limit=limit)
    return prefix, res.status, (list(prefix) + res.verts if res.verts else None), res.nodes


def _rooted_count_job(args):
    prefix, cand, t, cap, limit = args
    c = _W["g"].count_independent(t, subset=cand, cap=cap, limit=limit)
    return prefix, c.count, c.exact, c.nodes


def _pc(x: int) -> int:
    return bin(x).count("1")


def _colour_split(g: "bk.Graph", prefix: tuple, cand: int, t: int) -> List[tuple]:
    """BBMC root step on one job: every independent t-set inside cand is charged to its last
    vertex u in the colour order of the complement; u's colour must be >= t."""
    verts = bk.bits(cand)
    col = g.order_colours(verts, complement=True)
    out, before = [], 0
    for c, _, u in sorted(zip(col, range(len(verts)), verts)):
        if c >= t:
            sub = g.non_nbrs(u) & before
            if _pc(sub) >= t - 1:
                out.append((prefix + (u,), sub, t - 1))
        before |= 1 << u
    return out


def rooted_subproblems(g: "bk.Graph", s: int, certified: Sequence[int] = (),
                       certified_alpha: Optional[int] = None,
                       split_size: int = SPLIT_SIZE) -> List[tuple]:
    """Jobs (prefix, candidate set, t) that partition the independent s-sets of g: each set is
    prefix + an independent t-set inside the candidate set, for exactly one job.

    certified: vertices whose induced subgraph is known to have no independent s-set (and, if
    certified_alpha is given, none larger than certified_alpha). Then every independent s-set
    contains q = s - certified_alpha uncertified vertices (q = 1 without the bound); it is
    charged to its last q uncertified vertices."""
    n = g.n
    cert = set(certified)
    jobs: List[tuple] = []
    if cert:
        unc = [v for v in range(n) if v not in cert]
        cmask = sum(1 << v for v in cert)
        q = 1 if certified_alpha is None else max(1, s - certified_alpha)
        if q > len(unc):
            return []
        pos = {v: i for i, v in enumerate(unc)}

        def rec(chosen: tuple, common: int):
            # chosen: uncertified vertices, decreasing order; the next one must come earlier
            if len(chosen) == q:
                first = chosen[-1]
                earlier = sum(1 << v for v in unc[:pos[first]])
                cand = common & (cmask | earlier)
                if _pc(cand) >= s - q:
                    jobs.append((tuple(sorted(chosen)), cand, s - q))
                return
            lo = pos[chosen[-1]] if chosen else len(unc)
            for i in range(lo - 1, -1, -1):
                u = unc[i]
                if chosen and not (common >> u) & 1:
                    continue
                rec(chosen + (u,), (common if chosen else g.full) & g.non_nbrs(u))

        rec((), g.full)
    else:
        jobs = _colour_split(g, (), g.full, s)
    # split big jobs again (each split is a partition, so the whole list still is)
    out, stack = [], list(jobs)
    while stack:
        pre, cand, t = stack.pop()
        if _pc(cand) > split_size and t >= 3:
            stack.extend(_colour_split(g, pre, cand, t))
        else:
            out.append((pre, cand, t))
    return out


def _run_jobs(rows, fn, args, workers):
    if workers <= 1 or len(args) <= 2:
        _init_worker(list(rows))
        return None, map(fn, args)
    pool = Pool(workers, initializer=_init_worker, initargs=(list(rows),))
    return pool, pool.imap_unordered(fn, args, chunksize=1)


def check_graph(rows: Sequence[int], r: int, s: int, certified: Sequence[int] = (),
                certified_alpha: Optional[int] = None, workers: int = 0,
                limit: int = DEFAULT_LIMIT) -> Dict:
    """Exact check of any graph for (r, s). `certified`: vertices whose induced subgraph is
    already known to be (r, s)-good, with independence number at most `certified_alpha` if
    given (the caller must have proven both). Returns dict with valid (True / False / None),
    k_r (capped count of K_r), witness (a bad set, if any), nodes and subproblems."""
    K = bk.load()
    g = K.graph(list(rows))
    n = g.n
    out: Dict = dict(n=n, r=r, s=s, certified=len(set(certified)), nodes=0)
    kr = g.count_cliques(r, cap=10 ** 6, limit=limit)
    out["k_r"] = kr.count
    out["nodes"] += kr.nodes
    if not kr.exact:
        out.update(valid=None, reason="K_r count hit the node limit")
        return out
    if kr.count:
        w = g.find_clique(r, limit=limit)
        out.update(valid=False, witness=w.verts, reason=f"{kr.count} K_{r}")
        return out
    jobs = rooted_subproblems(g, s, certified, certified_alpha)
    out["subproblems"] = len(jobs)
    workers = workers or min(8, os.cpu_count() or 1)
    status = True
    pool, it = _run_jobs(rows, _rooted_job, [(pre, cand, t, limit) for pre, cand, t in jobs], workers)
    try:
        for _, st, wit, nodes in it:
            out["nodes"] += nodes
            if st == "found":
                out.update(valid=False, witness=sorted(wit), reason=f"independent {s}-set")
                status = False
                break
            if st == "limit":
                status = None
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    if status is True:
        out.update(valid=True, reason=f"no K_{r}, alpha <= {s - 1}")
    elif status is None:
        out.update(valid=None, reason="a rooted subproblem hit the node limit")
    return out


def count_violations(rows: Sequence[int], r: int, s: int, certified: Sequence[int] = (),
                     certified_alpha: Optional[int] = None, cap: int = 100_000, workers: int = 0,
                     limit: int = 2_000_000_000) -> Dict:
    """#K_r + #independent s-sets (each capped; exact False if a cap or limit was hit)."""
    K = bk.load()
    g = K.graph(list(rows))
    kr = g.count_cliques(r, cap=cap, limit=limit)
    jobs = rooted_subproblems(g, s, certified, certified_alpha)
    workers = workers or min(8, os.cpu_count() or 1)
    pool, it = _run_jobs(rows, _rooted_count_job, [(pre, cand, t, cap, limit) for pre, cand, t in jobs],
                         workers)
    total, exact = 0, kr.exact and kr.count < cap
    try:
        for _, c, ex, _ in it:
            total += c
            exact = exact and ex and c < cap
            if total >= cap:
                exact = False
                break
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    return dict(k_r=kr.count, i_s=min(total, cap), exact=exact,
                violations=kr.count + min(total, cap))


def circulant_rows(p: int, S: Sequence[int]) -> List[int]:
    return list(bk.load().circulant(p, normalise_S(p, S)).rows)


def induced_rows(rows: Sequence[int], keep: Sequence[int]) -> List[int]:
    """Induced subgraph on `keep`, relabelled 0..len(keep)-1 in that order."""
    pos = {v: i for i, v in enumerate(keep)}
    out = []
    for v in keep:
        x, row = 0, rows[v]
        for u in bk.bits(row):
            if u in pos:
                x |= 1 << pos[u]
        out.append(x)
    return out

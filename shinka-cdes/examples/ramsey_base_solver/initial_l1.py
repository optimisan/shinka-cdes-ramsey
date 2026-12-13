# EVOLVE-BLOCK-START
"""Seed Level 1 program: choose the connection set S of a circulant C_p(S) for the Ramsey cell
(r, s): no K_r, and no independent set of size s. The fixed base solver checks the answer
exactly; this code only decides WHICH distances to use.

This seed follows the outline of Yu's R(4,20) >= 252 construction and nothing more:
  1. pools = unions of two cyclotomic classes (for each useful k);
  2. a restricted K_r-free process: add random pool distances while vertex 0 stays in no K_r;
  3. simulated annealing inside the pool that maximises |S| (the degree) under the same rule;
  4. every K_r-free maximal set is screened with the exact residual search (independent
     (s-1)-set among the non-neighbours of 0, small node limit); the best is reported.
It ranks candidates by (alpha, number of independent alpha-sets) when the screen fails.
"""

import itertools
import math
import random


def _process(ctx, pool, rng, start=()):
    """Restricted K_r-free process: random order, add a distance whenever it keeps K_r away."""
    S = list(start)
    order = [d for d in pool if d not in S]
    rng.shuffle(order)
    for d in order:
        if ctx.kr_count(S + [d]) == 0:
            S.append(d)
    return S


def _anneal(ctx, pool, S, rng, steps, temp0=1.0):
    """Maximise |S| inside the pool keeping K_r-free: remove one or two, re-add greedily."""
    best = list(S)
    cur = list(S)
    for i in range(steps):
        if ctx.time_left() < 2:
            break
        temp = temp0 * (1 - i / steps) + 0.05
        nxt = list(cur)
        for _ in range(rng.choice((1, 1, 2))):
            if nxt:
                nxt.remove(rng.choice(nxt))
        nxt = _process(ctx, pool, rng, nxt)
        delta = len(nxt) - len(cur)
        if delta >= 0 or rng.random() < math.exp(delta / temp):
            cur = nxt
            if len(cur) > len(best):
                best = list(cur)
    return best


def _quality(ctx, S, limit, cap=10 ** 5):
    """(alpha estimate, count of independent s-sets through 0) for ranking: lower is better."""
    s = ctx.s
    res = ctx.residual_search(S, s - 1, limit=limit)
    if res.status == "none":
        return (s - 1, 0)
    if res.status == "limit":
        return (s, 10 ** 9)
    c = ctx.residual_count(S, s - 1, cap=cap, limit=limit)
    if c.exact and c.count < cap:
        return (s, c.count)
    # many sets: a lower bound on alpha from a node-limited maximum search
    g = ctx.graph(S)
    m = g.independence_number(subset=g.non_nbrs(0), lb=s, limit=limit)
    return (1 + max(s - 1, m.size), cap)


def choose_connection_set(ctx):
    rng = random.Random(ctx.seed)
    p = ctx.p
    half = (p - 1) // 2                         # number of distinct distances
    pools, seen = [], set()
    for k in ctx.ks:
        b = ctx.base(k)
        for i, j in itertools.combinations(range(len(b.classes)), 2):
            pool = b.classes[i] + b.classes[j]
            key = frozenset(pool)
            # at most half of all distances (bigger pools drift to near-bipartite graphs)
            if len(pool) >= 8 and 2 * len(pool) <= half and key not in seen:
                seen.add(key)                   # different k can give the same classes
                pools.append((k, i, j, pool))
    if not pools:                               # no small class pairs: single classes, then everything
        for k in ctx.ks:
            for i, cl in enumerate(ctx.base(k).classes):
                if len(cl) >= 8 and 2 * len(cl) <= half and frozenset(cl) not in seen:
                    seen.add(frozenset(cl))
                    pools.append((k, i, i, list(cl)))
    if not pools:
        pools = [(1, 0, 0, list(range(1, half + 1)))]
    rng.shuffle(pools)
    pools.sort(key=lambda x: -len(x[3]))        # larger classes first (stable: random within a size)
    pools = pools[:40]

    # rank pools by the largest K_r-free set the process finds in a few tries
    ranked = []
    for k, i, j, pool in pools:
        if ctx.time_left() < ctx.budget * 0.7:
            break
        best = max((_process(ctx, pool, rng) for _ in range(5)), key=len)
        ranked.append((len(best), k, i, j, pool, best))
    ranked.sort(key=lambda x: -x[0])
    ctx.log(pools=len(ranked), best_pool_size=ranked[0][0] if ranked else 0)

    best_S, best_q = None, None
    tried = 0
    while ctx.time_left() > 3 and ranked:
        for size, k, i, j, pool, S0 in ranked[:5]:
            if ctx.time_left() < 3:
                break
            S = _anneal(ctx, pool, S0, rng, steps=200)
            tried += 1
            q = _quality(ctx, S, limit=5_000_000)
            if best_q is None or q < best_q:
                best_S, best_q = sorted(S), q
                ctx.report(best_S)
                ctx.log(best_k=k, best_pool=f"{i}+{j}", best_size=len(S), best_alpha=q[0], best_count=q[1])
                if q[0] <= ctx.s - 1:
                    ctx.log(candidates=tried)
                    return best_S
    ctx.log(candidates=tried)
    return best_S or []
# EVOLVE-BLOCK-END

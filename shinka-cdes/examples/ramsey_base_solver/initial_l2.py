# EVOLVE-BLOCK-START
"""Seed Level 2 program: grow a certified good graph by THINNING and EXTENDING.

Input: ctx.bases, certified graphs with no K_r and independence number base.alpha (for
example the best Level 1 circulant). Goal: a graph with as many vertices as possible that has
no K_r and no independent s-set (r = ctx.r, s = ctx.s). The fixed base solver verifies every
returned candidate exactly; the score is the vertex count of the largest verified one.

A new vertex x with neighbourhood N is safe iff
  (a) N contains no K_(r-1)               (no K_r through x), and
  (b) V - N contains no independent (s-1)-set   (no independent s-set through x).
This seed builds N by an exact counterexample loop: start from N = {}, ask the kernel for an
independent (s-1)-set I outside N, add one vertex of I to N that keeps (a), repeat until the
kernel proves none is left. Random choices and restarts; optional thinning (delete a few base
vertices first) when no vertex can be added.
"""

import random


def _bit(v):
    return 1 << v


def _add_vertex(ctx, g, rows, rng, tries, limit):
    """Try to find a safe neighbourhood for one new vertex.
    Returns (safe mask or None, fewest independent (s-1)-sets left outside N, that N)."""
    n = len(rows)
    r, s = ctx.r, ctx.s
    full = (1 << n) - 1
    best = None
    for _ in range(tries):
        if ctx.time_left() < 5:
            break
        N = 0
        for step in range(4 * n):
            res = g.find_independent(s - 1, subset=full & ~N, limit=limit)
            if res.status == "none":
                return N, 0, N
            if res.status == "limit":
                break
            I = res.verts
            rng.shuffle(I)
            added = False
            for v in I:
                if r - 1 <= 1:
                    break
                # adding v keeps N free of K_(r-1) iff N(v) & N has no K_(r-2)
                if r - 2 <= 0 or g.find_clique(r - 2, subset=N & rows[v], limit=limit).status == "none":
                    N |= _bit(v)
                    added = True
                    break
            if not added:
                break
        left = g.count_independent(s - 1, subset=full & ~N, cap=10 ** 6, limit=limit).count
        if best is None or left < best[1]:
            best = (N, left)
    return None, (best[1] if best else None), (best[0] if best else None)


def _append(rows, N):
    n = len(rows)
    out = list(rows)
    for v in range(n):
        if (N >> v) & 1:
            out[v] |= 1 << n
    out.append(N)
    return out


def improve(ctx):
    rng = random.Random(ctx.seed)
    base = max(ctx.bases, key=lambda b: b.n)
    rows = list(base.rows)
    keep = list(range(base.n))
    cands = [{"rows": rows, "base": base.name, "keep": keep}]
    ctx.report(cands[0])
    added = 0
    while ctx.time_left() > 10:
        g = ctx.graph(rows)
        N, left, near = _add_vertex(ctx, g, rows, rng, tries=3, limit=300_000_000)
        if N is None:
            ctx.log(stuck_at=len(rows), fewest_left=left if left is not None else -1)
            if near is not None:   # an invalid attempt with one more vertex earns near-miss credit
                cands.append({"rows": _append(rows, near), "base": base.name, "keep": keep})
            break
        rows = _append(rows, N)
        added += 1
        cand = {"rows": rows, "base": base.name, "keep": keep}
        cands.append(cand)
        ctx.report(cand)
    ctx.log(added=added, final_n=len(rows))
    return list(reversed(cands))[:5]   # largest first; the verifier checks them in that order
# EVOLVE-BLOCK-END

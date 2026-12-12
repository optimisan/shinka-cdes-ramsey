# EVOLVE-BLOCK-START
"""Seed SUBPROBLEM GENERATOR for Ramsey (r, s; n) graphs (evolution + SAT).

generate(ctx) does not search for a graph itself. It returns up to ctx.max_subproblems
subproblem specs, and the fixed harness solves each one EXACTLY with a SAT solver
(conflict budget ctx.conflicts each). A spec fixes some vertex pairs and ties the others into
groups (one SAT variable per group). The answer for each spec is a verified graph, a proof that
the spec contains none (stored, never worth proposing again), or "budget" with the fewest
violations among SAT's graphs (best_violations; a hinted spec also reports its hint as
start_violations). The best graphs reach later calls through ctx.near_misses. A near miss earns
credit only if it beats the best one in ctx.near_misses.

generate() can also ask for exact answers while it runs: ctx.solve(spec) / ctx.solve_many(specs)
return the results at once, from a conflict pool per rung (ctx.solve_left()). Those results
count for the score exactly like returned specs.

This seed mixes four kinds of spec:
  1. EXTEND a smaller good graph (ctx.seeds): delete d vertices, add d + 1 free ones;
  2. WINDOW REPAIRS through ctx.solve_many: free a small set of vertices (about 220 free pairs,
     which SAT decides) that touches every violation of the best near miss; after each batch
     of UNSAT answers, try new windows, and refresh the near miss by local search now and then;
  3. REPAIR a near miss as a returned spec (a larger window: may run out of budget);
  4. SYMMETRIC block-circulant layouts not yet decided (ctx.tried).
"""

import random

import sp_lib


def _extension_specs(ctx, rng, k):
    """Delete d random vertices of the largest seed, add d + 1. Free pairs ~ (d+1)(n0-d)."""
    out = []
    if not ctx.seeds:
        return out
    g = ctx.seeds[0]
    n0 = len(g)
    if n0 + 1 != ctx.n:      # only one-vertex steps
        return out
    for i in range(k):
        d = 4 + i % 3        # 4..6 deleted vertices: roughly 150-250 free pairs
        drop = rng.sample(range(n0), min(d, n0 - 1))
        out.append(sp_lib.extend(g, drop, len(drop) + 1, label=f"ext_d{len(drop)}_{i}"))
    return out


def _near_miss(ctx, rng, reserve):
    """Local search (compiled kernel) for most of the CPU budget: the fewer violations, the
    fewer vertices a SAT repair has to free."""
    rows, v = sp_lib.local_search(ctx.r, ctx.s, ctx.n, steps=2000, seed=rng.getrandbits(32))
    while v > 0 and ctx.time_left() > reserve:
        rows2, v2 = sp_lib.local_search(ctx.r, ctx.s, ctx.n, steps=2000, seed=rng.getrandbits(32), start=rows)
        if v2 <= v:
            rows, v = rows2, v2
    return rows, v


def _repair_specs(ctx, rng, k, max_free=10):
    """Free a set of vertices that touches EVERY violation of a near miss (a violation left among
    fixed pairs would make the spec empty), plus random extra vertices up to max_free."""
    out = []
    pool = list(ctx.near_misses)
    if ctx.time_left() > 8:
        pool.append(_near_miss(ctx, rng, reserve=3))
    for i, (rows, v) in enumerate(sorted(pool, key=lambda x: x[1])[:k]):
        sets = sp_lib.violations(rows, ctx.r, ctx.s, max_sets=500, seed=i)
        verts = sp_lib.cover_vertices(sets, limit=max_free + 1, rng=rng)
        if len(verts) > max_free or len(sets) >= 1000:  # cannot cover them all: skip
            continue
        while len(verts) < max_free:
            x = rng.randrange(ctx.n)
            if x not in verts:
                verts.append(x)
        out.append(sp_lib.free_vertices(rows, verts, label=f"repair_v{v}_{i}"))
    return out


def _layout_specs(ctx, k):
    done = {t["label"] for t in ctx.tried}
    cands = []
    for N in range(ctx.n, min(64, ctx.n + 6) + 1):
        for b in range(1, 9):
            if N % b == 0 and N // b >= 3:
                m = N // b
                nvars = b * (m // 2) + b * (b - 1) // 2 * m
                cands.append((nvars, b, m))
    out = []
    for nvars, b, m in sorted(cands):
        label = f"bc_k{b}_m{m}_N{b * m}_n{ctx.n}"
        if label in done or nvars > 90:
            continue
        out.append(sp_lib.block_circulant(b, m, ctx.n))
        if len(out) >= k:
            break
    return out


def _groups(n, w):
    """Free pairs when w vertices are freed in an n-vertex graph."""
    return w * (n - w) + w * (w - 1) // 2


def _window_repairs(ctx, rng, rows, v, max_groups=220, batch=4, per_spec=200_000):
    """Many small exact repairs of one near miss through ctx.solve_many. A window must touch
    every violation (else the spec is empty at once). Returns (witness rows or None, stats)."""
    stats = dict(windows=0, unsat=0, budget=0, refreshes=0)
    w_max = max(w for w in range(1, ctx.n) if _groups(ctx.n, w) <= max_groups)
    seen = set()
    misses = stall = 0
    while ctx.solve_left() >= batch * 1000 and ctx.time_left() > 5:
        sets = sp_lib.violations(rows, ctx.r, ctx.s, max_sets=500, seed=rng.getrandbits(16))
        specs = []
        for _ in range(batch * 3):
            cover = sp_lib.cover_vertices(sets, limit=w_max + 1, rng=rng)
            if len(cover) > w_max:
                break
            verts = set(cover)
            while len(verts) < w_max:
                verts.add(rng.randrange(ctx.n))
            key = tuple(sorted(verts))
            if key in seen:
                continue
            seen.add(key)
            specs.append(sp_lib.free_vertices(rows, key, label=f"win_v{v}_w{len(key)}"))
            if len(specs) == batch:
                break
        if not specs or misses >= 3:
            # no new window covers the violations, or repeated failures: refresh by local search;
            # give up after 20 refreshes in a row that do not lower the violations
            rows2, v2 = sp_lib.local_search(ctx.r, ctx.s, ctx.n, steps=5000, seed=rng.getrandbits(32), start=rows)
            stats["refreshes"] += 1
            misses = 0
            stall = stall + 1 if v2 >= v else 0
            if v2 <= v:
                rows, v = rows2, v2
            if stall >= 20:
                break
            if not specs:
                continue
        results = ctx.solve_many(specs, conflicts=per_spec)
        stats["windows"] += len(results)
        for res in results:
            if res["status"] == "sat":
                return res["graph"], stats
            if res["status"] in stats:
                stats[res["status"]] += 1
        if all(res["status"] != "budget" for res in results):
            misses += 1
        if any(res["status"] == "skipped" for res in results):
            break
    return None, stats


def generate(ctx):
    rng = random.Random(ctx.seed)
    k = ctx.max_subproblems
    specs = []
    specs += _extension_specs(ctx, rng, k // 2)
    if ctx.solve_left() > 0 and ctx.time_left() > 20:
        pool = list(ctx.near_misses)
        pool.append(_near_miss(ctx, rng, reserve=ctx.time_left() / 2))
        rows, v = min(pool, key=lambda x: x[1])
        found, stats = _window_repairs(ctx, rng, rows, v)
        ctx.log(start_violations=v, **stats)   # windows that fail leave CPU for the returned specs
        if found is not None:   # a verified witness is already scored; nothing more to return
            return specs[:k]
    specs += _repair_specs(ctx, rng, max(1, (k - len(specs)) // 2))
    specs += _layout_specs(ctx, k - len(specs))
    ctx.log(extensions=sum(s["label"].startswith("ext") for s in specs),
            repairs=sum(s["label"].startswith("repair") for s in specs))
    return specs[:k]
# EVOLVE-BLOCK-END

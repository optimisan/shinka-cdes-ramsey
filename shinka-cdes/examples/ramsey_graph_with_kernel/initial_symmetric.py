# EVOLVE-BLOCK-START
"""Seed SEARCH ALGORITHM for Ramsey (r, s; n) graphs, symmetric (block-circulant) variant.

For free instances with the compiled kernel it adds a phase between the circulant phase and
the local search: simulated annealing over BLOCK-CIRCULANT graphs (k blocks of size m, the
cyclic group Z_m acting inside every block) on N >= n vertices, deleting N - n vertices
afterwards (an induced subgraph of a good graph is good). Symmetry cuts the search space from
C(n,2) bits to about k*m/2 + C(k,2)*m bits and reduces each check to k representative
vertices. The best symmetric graph then seeds the unrestricted local search.

The rest is the kernel-accelerated seed (initial_kernel.py).


Identical algorithm to initial.py; only the counting primitives are routed through
ctx.kernel (compiled C) when it is available, falling back to pure Python otherwise.
Used to measure what the kernel alone buys.


The evolved object is a solver, not a graph. solve(task, ctx) is called on many
instances (different r, s, n, seeds, and sometimes a fixed induced prefix that must
be extended) under a CPU budget, and is scored on how many it solves and how fast.

SAT view: every r-subset of vertices is a clause "not all pairs are edges", every
s-subset is a clause "not all pairs are non-edges". A violation = a falsified clause.
This seed is a WalkSAT/min-conflicts style local search with tabu, adaptive clause
weights and restarts, preceded (for free instances) by a circulant phase that
searches distance sets using vertex transitivity.

Everything here may be rewritten: initialisation, move selection, incremental
counting, weighting, restarts, structure restrictions (circulant / block-circulant),
exact sub-solvers for the free vertices, portfolio scheduling of the budget, etc.
"""

import math
import random


# ----------------------------------------------------------------- bitset helpers

def _count(adj, cand, k, cap):
    """# k-cliques inside mask cand (capped)."""
    if k == 0:
        return 1
    if cand.bit_count() < k:
        return 0
    if k == 1:
        return cand.bit_count()
    total = 0
    c = cand
    while c:
        low = c & -c
        v = low.bit_length() - 1
        c ^= low
        nxt = c & adj[v]
        if nxt.bit_count() >= k - 1:
            total += _count(adj, nxt, k - 1, cap - total)
            if total >= cap:
                return cap
    return total


def _find(adj, cand, k, order):
    """Return one k-clique (list of vertices) inside mask cand, exploring in `order`, or None."""
    if k == 0:
        return []
    for v in order:
        if (cand >> v) & 1:
            nxt = cand & adj[v]
            cand &= ~(1 << v)
            if nxt.bit_count() >= k - 1:
                sub = _find(adj, nxt, k - 1, order)
                if sub is not None:
                    sub.append(v)
                    return sub
    return None


def _circ(n, dists):
    row0 = 0
    for d in dists:
        row0 |= (1 << d) | (1 << (n - d))
    full = (1 << n) - 1
    return [((row0 << u) | (row0 >> (n - u))) & full for u in range(n)]


def _comp(adj, n):
    full = (1 << n) - 1
    return [(~adj[u]) & full & ~(1 << u) for u in range(n)]


def _balanced_density(n, r, s):
    """Edge probability p equalising expected #K_r and #I_s in G(n,p) (rough start density)."""
    lo, hi = 0.01, 0.99
    cr, cs = math.comb(r, 2), math.comb(s, 2)
    lr, ls = math.log(math.comb(n, r)), math.log(math.comb(n, s))
    for _ in range(40):
        p = (lo + hi) / 2
        if lr + cr * math.log(p) > ls + cs * math.log(1 - p):
            hi = p
        else:
            lo = p
    return (lo + hi) / 2


# ----------------------------------------------------------------- phase 1: circulant

def _circulant_energy(n, r, s, dset):
    adj = _circ(n, dset)
    k = _count(adj, adj[0], r - 1, 50)
    cadj = _comp(adj, n)
    i = _count(cadj, cadj[0], s - 1, 50)
    return k + i


def _cenergy(ctx, n, r, s, dset):
    if ctx.kernel is not None:
        return ctx.kernel.circulant_energy(n, dset, r, s, 50)
    return _circulant_energy(n, r, s, dset)


def _circulant_phase(task, ctx, rng, budget):
    n, r, s = task.n, task.r, task.s
    m = n // 2
    stop = ctx.elapsed() + budget
    p = _balanced_density(n, r, s)
    tries = 0
    while ctx.elapsed() < stop:
        tries += 1
        dset = {d for d in range(1, m + 1) if rng.random() < p}
        e = _cenergy(ctx, n, r, s, dset)
        tabu = {}
        it = 0
        while e > 0 and ctx.elapsed() < stop and it < 40 * m:
            it += 1
            best, best_e = None, None
            for d in range(1, m + 1):
                if tabu.get(d, -1) > it:
                    continue
                e2 = _cenergy(ctx, n, r, s, dset ^ {d})
                if best_e is None or e2 < best_e or (e2 == best_e and rng.random() < 0.5):
                    best, best_e = d, e2
            if best is None:
                break
            dset ^= {best}
            e = best_e
            tabu[best] = it + 2 + rng.randrange(3)
        if e == 0:
            ctx.log(circulant_tries=tries, circulant_hit=True)
            return _circ(n, dset)
    ctx.log(circulant_tries=tries, circulant_hit=False)
    return None


# ----------------------------------------------------------------- phase 2: min-conflicts

def _local_search(task, ctx, rng, budget):
    n, r, s, m, base = task.n, task.r, task.s, task.m, task.base
    full = (1 << n) - 1
    stop = ctx.elapsed() + budget
    p = _balanced_density(n, r, s)
    order = list(range(n))
    best_adj, best_e = None, None
    restarts = steps = 0
    w_r, w_s = 1.0, 1.0

    while ctx.elapsed() < stop:
        restarts += 1
        adj = list(base) + [0] * (n - m)
        for u in range(n):
            for v in range(max(u + 1, m), n):
                if rng.random() < p:
                    adj[u] |= 1 << v
                    adj[v] |= 1 << u
        comp = _comp(adj, n)
        tabu = {}
        stall = 0
        local_best = None
        while ctx.elapsed() < stop:
            steps += 1
            rng.shuffle(order)
            kc = _find(adj, full, r, order)
            ic = _find(comp, full, s, order)
            if kc is None and ic is None:
                ctx.report(adj)
                ctx.log(restarts=restarts, steps=steps, solved_by="local_search")
                return adj
            # choose which falsified clause to repair
            if kc is not None and (ic is None or rng.random() < w_r / (w_r + w_s)):
                clause, is_k = kc, True
            else:
                clause, is_k = ic, False
            pairs = [(clause[a], clause[b]) for a in range(len(clause)) for b in range(a + 1, len(clause))
                     if max(clause[a], clause[b]) >= m]
            if not pairs:  # clause lies inside the fixed prefix: instance is infeasible as given
                ctx.log(note="violation inside fixed prefix")
                return None
            best_pair, best_d = None, None
            for (u, v) in pairs:
                if tabu.get((u, v), -1) > steps and rng.random() > 0.05:
                    continue
                if is_k:   # remove edge uv: kills K_r through uv, may create I_s through uv
                    d = -w_r * _count(adj, adj[u] & adj[v], r - 2, 200) \
                        + w_s * _count(comp, comp[u] & comp[v] & ~(1 << u) & ~(1 << v), s - 2, 200)
                else:      # add edge uv
                    d = w_r * _count(adj, adj[u] & adj[v], r - 2, 200) \
                        - w_s * _count(comp, comp[u] & comp[v], s - 2, 200)
                if best_d is None or d < best_d or (d == best_d and rng.random() < 0.5):
                    best_pair, best_d = (u, v), d
            if best_pair is None or rng.random() < 0.02:
                best_pair = rng.choice(pairs)
            u, v = best_pair
            adj[u] ^= 1 << v
            adj[v] ^= 1 << u
            comp[u] ^= 1 << v
            comp[v] ^= 1 << u
            tabu[(u, v)] = steps + 5 + rng.randrange(10)
            # adaptive weights: the clause type we keep hitting gets heavier
            if is_k:
                w_r *= 1.001
            else:
                w_s *= 1.001
            if steps % 50 == 0:
                e = sum(ctx.count_violations(adj, cap=2000)) if steps % 500 == 0 else None
                if e is not None:
                    if local_best is None or e < local_best:
                        local_best, stall = e, 0
                    else:
                        stall += 1
                    if best_e is None or e < best_e:
                        best_e, best_adj = e, list(adj)
                        ctx.report(adj)
                    if stall >= 6:
                        break   # restart
    ctx.log(restarts=restarts, steps=steps, best_e=best_e)
    return best_adj


# ----------------------------------------------------------------- phase 1b: block-circulant (kernel)

def _decompositions(n):
    """(k, m, N) with k blocks of size m, N = k*m in [n, n+6], N <= 64, 2 <= k <= 8, m >= 3."""
    out = []
    for N in range(n, min(64, n + 6) + 1):
        for k in range(2, 9):
            if N % k == 0 and N // k >= 3:
                out.append((k, N // k, N))
    out.sort(key=lambda t: (t[2] - n, t[0]))
    return out


def _sym_vars(k, m):
    """Free bits: (index into masks, bit). Diagonal blocks use d in 1..m//2 only."""
    vs = []
    for i in range(k):
        for j in range(i, k):
            for d in (range(1, m // 2 + 1) if i == j else range(m)):
                vs.append((i * k + j, 1 << d))
    return vs


def _sym_slice(task, ctx, rng, st, seconds):
    """Simulated annealing on one decomposition for `seconds`; state st is updated in place."""
    K = ctx.kernel
    r, s, n = task.r, task.s, task.n
    k, m = st["k"], st["m"]
    masks, vs = st["masks"], st["vars"]
    energy = K.blockcirc_energy
    stop = ctx.elapsed() + seconds
    e = energy(k, m, masks, n, r, s, 200)
    T = st["T"]
    since = 0
    while ctx.elapsed() < stop:
        for _ in range(40):
            idx, bit = vs[rng.randrange(len(vs))]
            masks[idx] ^= bit
            e2 = energy(k, m, masks, n, r, s, 200)
            if e2 <= e or rng.random() < math.exp((e - e2) / T):
                e = e2
                if e < st["best_e"]:
                    st["best_e"], st["best"], since = e, list(masks), 0
                    if e == 0:
                        return True
            else:
                masks[idx] ^= bit
            since += 1
        if since > 4000:       # stuck: reheat from a random restart
            since = 0
            p = _balanced_density(n, r, s)
            for idx in range(len(masks)):
                masks[idx] = 0
            for idx, bit in vs:
                if rng.random() < p:
                    masks[idx] |= bit
            e = energy(k, m, masks, n, r, s, 200)
    st["T"] = max(0.35, T * 0.9)
    return False


def _symmetric_phase(task, ctx, rng, budget):
    """Returns (graph or None, best_rows_or_None). graph is a verified-by-kernel solution."""
    K = ctx.kernel
    n, r, s = task.n, task.r, task.s
    cands = _decompositions(n)
    if not cands:
        return None, None
    states = []
    for k, m, N in cands:
        vs = _sym_vars(k, m)
        masks = [0] * (k * k)
        p = _balanced_density(n, r, s)
        for idx, bit in vs:
            if rng.random() < p:
                masks[idx] |= bit
        states.append(dict(k=k, m=m, N=N, vars=vs, masks=masks, T=1.2, best_e=10 ** 9, best=None))
    stop = ctx.elapsed() + budget
    slice_s = max(0.5, budget / (3 * len(states)))
    rounds = 0
    while ctx.elapsed() < stop:
        rounds += 1
        for st in states:
            if ctx.elapsed() >= stop:
                break
            if _sym_slice(task, ctx, rng, st, min(slice_s, stop - ctx.elapsed())):
                rows = K.blockcirc_rows(st["k"], st["m"], st["best"], n)
                ctx.report(rows)
                ctx.log(sym_hit=True, sym_k=st["k"], sym_m=st["m"], sym_rounds=rounds)
                return rows, rows
    # no hit: pick the decomposition whose best graph has the fewest TRUE violations
    best_rows, best_v = None, None
    for st in states:
        if st["best"] is None:
            continue
        rows = K.blockcirc_rows(st["k"], st["m"], st["best"], n)
        v = sum(K.graph(rows).count(r, s, 2000))
        if best_v is None or v < best_v:
            best_rows, best_v = rows, v
    if best_rows is not None:
        ctx.report(best_rows)
    ctx.log(sym_hit=False, sym_rounds=rounds, sym_best_viol=best_v if best_v is not None else -1)
    return None, best_rows


# ----------------------------------------------------------------- phase 2 (kernel)

def _local_search_fast(task, ctx, rng, budget, start=None):
    """_local_search with the graph held in the compiled kernel (same moves and weights)."""
    K = ctx.kernel
    n, r, s, m, base = task.n, task.r, task.s, task.m, task.base
    stop = ctx.elapsed() + budget
    p = _balanced_density(n, r, s)
    best_adj, best_e = None, None
    restarts = steps = 0
    w_r, w_s = 1.0, 1.0

    while ctx.elapsed() < stop:
        restarts += 1
        if start is not None and restarts == 1:
            rows = list(start)       # first restart: the best symmetric graph found earlier
        else:
            rows = list(base) + [0] * (n - m)
            for u in range(n):
                for v in range(max(u + 1, m), n):
                    if rng.random() < p:
                        rows[u] |= 1 << v
                        rows[v] |= 1 << u
        g = K.graph(rows)
        tabu = {}
        stall = 0
        local_best = None
        while ctx.elapsed() < stop:
            steps += 1
            kc = g.find_clique(r, rng.getrandbits(62))
            ic = g.find_independent(s, rng.getrandbits(62))
            if kc is None and ic is None:
                adj = g.rows()
                ctx.report(adj)
                ctx.log(restarts=restarts, steps=steps, solved_by="local_search_fast")
                return adj
            if kc is not None and (ic is None or rng.random() < w_r / (w_r + w_s)):
                clause, is_k = kc, True
            else:
                clause, is_k = ic, False
            pairs = [(clause[a], clause[b]) for a in range(len(clause)) for b in range(a + 1, len(clause))
                     if max(clause[a], clause[b]) >= m]
            if not pairs:
                ctx.log(note="violation inside fixed prefix")
                return None
            counts = g.pair_counts(pairs, r, s, 200)
            best_pair, best_d = None, None
            for (u, v), (ck, ci) in zip(pairs, counts):
                if tabu.get((u, v), -1) > steps and rng.random() > 0.05:
                    continue
                d = (-w_r * ck + w_s * ci) if is_k else (w_r * ck - w_s * ci)
                if best_d is None or d < best_d or (d == best_d and rng.random() < 0.5):
                    best_pair, best_d = (u, v), d
            if best_pair is None or rng.random() < 0.02:
                best_pair = rng.choice(pairs)
            u, v = best_pair
            g.flip(u, v)
            tabu[(u, v)] = steps + 5 + rng.randrange(10)
            if is_k:
                w_r *= 1.001
            else:
                w_s *= 1.001
            if steps % 500 == 0:
                e = sum(g.count(r, s, 2000))
                if local_best is None or e < local_best:
                    local_best, stall = e, 0
                else:
                    stall += 1
                if best_e is None or e < best_e:
                    best_e, best_adj = e, g.rows()
                    ctx.report(best_adj)
                if stall >= 6:
                    break
    ctx.log(restarts=restarts, steps=steps, best_e=best_e)
    return best_adj


# ----------------------------------------------------------------- entry point

def solve(task, ctx):
    """Search for an (r, s)-Ramsey graph on task.n vertices whose first task.m vertices
    induce task.base. Return the adjacency list (best effort is fine)."""
    rng = random.Random(task.seed)
    start = None
    if task.m == 0:
        fast = ctx.kernel is not None
        g = _circulant_phase(task, ctx, rng, (0.1 if fast else 0.3) * ctx.time_left())
        if g is not None:
            ctx.report(g)
            return g
        if fast:
            g, start = _symmetric_phase(task, ctx, rng, 0.5 * ctx.time_left())
            if g is not None:
                return g
    if ctx.kernel is not None:
        return _local_search_fast(task, ctx, rng, ctx.time_left(), start)
    return _local_search(task, ctx, rng, ctx.time_left())


# EVOLVE-BLOCK-END


# ---------------------------------------------------------------------------
# Fixed interface (not evolved). The harness (task_runner.py) calls solve(task, ctx).
#
#   task.r, task.s, task.n : find a graph on n vertices with no K_r and no independent s-set
#   task.base, task.m      : vertices 0..m-1 must induce exactly task.base (bitmask rows over
#                            m bits); only pairs with an endpoint >= m may be chosen.
#                            m == 0 for "free" instances.
#   task.seed              : seed all randomness from it (random.Random(task.seed))
#   task.budget            : CPU seconds. When spent, the harness interrupts solve() with an
#                            exception you cannot catch with `except Exception`.
#
#   ctx.time_left(), ctx.elapsed()   CPU seconds left / used
#   ctx.report(adj) -> int           anytime result; harness verifies it and keeps the best.
#                                    Report when you improve so an interrupt loses nothing.
#   ctx.count_violations(adj, cap)   reference (K_r count, I_s count); charged to your budget
#   ctx.log(**stats)                 numbers shown back to the next mutation as feedback
#
# Return value: adjacency rows (list of n ints, symmetric, no self loops), or None to fall
# back to the best reported graph. Single-threaded, standard library only.
# ---------------------------------------------------------------------------

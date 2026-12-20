# EVOLVE-BLOCK-START
"""Seed pattern proposer. A PATTERN is a symmetry the graph must have, given as a list of
permutations of the vertices 0..n-1 (the generators of a group). The evaluator computes which
vertex pairs the group maps onto each other and lets an exact SAT search decide whether ANY good
graph (no K_r, no independent s-set) has that symmetry.

Trade-off: a big group -> few orbits (yes/no choices) -> SAT decides it fast, but it is a narrow
slice of all graphs. A small group -> many choices -> a wider slice, but SAT may run out of budget.
Proving a WIDER pattern empty earns more credit; finding a good graph earns the most.

This seed only proposes the classic human-made patterns: k disjoint rotating cycles of length m
(block-circulant graphs), for the divisors k*m = n. Better symmetry groups are up to evolution.
"""


def cycles(n, m):
    """Rotate each block of m consecutive vertices by one step (n must be a multiple of m)."""
    perm = list(range(n))
    for b in range(0, n, m):
        for i in range(m):
            perm[b + i] = b + (i + 1) % m
    return perm


def propose_patterns(ctx):
    n = ctx.n
    out = []
    for k in range(1, n + 1):
        if n % k == 0 and n // k >= 5:
            m = n // k
            out.append({"label": f"{k} cycles of {m}", "generators": [cycles(n, m)]})
    return out[:ctx.max_patterns]
# EVOLVE-BLOCK-END

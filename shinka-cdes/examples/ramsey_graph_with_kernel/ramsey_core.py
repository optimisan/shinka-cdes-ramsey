"""
Fixed, trusted Ramsey primitives used by the harness (task_runner.py, evaluate.py).

NOTHING in this file is evolved. The evolved solver may import its own helpers,
but every score is computed from these functions on the graph the solver hands
back, so a buggy or dishonest solver cannot inflate its score.

Graph representation: bitmask adjacency rows. adj[u] has bit v set iff uv is an edge.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple


def complement(adj: Sequence[int], n: int) -> List[int]:
    full = (1 << n) - 1
    return [(~adj[u]) & full & ~(1 << u) for u in range(n)]


def count_cliques(adj: Sequence[int], cand: int, k: int, cap: int) -> int:
    """Number of k-cliques inside vertex mask `cand`, stopping once `cap` is reached."""
    if k == 0:
        return 1
    if cand.bit_count() < k:
        return 0
    if k == 1:
        return min(cand.bit_count(), cap)
    total = 0
    c = cand
    while c:
        low = c & -c
        v = low.bit_length() - 1
        c ^= low
        nxt = c & adj[v]
        if nxt.bit_count() >= k - 1:
            total += count_cliques(adj, nxt, k - 1, cap - total)
            if total >= cap:
                return cap
    return total


def violations(adj: Sequence[int], n: int, r: int, s: int, cap: int = 100_000) -> Tuple[int, int]:
    """(#K_r in G, #independent s-sets in G), each capped at `cap`."""
    full = (1 << n) - 1
    kr = count_cliques(adj, full, r, cap)
    comp = complement(adj, n)
    is_ = count_cliques(comp, full, s, cap)
    return kr, is_


def check_shape(adj, n: int) -> Optional[str]:
    """Return an error string if `adj` is not a simple undirected graph on n vertices."""
    if not isinstance(adj, (list, tuple)):
        return f"adjacency must be a list of ints, got {type(adj).__name__}"
    if len(adj) != n:
        return f"adjacency has {len(adj)} rows, expected n={n}"
    limit = 1 << n
    for u, row in enumerate(adj):
        if not isinstance(row, int) or isinstance(row, bool):
            return f"row {u} is {type(row).__name__}, expected int bitmask"
        if row < 0 or row >= limit:
            return f"row {u} has bits outside range [0, n)"
        if (row >> u) & 1:
            return f"self-loop at vertex {u}"
    for u in range(n):
        ru = adj[u]
        for v in range(u + 1, n):
            if ((ru >> v) & 1) != ((adj[v] >> u) & 1):
                return f"asymmetric pair ({u},{v})"
    return None


def check_prefix(adj: Sequence[int], base: Sequence[int]) -> Optional[str]:
    """The first m=len(base) vertices of adj must induce exactly `base`."""
    m = len(base)
    mask = (1 << m) - 1
    for u in range(m):
        if (adj[u] & mask) != base[u]:
            return f"vertex {u}: induced subgraph on the fixed prefix was modified"
    return None


def expected_violations(n: int, r: int, s: int) -> float:
    """Expected #K_r + #I_s in G(n, 1/2); normaliser for the partial-credit gradient."""
    return math.comb(n, r) / 2 ** math.comb(r, 2) + math.comb(n, s) / 2 ** math.comb(s, 2)


def permute(adj: Sequence[int], perm: Sequence[int]) -> List[int]:
    """Relabel vertex u -> perm[u]."""
    n = len(adj)
    out = [0] * n
    for u in range(n):
        row = adj[u]
        pu = perm[u]
        while row:
            low = row & -row
            v = low.bit_length() - 1
            row ^= low
            out[pu] |= 1 << perm[v]
    return out


def induced(adj: Sequence[int], verts: Sequence[int]) -> List[int]:
    """Induced subgraph on `verts`, relabelled 0..len(verts)-1 in the given order."""
    idx = {v: i for i, v in enumerate(verts)}
    out = [0] * len(verts)
    for i, v in enumerate(verts):
        row = adj[v]
        for w, j in idx.items():
            if (row >> w) & 1:
                out[i] |= 1 << j
    return out


def circulant(n: int, dists) -> List[int]:
    row0 = 0
    for d in dists:
        d %= n
        if d:
            row0 |= (1 << d) | (1 << ((n - d) % n))
    full = (1 << n) - 1
    return [((row0 << u) | (row0 >> (n - u))) & full for u in range(n)]

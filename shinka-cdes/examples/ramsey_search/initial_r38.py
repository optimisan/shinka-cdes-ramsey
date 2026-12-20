# EVOLVE-BLOCK-START
"""Seed graph-search program for R(3,8): find a graph on n vertices with no triangle (K_3) and no
independent set of size 8. Returns the adjacency as a list of n ints (bit j of row i = edge i-j).
Seed strategy: random triangle-free process (add random edges that do not create a triangle)."""
import random


def construct_graph(n, r, s, seed, time_budget):
    rng = random.Random(seed)
    rows = [0] * n
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
    rng.shuffle(pairs)
    for i, j in pairs:
        if rows[i] & rows[j] == 0:          # no common neighbour -> adding i-j makes no triangle
            rows[i] |= 1 << j
            rows[j] |= 1 << i
    return rows
# EVOLVE-BLOCK-END

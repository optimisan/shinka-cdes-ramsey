# EVOLVE-BLOCK-START
"""Seed clause-selection rule for the CEGAR loop (the 'shortest 50' trick).

select(fresh, ctx) -> list of indices into fresh.
  fresh: list of candidate clauses found this round; each item is (clause, indep, cset) where
         clause is a tuple of signed ints (SAT literals over orbit variables), indep is True if it
         came from an independent set (no 10 strangers) and False if from a clique (no triangle),
         and cset is the tuple of vertices of that violated set.
  ctx:   dict with iteration, n, r, s, nvars, clauses_so_far.
Every candidate is a genuine violated set, so ANY subset is sound; returning [] adds one clause.
Goal: decide hard instances (prove UNSAT) as fast as possible.
"""


def select(fresh, ctx):
    order = sorted(range(len(fresh)), key=lambda i: len(fresh[i][0]))
    return order[:50]
# EVOLVE-BLOCK-END

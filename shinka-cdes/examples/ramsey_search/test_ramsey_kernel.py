"""Cross-check the compiled kernel against the trusted pure-Python primitives.

    python test_ramsey_kernel.py          (or: pytest test_ramsey_kernel.py)
"""

import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ramsey_core as core  # noqa: E402
import ramsey_kernel  # noqa: E402

K = ramsey_kernel.load()


def _rand_graph(rng, n, p):
    rows = [0] * n
    for u in range(n):
        for v in range(u + 1, n):
            if rng.random() < p:
                rows[u] |= 1 << v
                rows[v] |= 1 << u
    return rows


def test_kernel_builds():
    assert K is not None, "kernel failed to build (is a C compiler installed?)"


def test_counts_match_python():
    rng = random.Random(1)
    for n, r, s, p in [(12, 3, 4, 0.4), (20, 4, 4, 0.5), (30, 3, 6, 0.3), (40, 4, 5, 0.45),
                       (64, 3, 7, 0.25), (50, 5, 5, 0.5)]:
        rows = _rand_graph(rng, n, p)
        g = K.graph(rows, limit=0)
        for cap in (3, 100, 10**9):
            assert g.count(r, s, cap) == core.violations(rows, n, r, s, cap=cap), (n, r, s, cap)


def test_pair_counts_match_python():
    rng = random.Random(2)
    n, r, s = 30, 4, 5
    rows = _rand_graph(rng, n, 0.45)
    comp = core.complement(rows, n)
    g = K.graph(rows, limit=0)
    pairs = [(rng.randrange(n), rng.randrange(n)) for _ in range(60)]
    pairs = [(u, v) for u, v in pairs if u != v]
    got = g.pair_counts(pairs, r, s, cap=10**9)
    for (u, v), (a, b) in zip(pairs, got):
        assert a == core.count_cliques(rows, rows[u] & rows[v], r - 2, 10**9)
        assert b == core.count_cliques(comp, comp[u] & comp[v], s - 2, 10**9)


def test_flip_keeps_state_consistent():
    rng = random.Random(3)
    n, r, s = 25, 4, 4
    rows = _rand_graph(rng, n, 0.5)
    g = K.graph(rows, limit=0)
    for _ in range(200):
        u, v = rng.sample(range(n), 2)
        g.flip(u, v)
        rows[u] ^= 1 << v
        rows[v] ^= 1 << u
    assert g.rows() == rows
    assert g.count(r, s, 10**9) == core.violations(rows, n, r, s, cap=10**9)
    u, v = 3, 7
    assert g.has_edge(u, v) == bool((rows[u] >> v) & 1)


def test_find_returns_valid_sets():
    rng = random.Random(4)
    n = 30
    rows = _rand_graph(rng, n, 0.5)
    comp = core.complement(rows, n)
    g = K.graph(rows, limit=0)
    for seed in range(20):
        c = g.find_clique(5, seed)
        if c is not None:
            assert len(set(c)) == 5 and all((rows[a] >> b) & 1 for a in c for b in c if a != b)
        i = g.find_independent(6, seed)
        if i is not None:
            assert len(set(i)) == 6 and all((comp[a] >> b) & 1 for a in i for b in i if a != b)
    # a graph with no K_4 at all: nothing to find
    empty = K.graph([0] * 10, limit=0)
    assert empty.find_clique(2, 1) is None
    assert empty.find_independent(10, 1) is not None


def test_circulant_energy_matches_python():
    # zero energy <=> the circulant is a Ramsey graph; check both directions on known cases
    pool = json.load(open(os.path.join(HERE, "instance_pool.json")))["witnesses"]
    rng = random.Random(5)
    for n, r, s in [(17, 4, 4), (35, 3, 9), (22, 3, 7), (24, 4, 5)]:
        found = 0
        for _ in range(300):
            ds = {d for d in range(1, n // 2 + 1) if rng.random() < 0.5}
            adj = core.circulant(n, ds)
            kr, is_ = core.violations(adj, n, r, s, cap=10**9)
            e = K.circulant_energy(n, ds, r, s, cap=10**9, limit=0)
            assert (e == 0) == (kr == 0 and is_ == 0), (n, r, s, sorted(ds))
            # Vertex-transitive: total counts equal n * per-vertex count / r (resp. s)
            found += e == 0
    assert pool  # pool present


def _py_blockcirc(k, m, masks, n_keep):
    """Independent pure-Python construction of the block-circulant graph."""
    N = k * m
    rows = [0] * N
    def has(i, j, d):
        if i == j:
            return d != 0 and (((masks[i * k + i] >> d) & 1) or ((masks[i * k + i] >> ((m - d) % m)) & 1))
        if i < j:
            return (masks[i * k + j] >> d) & 1
        return (masks[j * k + i] >> ((m - d) % m)) & 1
    for i in range(k):
        for a in range(m):
            for j in range(k):
                for b in range(m):
                    if (i, a) != (j, b) and has(i, j, (b - a) % m):
                        rows[i * m + a] |= 1 << (j * m + b)
    keep = (1 << n_keep) - 1
    return [rows[v] & keep for v in range(n_keep)]


def test_blockcirc_matches_python():
    rng = random.Random(7)
    for k, m, n_keep, r, s in [(2, 9, 18, 3, 5), (3, 7, 21, 4, 4), (4, 6, 22, 3, 6), (5, 7, 33, 4, 5),
                               (3, 13, 39, 3, 8), (2, 31, 62, 3, 9)]:
        zero_seen = False
        for _ in range(12):
            masks = [rng.getrandbits(m) if rng.random() < 0.5 else rng.getrandbits(m) & rng.getrandbits(m)
                     for _ in range(k * k)]
            rows = _py_blockcirc(k, m, masks, n_keep)
            assert K.blockcirc_rows(k, m, masks, n_keep) == rows
            e = K.blockcirc_energy(k, m, masks, n_keep, r, s, cap=10**9, limit=0)
            kr, is_ = core.violations(rows, n_keep, r, s, cap=10**9)
            assert (e == 0) == (kr == 0 and is_ == 0), (k, m, n_keep, r, s)
            if n_keep < k * m:
                assert e == kr + is_
            zero_seen |= e == 0
    # a sparse-enough case where zero energy must occur: no edges, no K_3, I_s needs s > n
    assert K.blockcirc_energy(2, 5, [0, 0, 0, 0], 10, 3, 11, cap=10, limit=0) == 0
    assert K.blockcirc_energy(9, 2, [0] * 81, 18, 3, 3) == -1


def test_list_sets():
    rng = random.Random(8)
    n = 24
    rows = _rand_graph(rng, n, 0.5)
    comp = core.complement(rows, n)
    g = K.graph(rows, limit=0)
    for indep, k, adj in [(False, 4, rows), (True, 4, comp)]:
        total = core.count_cliques(adj, (1 << n) - 1, k, 10**9)
        allsets = g.list_sets(k, indep, total + 10, seed=3)
        assert len(allsets) == total
        assert len({tuple(sorted(x)) for x in allsets}) == total
        for x in allsets:
            assert all((adj[a] >> b) & 1 for a in x for b in x if a != b)
        assert len(g.list_sets(k, indep, 5, seed=9)) == min(5, total)


def test_flip_many():
    g = K.graph([0] * 10, limit=0)
    g.flip_many([(0, 1), (2, 3), (0, 1)])
    assert g.has_edge(2, 3) and not g.has_edge(0, 1)


def test_node_limit_reports_abort():
    rng = random.Random(6)
    n = 60
    rows = _rand_graph(rng, n, 0.5)
    g = K.graph(rows, limit=1000)
    g.count(8, 8, 10**9)
    assert g.aborted()
    g2 = K.graph(rows, limit=0)
    g2.count(3, 3, 10)
    assert not g2.aborted()


def test_rejects_large_n():
    try:
        K.graph([0] * 65)
    except ValueError:
        return
    raise AssertionError("n=65 should be rejected")


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e)[:300])
    sys.exit(1 if fails else 0)

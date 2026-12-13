"""Cross-check base_kernel against brute force / networkx. Run: python -m pytest -q test_base_kernel.py"""

import itertools
import random

import networkx as nx
import pytest

import base_kernel as bk

K = bk.load()


def rand_rows(n, p, rng):
    rows = [0] * n
    for u in range(n):
        for v in range(u + 1, n):
            if rng.random() < p:
                rows[u] |= 1 << v
                rows[v] |= 1 << u
    return rows


def nx_graph(rows, verts, complement=False):
    G = nx.Graph()
    G.add_nodes_from(verts)
    vs = list(verts)
    for i, u in enumerate(vs):
        for v in vs[i + 1:]:
            e = bool((rows[u] >> v) & 1)
            if e != complement:
                G.add_edge(u, v)
    return G


def brute_count(rows, verts, k, complement=False):
    c = 0
    for S in itertools.combinations(verts, k):
        ok = all((((rows[u] >> v) & 1) == 1) != complement for u, v in itertools.combinations(S, 2))
        c += ok
    return c


@pytest.mark.parametrize("n,p,seed", [(12, 0.5, 1), (30, 0.3, 2), (64, 0.5, 3), (65, 0.7, 4),
                                      (90, 0.6, 5), (130, 0.5, 6), (129, 0.75, 7)])
def test_max_clique_and_alpha(n, p, seed):
    rng = random.Random(seed)
    rows = rand_rows(n, p, rng)
    g = K.graph(rows)
    for comp in (False, True):
        subset = sum(1 << v for v in range(n) if rng.random() < 0.8)
        verts = bk.bits(subset)
        G = nx_graph(rows, verts, comp)
        omega = max((len(c) for c in nx.find_cliques(G)), default=0)
        m = g.max_clique(subset=subset, complement=comp)
        assert m.exact and m.size == omega
        # the returned set really is a clique inside the subset
        assert set(m.verts) <= set(verts)
        for u, v in itertools.combinations(m.verts, 2):
            assert G.has_edge(u, v)
        # decision at omega and omega + 1
        assert g.find_clique(omega, subset, complement=comp).status == "found"
        assert g.find_clique(omega + 1, subset, complement=comp).status == "none"
        # lower bound above omega: nothing found
        assert g.max_clique(subset=subset, lb=omega + 1, complement=comp).size == 0


@pytest.mark.parametrize("n,p,seed", [(14, 0.5, 11), (20, 0.4, 12), (22, 0.6, 13)])
def test_counts_bruteforce(n, p, seed):
    rng = random.Random(seed)
    rows = rand_rows(n, p, rng)
    g = K.graph(rows)
    verts = list(range(n))
    for k in range(1, 6):
        for comp in (False, True):
            assert g.count_cliques(k, complement=comp).count == brute_count(rows, verts, k, comp)
        for comp in (False, True):
            sets, exact = g.list_cliques(k, cap=10 ** 6, complement=comp)
            assert exact and len(sets) == len({tuple(x) for x in sets}) == brute_count(rows, verts, k, comp)
            for x in sets:
                assert all((((rows[u] >> v) & 1) == 1) != comp for u, v in itertools.combinations(x, 2))
    sub = sum(1 << v for v in range(0, n, 2))
    assert g.count_cliques(3, subset=sub).count == brute_count(rows, bk.bits(sub), 3)


def test_counts_cap_and_limit():
    rng = random.Random(5)
    g = K.graph(rand_rows(40, 0.5, rng))
    full = g.count_cliques(4)
    assert full.exact and full.count > 10
    assert g.count_cliques(4, cap=10).count == 10
    lim = g.count_cliques(4, limit=3)
    assert not lim.exact and lim.count <= full.count
    assert g.find_independent(30, limit=1).status in ("limit", "none")


def test_paley_and_circulant():
    sq = sorted({x * x % 17 for x in range(1, 17)})
    g = K.circulant(17, sq)
    assert g.max_clique().size == 3 and g.independence_number().size == 3
    assert all(g.degree(v) == 8 for v in range(17))
    # circulant rows match the definition
    c = K.circulant(23, [1, 5, 7])
    for u in range(23):
        for v in range(23):
            assert c.has_edge(u, v) == (u != v and min((u - v) % 23, (v - u) % 23) in (1, 5, 7))


def test_circ_nbhd_cliques():
    rng = random.Random(3)
    for n in (31, 67, 101, 251):
        for _ in range(5):
            S = rng.sample(range(1, n // 2 + 1), rng.randint(3, n // 6))
            g = K.circulant(n, S)
            for k in (2, 3):
                assert K.circ_nbhd_cliques(n, S, k).count == g.count_cliques(k, subset=g.nbrs(0)).count


def test_order_colours_bound():
    rng = random.Random(9)
    rows = rand_rows(50, 0.5, rng)
    g = K.graph(rows)
    order = list(range(50))
    rng.shuffle(order)
    col = g.order_colours(order)
    # proper colouring; after sorting by colour a clique ending at colour c has <= c vertices
    for i, u in enumerate(order):
        for j, v in enumerate(order):
            if i != j and g.has_edge(u, v):
                assert col[i] != col[j]
    G = nx_graph(rows, range(50))
    colour = {v: col[i] for i, v in enumerate(order)}
    for c in nx.find_cliques(G):
        assert len(c) <= max(colour[v] for v in c)


def test_yu_251():
    """Yu's published R(4,20) >= 252 circulant: K4-free and alpha = 19."""
    S = [1, 2, 4, 9, 10, 13, 18, 25, 26, 33, 36, 37, 43, 45, 50, 52, 65, 66, 71, 72, 74, 79, 86, 90,
         93, 100, 103, 104, 107, 109, 119, 121]
    g = K.circulant(251, S)
    assert g.degree(0) == 64
    assert g.count_cliques(3, subset=g.nbrs(0)).count == 0
    res = g.non_nbrs(0)
    assert g.find_independent(18, subset=res).status == "found"
    assert g.find_independent(19, subset=res).status == "none"


def test_vset_is_int_and_iterable():
    g = K.circulant(23, [1, 5, 7])
    m = g.non_nbrs(0)
    assert isinstance(m, int) and m == g.full & ~g.rows[0] & ~1
    assert list(m) == bk.bits(m) and len(m) == 23 - 1 - 6 and (2 in m) and (1 not in m)
    assert g.find_independent(3, subset=m).status == g.find_independent(3, subset=int(m)).status
    assert type(m & g.nbrs(1)) is int

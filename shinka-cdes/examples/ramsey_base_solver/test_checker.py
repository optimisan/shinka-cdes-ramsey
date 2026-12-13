"""Slow and fast checkers against brute force. Run: python -m pytest -q test_checker.py"""

import itertools
import random

import checker
import base_kernel as bk


def rand_rows(n, p, rng):
    rows = [0] * n
    for u in range(n):
        for v in range(u + 1, n):
            if rng.random() < p:
                rows[u] |= 1 << v
                rows[v] |= 1 << u
    return rows


def brute_ind(rows, s):
    n = len(rows)
    return sum(all(not (rows[u] >> v) & 1 for u, v in itertools.combinations(S, 2))
               for S in itertools.combinations(range(n), s))


def test_rooted_subproblems_partition():
    rng = random.Random(1)
    for trial in range(6):
        n = 18
        rows = rand_rows(n, 0.55, rng)
        g = bk.load().graph(rows)
        for s in (3, 4, 5):
            want = brute_ind(rows, s)
            for split in (2, 100):
                jobs = checker.rooted_subproblems(g, s, split_size=split)
                got = sum(g.count_independent(t, subset=c).count for _, c, t in jobs)
                assert got == want
            # certified prefix: a set of vertices with no independent s-set
            cert = []
            for v in range(n):
                if g.find_independent(s, subset=sum(1 << u for u in cert + [v])).status == "none":
                    cert.append(v)
            a = g.independence_number(subset=sum(1 << u for u in cert)).size
            for ca in (None, a):
                jobs = checker.rooted_subproblems(g, s, cert, ca, split_size=4)
                got = sum(g.count_independent(t, subset=c).count for _, c, t in jobs)
                assert got == want, (s, ca)


def test_check_graph_matches_bruteforce():
    rng = random.Random(2)
    for trial in range(8):
        rows = rand_rows(16, 0.6, rng)
        for r, s in ((4, 3), (5, 4), (6, 4)):
            c = checker.check_graph(rows, r, s, workers=1)
            kr = sum(all((rows[u] >> v) & 1 for u, v in itertools.combinations(S, 2))
                     for S in itertools.combinations(range(16), r))
            ok = kr == 0 and brute_ind(rows, s) == 0
            assert c["valid"] is ok
            cv = checker.count_violations(rows, r, s, workers=1)
            assert cv["violations"] == kr + brute_ind(rows, s)


def test_check_circulant_paley():
    sq = sorted({x * x % 17 for x in range(1, 9)})
    assert checker.check_circulant(17, sq, 4, 4)["valid"] is True
    c = checker.check_circulant(17, sq, 4, 3)
    assert c["valid"] is False and c["alpha"] == 3 and c["alpha_exact"]
    assert checker.check_circulant(17, sq, 3, 4)["valid"] is False   # Paley(17) has triangles
    assert checker.check_graph(checker.circulant_rows(17, sq), 4, 4, workers=1)["valid"] is True


def test_level1_value_v1_v2():
    base = dict(valid=False, k_r=0, s=20, alpha_exact=True, alpha_sets=100)
    for a in (20, 21):   # identical close to the target
        c = dict(base, alpha=a)
        assert checker.level1_value(c) == checker.level1_value(c, scoring="v2")
    v1 = [checker.level1_value(dict(base, alpha=a)) for a in (22, 30, 60)]
    v2 = [checker.level1_value(dict(base, alpha=a), scoring="v2") for a in (22, 30, 60)]
    assert all(b >= a for a, b in zip(v1, v2)) and v2[0] > v2[1] > v2[2] > 0.005
    assert checker.level1_value(dict(valid=True, s=20), scoring="v2") == 1.0
    assert checker.level1_value(dict(valid=None, s=20), scoring="v2") == 0.0

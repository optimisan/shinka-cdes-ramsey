"""Tests for subproblem.py (needs python-sat and networkx).   python test_subproblem.py"""

import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ramsey_core as core  # noqa: E402
from subproblem import (CertStore, Subproblem, degree_bounds, independent_check,  # noqa: E402
                        solve)
from sat_search import cegar, induced_rows, load_graphs  # noqa: E402

TMP = os.path.join(HERE, ".build", "sp_test")


def test_known_cells():
    # same answers as the regression set in test_sat_search.py
    for (r, s, n, k, m, want) in [(3, 4, 9, 1, 9, "unsat"), (3, 5, 14, 2, 7, "unsat"), (4, 4, 18, 2, 9, "unsat"),
                                  (3, 5, 13, 1, 13, "sat"), (4, 4, 17, 1, 17, "sat"), (3, 7, 22, 2, 11, "sat"),
                                  (3, 9, 35, 1, 35, "sat"), (4, 5, 23, 2, 12, "sat")]:
        for degree in (False, True):
            res = solve(Subproblem.block_circulant(k, m, n), r, s, conflicts=None, seconds=60, degree=degree,
                        out_dir=TMP)
            assert res["status"] == want, (r, s, n, k, m, degree, res)
            if want == "sat":
                assert res["verified"] == ["ramsey_core", "networkx"]


def test_matches_sat_search_and_degree_sound():
    """Random small block layouts: Subproblem (with and without degree bounds) agrees with the
    original BlockCirculant search whenever both finish."""
    rng = random.Random(11)
    checked = 0
    while checked < 40:
        k, m = rng.randint(1, 4), rng.randint(3, 7)
        if k * m < 5:
            continue
        n = rng.randint(max(4, k * m - 3), k * m)
        r, s = rng.choice([3, 4]), rng.choice([3, 4, 5, 6])
        ref = cegar(r, s, n, k, m, 5)["status"]
        a = solve(Subproblem.block_circulant(k, m, n), r, s, conflicts=None, seconds=5, degree=False)["status"]
        b = solve(Subproblem.block_circulant(k, m, n), r, s, conflicts=None, seconds=5, degree=True)["status"]
        if "timeout" in (ref,) or "budget" in (a, b):
            continue
        assert ref == a == b, (r, s, n, k, m, ref, a, b)
        checked += 1


def test_extension_matches():
    c13 = core.circulant(13, [1, 5])  # the unique (3,5;13) graph, 4-regular
    assert core.violations(c13, 13, 3, 5, cap=1) == (0, 0)
    base = induced_rows(c13, range(12))
    assert solve(Subproblem.extension(base, 1), 3, 5, conflicts=None)["status"] == "sat"
    assert solve(Subproblem.extension(base, 2), 3, 5, conflicts=None)["status"] == "unsat"
    assert solve(Subproblem.extension(c13, 1), 3, 5, conflicts=None)["status"] == "unsat"


def test_degree_bounds_values():
    assert degree_bounds(4, 6, 36) == (11, 17)
    assert degree_bounds(3, 10, 40) == (4, 9)
    assert degree_bounds(3, 13, 61) == (0, 12)      # R(3,12) not in the table: no lower bound
    assert degree_bounds(3, 5, 13) == (4, 4)        # C13(1,5) is 4-regular
    assert degree_bounds(3, 5, 14)[0] > degree_bounds(3, 5, 14)[1]   # R(3,5) = 14


def test_key_canonical_and_validation():
    sp = Subproblem.block_circulant(3, 7, 21)
    d = sp.to_dict()
    perm = list(range(sp.nvars))
    random.Random(2).shuffle(perm)
    inv = {old + 1: new + 1 for new, old in enumerate(perm)}
    d2 = dict(d, groups=[d["groups"][i] for i in perm],
              clauses=[[(inv[abs(x)] if abs(x) <= sp.nvars else abs(x)) * (1 if x > 0 else -1) for x in c]
                       for c in d["clauses"]])
    assert Subproblem.from_dict(d2).key() == sp.key()
    for bad in (dict(d, groups=d["groups"][1:]),                       # a pair left uncovered
                dict(d, fixed_edges=[d["groups"][0][0]])):             # a pair covered twice
        try:
            Subproblem.from_dict(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid spec accepted")


def test_certificates_and_refinement():
    path = os.path.join(tempfile.mkdtemp(), "certs.sqlite")
    store = CertStore(path)
    fam = Subproblem.block_circulant(2, 7, 14)                         # R(3,5;14): empty family
    res = solve(fam, 3, 5, conflicts=None, certs=store)
    assert res["status"] == "unsat"
    assert solve(fam, 3, 5, conflicts=None, certs=store).get("cached")
    # refinement: fix group 1 to edges -> covered by the stored family certificate
    d = fam.to_dict()
    ref = Subproblem(14, d["groups"][1:], fixed_edges=d["groups"][0])
    hit = solve(ref, 3, 5, conflicts=None, certs=store)
    assert hit["status"] == "unsat" and hit.get("cached") and "refines" in hit["reason"]
    # not a refinement: split group 1 into two groups -> must be solved, not looked up
    g0 = d["groups"][0]
    split = Subproblem(14, [g0[:1], g0[1:]] + d["groups"][1:])
    assert not split.refines(fam)
    assert not solve(split, 3, 5, conflicts=None, certs=store).get("cached")


def test_conflict_budget_deterministic():
    sp = Subproblem.block_circulant(3, 12, 35)
    a = solve(sp, 4, 6, conflicts=3000, degree=True)
    b = solve(sp, 4, 6, conflicts=3000, degree=True)
    assert a["status"] == b["status"]
    assert (a["conflicts"], a["iterations"], a["clauses"]) == (b["conflicts"], b["iterations"], b["clauses"])


def test_hint_is_first_model():
    """A spec whose hint is already a good graph is solved on the first SAT call, and the hint
    never changes SAT/UNSAT."""
    import sp_lib
    c13 = core.circulant(13, [1, 5])
    spec = sp_lib.free_vertices(c13, [0, 4, 9])
    res = solve(Subproblem.from_dict(spec), 3, 5, conflicts=None)
    assert res["status"] == "sat" and res["iterations"] == 1, res
    nohint = {k: v for k, v in spec.items() if k != "hint"}
    assert solve(Subproblem.from_dict(nohint), 3, 5, conflicts=None)["status"] == "sat"
    assert Subproblem.from_dict(spec).key() != Subproblem.from_dict(nohint).key()


def test_start_graph_reported_apart():
    """A hinted spec reports its starting graph as start_violations, and best_violations never
    comes from that graph (SAT's first model under the hint phases is usually the start itself)."""
    import sp_lib
    seeds = os.path.join(HERE, "results", "sat", "seeds", "r46_35some.g6")
    if not os.path.exists(seeds):
        return
    rows = list(load_graphs(seeds)[0])
    rng = random.Random(5)
    for _ in range(40):                                  # damage a good graph: flip 40 pairs at freed vertices
        u, v = rng.randrange(12), rng.randrange(12, 35)  # (the fixed part stays good)
        rows[u] ^= 1 << v
        rows[v] ^= 1 << u
    want = sp_lib.count_violations(rows, 4, 6)
    assert want > 0
    spec = sp_lib.free_vertices(rows, list(range(12)))   # ~350 free pairs: runs out at this budget
    res = solve(Subproblem.from_dict(spec), 4, 6, conflicts=3000)
    assert res["start_violations"] == want, (res.get("start_violations"), want)
    assert res.get("best_graph6") != res["start_graph6"], res


def test_start_graph_reported_on_early_unsat():
    """A hinted spec whose fixed edges already contain a K_r is UNSAT at once, and still reports
    its starting graph (it is the generator's own near miss)."""
    import sp_lib
    rows = list(core.circulant(13, [1, 5]))               # (3,5)-good
    for u, v in ((1, 3), (3, 7), (1, 7)):                 # a triangle among fixed vertices
        rows[u] |= 1 << v
        rows[v] |= 1 << u
    spec = sp_lib.free_vertices(rows, [0])
    res = solve(Subproblem.from_dict(spec), 3, 5, conflicts=None)
    assert res["status"] == "unsat" and res["reason"] == "fixed edges contain K_r", res
    assert res["start_violations"] == sp_lib.count_violations(rows, 3, 5) > 0, res
    assert res["start_graph6"], res


def test_independent_check_on_seeds():
    seeds = os.path.join(HERE, "results", "sat", "seeds")
    for fn, r, s in (("r46_35some.g6", 4, 6), ("r3_13_60_alphaevolve.g6", 3, 13)):
        p = os.path.join(seeds, fn)
        if os.path.exists(p):
            g = load_graphs(p)[0]
            assert independent_check(g, r, s)
            assert not independent_check(g, r, s - 1)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e)[:500])
    sys.exit(1 if fails else 0)

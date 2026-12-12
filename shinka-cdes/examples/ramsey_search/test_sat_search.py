"""Regression tests for sat_search.py on cells with known answers (runs with the tiny backend,
and with python-sat too when installed).   python test_sat_search.py"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ramsey_core as core  # noqa: E402
from sat_search import cegar, BlockCirculant  # noqa: E402

try:
    import pysat  # noqa: F401
    BACKENDS = ["tiny", "cadical195"]
except ImportError:
    BACKENDS = ["tiny"]


def _check(res, expect):
    assert res["status"] == expect, res
    if expect == "sat":
        import json
        w = json.load(open(res["witness_file"]))
        rows, n = w["rows"], w["n"]
        assert core.check_shape(rows, n) is None
        assert core.violations(rows, n, res["r"], res["s"], cap=1) == (0, 0)


def test_known_cells(tmp=os.path.join(HERE, ".build", "sat_test")):
    for b in BACKENDS:
        # exact values: R(3,4)=9, R(3,5)=14, R(4,4)=18 -> UNSAT at n = R in any family
        _check(cegar(3, 4, 9, 1, 9, 30, b, out_dir=tmp), "unsat")
        _check(cegar(3, 5, 14, 2, 7, 30, b, out_dir=tmp), "unsat")
        _check(cegar(4, 4, 18, 2, 9, 30, b, out_dir=tmp), "unsat")
        # known circulant / block-circulant witnesses
        _check(cegar(3, 5, 13, 1, 13, 30, b, out_dir=tmp), "sat")
        _check(cegar(4, 4, 17, 1, 17, 30, b, out_dir=tmp), "sat")
        _check(cegar(3, 7, 22, 2, 11, 30, b, out_dir=tmp), "sat")
        _check(cegar(3, 9, 35, 1, 35, 30, b, out_dir=tmp), "sat")
        # vertex deletion: R(4,5;23) from the 24-vertex 2x12 family
        _check(cegar(4, 5, 23, 2, 12, 30, b, out_dir=tmp), "sat")


def test_extension():
    import json
    from sat_search import Extension, solve_family, extend_search
    tmp = os.path.join(HERE, ".build", "sat_test")
    for b in BACKENDS:
        # Paley(13) is (3,5)-good; minus 1 vertex then +1 -> 13 again (sat); +2 -> 14 impossible
        r13 = cegar(3, 5, 13, 1, 13, 30, b, out_dir=tmp)
        rows = json.load(open(r13["witness_file"]))["rows"]
        from sat_search import induced_rows
        base = induced_rows(rows, range(12))
        _check(solve_family(Extension(base, 1), 3, 5, 30, b, out_dir=tmp), "sat")
        _check(solve_family(Extension(base, 2), 3, 5, 30, b, out_dir=tmp), "unsat")
        _check(solve_family(Extension(rows, 1), 3, 5, 30, b, out_dir=tmp), "unsat")
        assert extend_search(3, 5, rows, 2, 5, 30, b, out_dir=tmp) is None


def test_symmetry_breaking_sound():
    """Rotation + block-order symmetry breaking must never change SAT/UNSAT."""
    import random
    from sat_search import solve_family
    if "cadical195" not in BACKENDS:
        return
    rng = random.Random(7)
    checked = 0
    while checked < 40:
        k, m = rng.randint(2, 5), rng.randint(3, 7)
        n = rng.randint(max(3, k * m - 3), k * m)
        r, s = rng.choice([3, 4]), rng.choice([3, 4, 5])
        a = solve_family(BlockCirculant(k, m, n), r, s, 5, symmetry=False)["status"]
        b = solve_family(BlockCirculant(k, m, n), r, s, 5, symmetry=True)["status"]
        if "timeout" in (a, b):
            continue
        assert a == b, (r, s, n, k, m, a, b)
        checked += 1


def test_var_map_bijective():
    f = BlockCirculant(3, 7, 21)
    hit = {f.var_of_pair(u, v) for u in range(21) for v in range(u + 1, 21)}
    assert hit == set(range(1, f.nvars + 1))


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name, BACKENDS)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e)[:400])
    sys.exit(1 if fails else 0)

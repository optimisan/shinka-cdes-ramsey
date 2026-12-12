"""End-to-end tests for gen_evaluate.py on a small cell with known answers (R(3,5) = 14).
    python test_gen_evaluate.py"""

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _run(program_src: str, cells: str = "3,5,14", **env):
    import gen_evaluate
    d = tempfile.mkdtemp()
    prog = os.path.join(d, "gen.py")
    with open(prog, "w") as f:
        f.write(program_src)
    os.environ.update(RAMSEY_GEN_CELLS=cells, RAMSEY_GEN_CONFLICTS="20000", RAMSEY_GEN_MAX_SPECS="4",
                      RAMSEY_GEN_CPU="5", RAMSEY_EVAL_WORKERS="2", RAMSEY_GEN_SOLVE_CONFLICTS="3000000",
                      RAMSEY_CERTS=os.path.join(d, "certs.sqlite"))
    os.environ.update(env)
    return gen_evaluate.evaluate(prog, os.path.join(d, "out"))


def test_seed_generator_small_cell():
    src = open(os.path.join(HERE, "initial_generator.py")).read()
    metrics, correct, error = _run(src)
    per = metrics["private"]["per_rung"]
    assert correct, error
    assert per["R(3,5;12)"]["witness"] and per["R(3,5;13)"]["witness"], per
    assert not per["R(3,5;14)"]["witness"], per            # R(3,5) = 14: nothing on 14 vertices
    # 1*1 + 2*1 + 4*(partial credit < 0.6 at n = 14, where no graph exists)
    assert 3.0 <= metrics["combined_score"] < 3.0 + 4 * 0.6, metrics["combined_score"]
    assert abs(metrics["combined_score"] - 3.0 - 4 * per["R(3,5;14)"]["value"]) < 1e-3, per


def test_rung_value_rules():
    from gen_evaluate import UNSAT_CREDIT, near_credit, rung_value
    budget = lambda **k: dict(status="budget", **k)  # noqa: E731
    # handing back the given near miss (SAT echoes the hint) earns nothing
    assert rung_value([budget(start_violations=16, best_violations=None)], 16, 6)[0] == 0.0
    assert rung_value([budget(start_violations=16, best_violations=20)], 16, 6)[0] == 0.0
    # a strictly better own graph earns near credit, from SAT or from the program's own hint
    assert rung_value([budget(start_violations=16, best_violations=15)], 16, 6)[0] == near_credit(15)
    assert rung_value([budget(start_violations=12)], 16, 6)[0] == near_credit(12)
    # with nothing given (fresh store), any own graph counts
    assert rung_value([budget(best_violations=30)], None, 6)[0] == near_credit(30)
    # results from the store are not the program's own
    assert rung_value([budget(best_violations=3, cached=True)], 16, 6)[0] == 0.0
    # UNSAT: only new, non-trivial decisions count
    unsat = [dict(status="unsat", conflicts=5000), dict(status="unsat", conflicts=5000, cached=True),
             dict(status="unsat", conflicts=10), dict(status="unsat", conflicts=0, reason="fixed edges contain K_r")]
    value, parts = rung_value(unsat, 16, 6)
    assert parts["new_unsat"] == 1 and abs(value - UNSAT_CREDIT / 6) < 1e-12, parts


def test_crashing_generator_scores_zero():
    metrics, correct, error = _run("def generate(ctx):\n    raise RuntimeError('boom')\n")
    assert not correct and metrics["combined_score"] == 0.0 and "boom" in error


def test_invalid_spec_reported():
    src = ("def generate(ctx):\n"
           "    return [{'n': ctx.n, 'groups': [[(0, 1)]], 'label': 'bad'}]\n")
    metrics, correct, error = _run(src)
    assert correct, error                                   # an invalid spec scores nothing but is not a crash
    assert "invalid" in metrics["text_feedback"] and "bad" in metrics["text_feedback"]
    assert metrics["combined_score"] == 0.0


CALLBACK_GEN = """
import sp_lib

def generate(ctx):
    print("noise on stdout")                      # must not disturb the solve protocol
    left0 = ctx.solve_left()
    res = ctx.solve(sp_lib.block_circulant(1, ctx.n, ctx.n), conflicts=5000)
    left1 = ctx.solve_left()
    again = ctx.solve_many([sp_lib.block_circulant(1, ctx.n, ctx.n)] * 2)
    ctx.log(status=res["status"], charged=left0 - left1, left_after_cached=ctx.solve_left() - left1,
            cached=sum(bool(x.get("cached")) for x in again), has_graph=("graph" in res),
            seeds=len(ctx.seeds))
    return []
"""


def test_solve_callback():
    metrics, correct, error = _run(CALLBACK_GEN)
    assert correct, error
    per = metrics["private"]["per_rung"]
    # C13(1,5) is the circulant (3,5;13) graph: found through ctx.solve, verified, scored, and a seed for 14
    assert per["R(3,5;13)"]["witness"] and per["R(3,5;13)"]["solve_specs"] == 3, per["R(3,5;13)"]
    assert not per["R(3,5;14)"]["witness"]
    fb = metrics["text_feedback"]
    assert "'status': 'sat'" in fb and "'has_graph': True" in fb, fb
    assert "'cached': 2" in fb and "'left_after_cached': 0" in fb, fb     # the store answers repeats for free
    assert "'seeds': 1" in fb, fb                                          # witness at 13 seeds rung 14
    assert "ctx.solve:" in fb and "[solve]" in fb, fb
    charged = [int(x.split("'charged': ")[1].split(",")[0]) for x in fb.splitlines() if "'charged': " in x]
    assert all(1000 <= c <= 5000 for c in charged), charged                # minimum charge, per-call cap


def test_solve_callback_pool_exhausted():
    src = (
        "import sp_lib\n"
        "def generate(ctx):\n"
        "    a = ctx.solve(sp_lib.block_circulant(2, 7, ctx.n))\n"
        "    b = ctx.solve(sp_lib.block_circulant(2, 7, ctx.n))\n"
        "    c = ctx.solve(sp_lib.block_circulant(1, 14, ctx.n))\n"
        "    ctx.log(a=a['status'], b=b['status'], c=c['status'], left=ctx.solve_left())\n"
        "    return []\n")
    metrics, correct, error = _run(src, cells="3,5,14", RAMSEY_GEN_RUNGS="0", RAMSEY_GEN_SOLVE_CONFLICTS="1500")
    assert correct, error
    fb = metrics["text_feedback"]
    # a: 2x7 on 14 vertices is empty (charged >= 1000); b: same spec, answered by the store;
    # c: a new spec, but under 1000 conflicts are left
    assert "'a': 'unsat'" in fb and "'b': 'unsat'" in fb and "'c': 'skipped'" in fb, fb


def test_seed_generator_window_loop():
    src = open(os.path.join(HERE, "initial_generator.py")).read()
    metrics, correct, error = _run(src, cells="3,5,14", RAMSEY_GEN_RUNGS="0", RAMSEY_GEN_CPU="25",
                                   RAMSEY_GEN_SOLVE_CONFLICTS="60000")
    assert correct, error
    per = metrics["private"]["per_rung"]["R(3,5;14)"]
    assert per["solve_specs"] > 0 and not per["witness"], per              # R(3,5) = 14: windows all fail
    assert per["solve_conflicts"] <= 60000, per


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e)[:600])
    sys.exit(1 if fails else 0)

"""End-to-end tests of the Level 1 / Level 2 runners and evaluators on tiny cells.
Run: python -m pytest -q test_evaluate.py"""

import json
import math
import os
import textwrap

import pytest

import checker
import l1_evaluate
import l2_evaluate

PALEY17 = [1, 2, 4, 8]


def _prog(tmp_path, name, body):
    path = tmp_path / name
    path.write_text("# EVOLVE-BLOCK-START\n" + textwrap.dedent(body) + "# EVOLVE-BLOCK-END\n")
    return str(path)


def test_l1_valid_invalid_and_error(tmp_path, monkeypatch):
    monkeypatch.setenv("L1_INSTANCES", "4,4,17,2;4,3,17,1")
    monkeypatch.setenv("L1_CPU", "5")
    monkeypatch.setenv("L1_WORKERS", "1")
    monkeypatch.setattr(l1_evaluate, "WITNESS_DIR", str(tmp_path / "w"))
    prog = _prog(tmp_path, "paley.py", """
        def choose_connection_set(ctx):
            S = [d for d in range(1, ctx.p) if pow(d, (ctx.p - 1) // 2, ctx.p) == 1]
            assert ctx.kr_count(S) == 0 and ctx.residual_search(S, ctx.s - 1, limit=10**6).status == ("none" if ctx.s == 4 else "found")
            return S
        """)
    m, ok, err = l1_evaluate.evaluate(prog, str(tmp_path / "r1"))
    assert ok, err
    per = m["private"]["per_instance"]
    assert per["R(4,4) p=17"]["valid"] is True and per["R(4,4) p=17"]["value"] == 1.0
    assert per["R(4,3) p=17"]["valid"] is False and 0 < per["R(4,3) p=17"]["value"] < 0.5
    assert m["combined_score"] == pytest.approx(2.0 + per["R(4,3) p=17"]["value"], abs=1e-4)
    assert os.path.exists(tmp_path / "w" / "l1_r4_s4_p17.json")
    bad = _prog(tmp_path, "bad.py", "def choose_connection_set(ctx):\n    raise ValueError('boom')\n")
    m, ok, err = l1_evaluate.evaluate(bad, str(tmp_path / "r2"))
    assert not ok and "boom" in err and m["combined_score"] == 0


def test_l1_budget_uses_report(tmp_path, monkeypatch):
    monkeypatch.setenv("L1_INSTANCES", "4,4,17,1")
    monkeypatch.setenv("L1_CPU", "1")
    monkeypatch.setattr(l1_evaluate, "WITNESS_DIR", str(tmp_path / "w"))
    prog = _prog(tmp_path, "slow.py", """
        def choose_connection_set(ctx):
            ctx.report([1, 2, 4, 8])
            while True:
                pass
        """)
    m, ok, err = l1_evaluate.evaluate(prog, str(tmp_path / "r"))
    assert ok and m["private"]["per_instance"]["R(4,4) p=17"]["valid"] is True


def test_l2_extension_and_false_claim(tmp_path, monkeypatch):
    # base: Paley(17), (4,4)-good with alpha 3. For (4,5) one isolated vertex is a valid extension.
    wd = tmp_path / "w"
    wd.mkdir()
    (wd / "base.json").write_text(json.dumps({"r": 4, "s": 4, "p": 17, "sets": [{"S": PALEY17}]}))
    monkeypatch.setenv("L2_INSTANCES", "4,5,base.json,1")
    monkeypatch.setenv("L2_WITNESS_DIR", str(wd))
    monkeypatch.setenv("L2_CPU", "5")
    monkeypatch.setenv("L2_WORKERS", "1")
    monkeypatch.setattr(l2_evaluate, "WITNESS_DIR", str(tmp_path / "out"))
    prog = _prog(tmp_path, "ext.py", """
        def improve(ctx):
            b = ctx.bases[0]
            one = list(b.rows) + [0]
            # two isolated vertices: x, y + an independent 3-set of the base = independent 5-set
            two = list(b.rows) + [0, 0]
            return [{"rows": one, "base": b.name, "keep": list(range(b.n))},
                    {"rows": two, "base": b.name, "keep": list(range(b.n))}]
        """)
    m, ok, err = l2_evaluate.evaluate(prog, str(tmp_path / "r"))
    assert ok, err
    per = m["private"]["per_instance"]["R(4,5) from base.json"]
    assert per["n_valid"] == 18 and per["n_base"] == 17
    assert 1.0 < per["value"] < 1.9 and per["near_violations"] > 0


def test_l2_certified_claim_checked():
    rows = checker.circulant_rows(17, PALEY17)
    base = {"name": "B", "n": 17, "alpha": 3, "rows": [str(x) for x in rows]}
    good = {"rows": rows + [0], "base": "B", "keep": list(range(17))}
    cert, a, note = l2_evaluate._certified(good, {"B": base})
    assert cert == list(range(17)) and a == 3
    # a malformed claim (repeated base vertex) is ignored, not trusted
    bad = {"rows": rows + [0], "base": "B", "keep": [0, 0] + list(range(2, 17))}
    assert l2_evaluate._certified(bad, {"B": base})[0] == []
    # a false claim: the new graph's first 17 vertices are not the base (one edge removed)
    rows2 = list(rows)
    u, v = 0, 1
    rows2[u] &= ~(1 << v)
    rows2[v] &= ~(1 << u)
    false = {"rows": rows2, "base": "B", "keep": list(range(17))}
    assert l2_evaluate._certified(false, {"B": base})[0] == []


def test_l1_v2_scoring_and_trap_feedback(tmp_path, monkeypatch):
    # the empty connection set on 17 vertices: K4-free, alpha = 17 >= 2s for s = 4
    monkeypatch.setenv("L1_INSTANCES", "4,4,17,1")
    monkeypatch.setenv("L1_CPU", "5")
    monkeypatch.setenv("L1_SCORING", "v2")
    monkeypatch.setattr(l1_evaluate, "WITNESS_DIR", str(tmp_path / "w"))
    prog = _prog(tmp_path, "empty.py", "def choose_connection_set(ctx):\n    return []\n")
    m, ok, err = l1_evaluate.evaluate(prog, str(tmp_path / "r"))
    assert ok and m["private"]["scoring"] == "v2"
    assert "NEAR-BIPARTITE TRAP" in m["text_feedback"]
    f = 1 - 0.5 * math.log1p(1) / math.log1p(100_000)     # exactly one independent 17-set
    assert m["combined_score"] == pytest.approx(0.5 * f / (1 + 17 - 4), abs=1e-4)

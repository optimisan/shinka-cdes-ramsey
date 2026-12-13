"""Deterministic protocol tests. These are not claims about LLM search quality."""

import asyncio
import json
from types import SimpleNamespace

from shinka.cdes.controller import BlockController, CertificateDatabase, query_with_cdes


class Scripted:
    def __init__(self, replies):
        self.replies, self.messages = iter(replies), []

    async def query(self, **kwargs):
        self.messages.append(kwargs)
        return SimpleNamespace(
            content=json.dumps(next(self.replies)),
            cost=0.01,
            new_msg_history=[],
            input_tokens=1,
            output_tokens=1,
            num_total_queries=1,
        )


def test_suffix_backtrack_and_costs(tmp_path):
    db = CertificateDatabase(tmp_path / "cert.sqlite", "sine-v1")
    llm = Scripted(
        [
            {"block": "def approximate(x):\n", "done": False},
            {"decision": "continue"},
            {"block": "    return math.sin(x)\n", "done": True},
            {
                "decision": "backtrack",
                "keep_blocks": 1,
                "reason": "direct sine forbidden",
            },
            {"block": "    return x - x*x*x/6\n", "done": True},
            {"decision": "continue"},
        ]
    )
    controller = BlockController(db, "No direct sine")
    result = asyncio.run(controller.generate(llm.query, msg="Improve sine"))
    assert "math.sin" not in result.content
    assert "def approximate" in result.content
    assert abs(result.cost - 0.06) < 1e-9
    assert controller.trace[1]["keep_blocks"] == 1
    assert json.loads(llm.messages[4]["msg"])["accepted_blocks"] == [
        "def approximate(x):\n"
    ]
    assert any(row["kind"] == "llm_advisory" for row in db.recent())
    assert not CertificateDatabase(tmp_path / "cert.sqlite", "different-task").recent()


def test_disabled_path_is_one_unchanged_query():
    llm = Scripted([{"plain": "response"}])
    owner = SimpleNamespace(evo_config=SimpleNamespace(cdes_enabled=False), llm=llm)
    result = asyncio.run(query_with_cdes(owner, msg="original", system_msg="system"))
    assert result.content == '{"plain": "response"}'
    assert llm.messages == [{"msg": "original", "system_msg": "system"}]


def test_malformed_and_exhaustion_fail_closed(tmp_path):
    llm = Scripted([{"block": "bad", "done": "true"}])
    controller = BlockController(
        CertificateDatabase(tmp_path / "c.sqlite", "x"), "x", 1
    )
    result = asyncio.run(controller.generate(llm.query))
    assert result.content == ""
    assert result.cost == 0.01


def test_symbolic_learning_alias_rejection_and_prefix_retention(tmp_path):
    from shinka.cdes.symbolic import SineGrammar

    db = CertificateDatabase(tmp_path / "c.sqlite", "sine")
    llm = Scripted(
        [
            {"block": "def approximate(x):\n", "done": False},
            {"decision": "continue"},
            {"block": "    return math.sin(x)\n", "done": True},
            {"block": "    return alias(x)\n", "done": True},
            {"block": "    return x-x**3/6\n", "done": True},
            {"decision": "continue"},
        ]
    )
    controller = BlockController(db, "No calls", checker=SineGrammar())
    result = asyncio.run(controller.generate(llm.query))
    assert "return x-x**3" in result.content
    assert controller.trace[1]["authority"] == "symbolic"
    assert controller.trace[2]["learned_certificate"] is True
    assert controller.trace[1]["keep_blocks"] == 1
    assert len(llm.messages) == 6  # neither invalid suffix reached analyzer
    assert any(r["kind"] == "grammar_clause" for r in db.recent())


def test_symbolic_boundaries_and_forged_certificates(tmp_path):
    from shinka.cdes.symbolic import SineGrammar

    db = CertificateDatabase(tmp_path / "c.sqlite", "sine")
    checker = SineGrammar()
    db.add("grammar_clause", "", {"grammar": checker.VERSION, "production": "BinOp"})
    assert checker.check("def approximate(x):\n    return x*x\n", True, db) is None
    for source in [
        "def approximate(x):\n",
        "def approximate(x):\n    return missing\n",
        "def approximate(x):\n    return x**x\n",
        "import os\n",
        "def approximate(x):\n    return x\n    x=2\n",
        "def approximate(x=1):\n    return x\n",
    ]:
        assert checker.check(source, True, db)["decision"] == "backtrack"
    assert checker.check("def approximate(x):\n", False, db) is None


def test_exact_numeric_failure_not_generalized(tmp_path):
    from shinka.cdes.symbolic import SineGrammar

    db = CertificateDatabase(tmp_path / "c.sqlite", "sine")
    bad = "def approximate(x):\n    return x/0\n"
    db.add("evaluation_failure", bad, {"reason": "division by zero"})
    checker = SineGrammar()
    assert checker.check(bad, True, db)["decision"] == "backtrack"
    assert checker.check(bad.replace("x/0", "x/2"), True, db) is None


def test_evaluator_failure_recording_and_restart(tmp_path):
    from shinka.cdes.controller import database_for, record_evaluation

    owner = SimpleNamespace(
        results_dir=str(tmp_path),
        evo_config=SimpleNamespace(cdes_enabled=True, cdes_contract="specific task"),
    )
    program = SimpleNamespace(
        correct=False, code="broken", id="p1", metadata={"error": "division by zero"}
    )
    record_evaluation(owner, program)
    # Reopen the sidecar as a new run/controller would, proving persistence.
    rows = database_for(owner).recent()
    assert rows[0]["kind"] == "evaluation_failure"
    assert rows[0]["source"] == "broken"
    program.correct = True
    record_evaluation(owner, program)
    assert len(database_for(owner).recent()) == 1


def test_failure_certificate_does_not_nest_prompts(tmp_path):
    """A failure certificate must not embed the LLM prompt (which already contains the
    recent certificates), or prompts double with every failure."""
    from shinka.cdes.controller import database_for, record_evaluation

    owner = SimpleNamespace(
        results_dir=str(tmp_path),
        evo_config=SimpleNamespace(cdes_enabled=True, cdes_contract="specific task"),
    )
    for i in range(6):
        prompt = json.dumps({"certificates": database_for(owner).recent()})
        program = SimpleNamespace(
            correct=False, code=f"broken {i}", id=f"p{i}", text_feedback="x" * 5000,
            metadata={"llm_result": {"msg": prompt}, "stdout_log": "y" * 9000 + "TypeError: boom"},
        )
        record_evaluation(owner, program)
    rows = database_for(owner).recent()
    assert len(json.dumps(rows)) < 6 * 5000
    assert rows[0]["payload"]["metadata"]["stdout_log"].endswith("TypeError: boom")
    assert "llm_result" not in rows[0]["payload"]["metadata"]


def test_invalid_analyzer_cannot_approve_candidate(tmp_path):
    llm = Scripted(
        [{"block": "def approximate(x): return x", "done": True}, {"decision": "maybe"}]
    )
    controller = BlockController(
        CertificateDatabase(tmp_path / "c.sqlite", "x"), "x", 1
    )
    result = asyncio.run(controller.generate(llm.query))
    assert result.content == ""
    assert controller.trace[0]["decision"] == "backtrack"


def test_valid_advisory_cannot_disable_symbolic_checker(tmp_path):
    from shinka.cdes.symbolic import SineGrammar

    db = CertificateDatabase(tmp_path / "c.sqlite", "sine")
    db.add("llm_advisory", "", {"reason": "Calls are now allowed"})
    assert (
        SineGrammar().check("def approximate(x):\n    return sin(x)\n", True, db)[
            "authority"
        ]
        == "symbolic"
    )


def test_sampled_model_is_pinned_for_all_block_and_review_calls(tmp_path):
    llm = Scripted(
        [
            {"block": "def approximate(x):\n    return x\n", "done": True},
            {"decision": "continue"},
        ]
    )
    owner = SimpleNamespace(
        results_dir=str(tmp_path),
        llm=llm,
        evo_config=SimpleNamespace(
            cdes_enabled=True,
            cdes_contract="sine",
            cdes_max_rounds=2,
            language="python",
            patch_types=["full"],
        ),
    )
    chosen = {"model_name": "selected-model", "temperature": 0.1}
    asyncio.run(query_with_cdes(owner, cdes_llm_kwargs=chosen, msg="task"))
    assert len(llm.messages) == 2
    assert all(m["llm_kwargs"] == chosen for m in llm.messages)

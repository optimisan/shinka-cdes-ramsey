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
        return SimpleNamespace(content=json.dumps(next(self.replies)), cost=0.01,
                               new_msg_history=[], input_tokens=1, output_tokens=1,
                               num_total_queries=1)


def test_suffix_backtrack_and_costs(tmp_path):
    db = CertificateDatabase(tmp_path / "cert.sqlite", "sine-v1")
    llm = Scripted([
        {"block": "def approximate(x):\n", "done": False},
        {"decision": "continue"},
        {"block": "    return math.sin(x)\n", "done": True},
        {"decision": "backtrack", "keep_blocks": 1, "reason": "direct sine forbidden"},
        {"block": "    return x - x*x*x/6\n", "done": True},
        {"decision": "continue"},
    ])
    controller = BlockController(db, "No direct sine")
    result = asyncio.run(controller.generate(llm.query, msg="Improve sine"))
    assert "math.sin" not in result.content
    assert "def approximate" in result.content
    assert abs(result.cost - .06) < 1e-9
    assert controller.trace[1]["keep_blocks"] == 1
    assert json.loads(llm.messages[4]["msg"])["accepted_blocks"] == ["def approximate(x):\n"]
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
    controller = BlockController(CertificateDatabase(tmp_path / "c.sqlite", "x"), "x", 1)
    result = asyncio.run(controller.generate(llm.query))
    assert result.content == ""
    assert result.cost == .01

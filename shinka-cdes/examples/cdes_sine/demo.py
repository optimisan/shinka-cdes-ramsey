"""Small CDES walkthrough using Shinka's unchanged sine evaluator.

Default mode deliberately scripts a forbidden sine call to test backtracking.
--live uses a real OpenRouter model for both generation and conflict analysis.
Neither mode is a statistical study of search quality or a performance claim.
"""

import argparse
import asyncio
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import urllib.request

from shinka.cdes.controller import BlockController, CertificateDatabase

CONTRACT = "Implement approximate(x) for sine on [-pi,pi]. No imports or function calls. Use only x, finite numeric constants, assignments, return, +, -, *, / and nonnegative integer powers. No external state. Minimize approximation error."
EXAMPLE = Path(__file__).resolve().parents[1] / "sine_approx_headless"


class ScriptedClient:
    """Deterministic fault injection. Clearly distinguished from real model calls."""

    def __init__(self, enforce=False):
        replies = [
            {"block": "def approximate(x):\n", "done": False},
            {"decision": "continue"},
            {"block": "    return math.sin(x)\n", "done": True},
            {
                "decision": "backtrack",
                "keep_blocks": 1,
                "reason": "direct sine call violates contract",
            },
            {"block": "    return x-x**3/6+x**5/120-x**7/5040\n", "done": True},
            {"decision": "continue"},
        ]
        if enforce:
            # Symbolic checking intercepts these before the LLM reviewer runs.
            # The second spelling is a new program but the learned Call
            # production certificate applies to both.
            replies = (
                replies[:3]
                + [
                    {"block": "    return disguised_sine(x)\n", "done": True},
                ]
                + replies[4:]
            )
        self.replies = iter(replies)

    async def query(self, **kwargs):
        return SimpleNamespace(
            content=json.dumps(next(self.replies)),
            cost=0.0,
            new_msg_history=[],
            num_total_queries=1,
        )


class OpenRouterClient:
    """A bounded live protocol adapter. Credentials are read only from the environment.

    One request per callback, no retries. Prompts and responses are saved without
    HTTP headers. The CLI limits rounds and tokens, not a guaranteed dollar cap.
    """

    def __init__(self, model):
        self.model, self.records = model, []

    async def query(self, **kwargs):
        messages = [
            {"role": "system", "content": kwargs.get("system_msg", "")},
            {"role": "user", "content": kwargs.get("msg", "")},
        ]

        def request():
            payload = dict(
                model=self.model, messages=messages, max_tokens=700, temperature=0
            )
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"],
                },
            )
            with urllib.request.urlopen(req, timeout=60) as response:
                return json.load(response)

        data = await asyncio.to_thread(request)
        usage = data.get("usage", {})
        content = data["choices"][0]["message"]["content"]
        self.records.append(
            dict(messages=messages, content=content, usage=usage, model=self.model)
        )
        return SimpleNamespace(
            content=content,
            cost=usage.get("cost", 0),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            num_total_queries=1,
            new_msg_history=[],
        )


def evaluator():
    spec = importlib.util.spec_from_file_location(
        "sine_evaluator", EXAMPLE / "evaluate.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def main(args):
    args.output.mkdir(parents=True, exist_ok=True)
    db = CertificateDatabase(args.output / "certificates.sqlite", CONTRACT)
    client = OpenRouterClient(args.model) if args.live else ScriptedClient(args.enforce)
    checker = None
    if args.enforce:
        from shinka.cdes.symbolic import SineGrammar

        checker = SineGrammar()
    controller = BlockController(db, CONTRACT, max_rounds=6, checker=checker)
    query = client.query
    if args.inject_failure:
        if not args.live:
            raise ValueError("--inject-failure requires --live")
        injected = iter(
            ["def approximate(x: float) -> float:\n", "    return math.sin(x)\n"]
        )
        count = 0

        async def query(**kwargs):
            # Test the REAL reviewer and subsequent REAL repair generation,
            # while clearly labelling the faulty prefix as an injected input.
            nonlocal count
            if kwargs["system_msg"].startswith("Generate") and count < 2:
                count += 1
                return SimpleNamespace(
                    content=json.dumps(dict(block=next(injected), done=count == 2)),
                    cost=0,
                    num_total_queries=0,
                    new_msg_history=[],
                )
            return await client.query(**kwargs)

    response = await controller.generate(
        query, msg="Improve the seed program:\n" + (EXAMPLE / "initial.py").read_text()
    )
    if not response.content:
        raise RuntimeError("Generation exhausted; inspect certificate database")
    source = response.content.split("```python\n", 1)[1].rsplit("```", 1)[0]
    candidate = args.output / "candidate.py"
    candidate.write_text(source)
    metrics, correct, error = evaluator()._evaluate(str(candidate))
    seed_metrics, seed_correct, _ = evaluator()._evaluate(str(EXAMPLE / "initial.py"))
    if not correct:
        db.add("evaluation_failure", source, {"reason": error})
    result = dict(
        mode="live" if args.live else "scripted",
        enforcement=args.enforce,
        correct=correct,
        error=error,
        fault_injected=args.inject_failure,
        seed_score=seed_metrics["combined_score"],
        candidate_score=metrics["combined_score"],
        metrics=metrics,
        trace=controller.trace,
        cost=response.cost,
        model=args.model if args.live else None,
    )
    (args.output / "result.json").write_text(json.dumps(result, indent=2))
    if args.live:
        (args.output / "requests.json").write_text(json.dumps(client.records, indent=2))
    print(json.dumps(result, indent=2))
    assert correct and seed_correct


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--inject-failure", action="store_true")
    parser.add_argument("--model", default="qwen/qwen3-coder")
    asyncio.run(main(parser.parse_args()))

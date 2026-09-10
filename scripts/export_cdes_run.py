"""Export reproducible, credential-free evidence from an actual Shinka run."""

import argparse
import json
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.run / "programs.sqlite") as db:
        rows = db.execute(
            "SELECT generation,correct,combined_score,code,metadata FROM programs ORDER BY generation"
        ).fetchall()
    programs = []
    for generation, correct, score, code, metadata in rows:
        data = json.loads(metadata)
        filename = f"generation_{generation}.py"
        (args.output / filename).write_text(code)
        programs.append(
            dict(
                generation=generation,
                correct=bool(correct),
                score=score,
                code_file=filename,
                model=data.get("model_name"),
                api_cost=data.get("api_costs", 0),
                provider_calls=data.get("llm_result", {}).get("num_total_queries", 0),
            )
        )
    with sqlite3.connect(args.run / "certificates.sqlite") as db:
        certificates = [
            dict(scope=s, kind=k, source=src, payload=json.loads(p))
            for s, k, src, p in db.execute(
                "SELECT scope,kind,source,payload FROM certificates ORDER BY id"
            )
        ]
    summary = dict(
        programs=programs,
        certificates=certificates,
        assurance="Actual Shinka runner, finite sine evaluator, not a correctness proof or ablation",
    )
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(programs, indent=2))


if __name__ == "__main__":
    main()

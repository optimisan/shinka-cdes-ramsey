"""Run the actual Shinka database/selection/mutation/evaluation loop with CDES.

Use --enforce for the symbolic grammar, otherwise only LLM conflict analysis.
OPENROUTER_API_KEY must be supplied in the environment. This tiny smoke run is
not an ablation. One model and serial proposals simplify cost attribution.
"""

import argparse
from pathlib import Path

from shinka.core import EvolutionConfig, ShinkaEvolveRunner
from shinka.database import DatabaseConfig
from shinka.launch import LocalJobConfig

from demo import CONTRACT, EXAMPLE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--generations", type=int, default=2)
    args = parser.parse_args()
    config = EvolutionConfig(
        cdes_enabled=True,
        cdes_contract=CONTRACT,
        cdes_max_rounds=6,
        cdes_symbolic="sine_polynomial" if args.enforce else "",
        task_sys_msg=CONTRACT,
        patch_types=["full"],
        patch_type_probs=[1.0],
        num_generations=args.generations,
        max_patch_attempts=1,
        max_patch_resamples=1,
        max_novelty_attempts=1,
        llm_models=["openrouter/qwen/qwen3-coder"],
        llm_dynamic_selection="fixed",
        llm_kwargs={"temperatures": [0.0], "max_tokens": 700},
        embedding_model=None,
        meta_rec_interval=None,
        max_api_costs=0.5,
        init_program_path=str(EXAMPLE / "initial.py"),
        results_dir=str(args.output),
    )
    database = DatabaseConfig(
        db_path="evolution_db.sqlite",
        num_islands=1,
        archive_size=4,
        num_archive_inspirations=0,
        num_top_k_inspirations=0,
    )
    runner = ShinkaEvolveRunner(
        evo_config=config,
        db_config=database,
        job_config=LocalJobConfig(eval_program_path=str(EXAMPLE / "evaluate.py")),
        max_evaluation_jobs=1,
        max_proposal_jobs=1,
        max_db_workers=1,
        verbose=False,
    )
    runner.run()


if __name__ == "__main__":
    main()

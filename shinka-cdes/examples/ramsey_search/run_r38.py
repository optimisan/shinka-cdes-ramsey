#!/usr/bin/env python3
"""R(3,8) GRAPH-SEARCH EVOLUTION (the early experiment, rebuilt): the LLM evolves construct_graph;
r38_evaluate.py scores 1/(1+violations) with optional failure feedback.

    python run_r38.py --config_path r38_heurica.yaml
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import yaml

from shinka.core import EvolutionConfig, ShinkaEvolveRunner
from shinka.database import DatabaseConfig
from shinka.launch import LocalJobConfig

HERE = Path(__file__).resolve().parent

TASK_SYS_MSG = """You are an expert in combinatorial search and Ramsey theory.

You are evolving construct_graph(n, r, s, seed, time_budget): it must return a graph on n = 27 vertices (a list of n ints; bit j of row i means edge i-j; symmetric, no self-loops) with NO triangle and NO independent set of size 8. Such a graph exists (R(3,8) = 28), so a perfect score of 1.0 is achievable. Score = 1 / (1 + violations), violations = number of triangles + number of independent 8-sets. You have up to time_budget seconds of wall time; use them.

Useful facts: in a triangle-free graph every vertex's neighbourhood is an independent set, so every degree must be at most 7; good graphs are close to 7-regular. Strong methods: local search / tabu search / simulated annealing over edge flips that keep the graph triangle-free while reducing independent 8-sets; incremental violation counting with bitsets; restarts; circulant or Cayley-graph starting points. Feedback (when given) lists how many violations the graph had and examples of violating sets: use it."""

CONTRACT = """Task contract: evolve construct_graph(n, r, s, seed, time_budget).
1. Keep the EVOLVE-BLOCK markers and the signature.
2. Return a list of n Python ints (adjacency bitmasks), symmetric, with no self-loops.
3. Finish within time_budget seconds (check time.time()). Standard library only; no files, network, threads or processes.
4. Do not hard-code a known adjacency matrix or graph6 string; the program must search."""


def main(config_path: str) -> None:
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    for key, val in (config.get("r38_env") or {}).items():
        if key == "RAMSEY_CERTS" and not os.path.isabs(str(val)):
            val = HERE / str(val)
        os.environ[str(key)] = str(val)
    ev = config["evo_config"]
    ev["task_sys_msg"] = TASK_SYS_MSG
    ev["cdes_contract"] = CONTRACT
    ev["init_program_path"] = str(HERE / ev.get("init_program_path", "initial_r38.py"))
    ev["results_dir"] = str(HERE / ev.get("results_dir", "results/results_r38"))
    runner = ShinkaEvolveRunner(
        evo_config=EvolutionConfig(**ev),
        job_config=LocalJobConfig(eval_program_path=str(HERE / "r38_evaluate.py"),
                                  time=config.get("eval_time_limit", "00:10:00")),
        db_config=DatabaseConfig(**config["db_config"]),
        max_evaluation_jobs=config.get("max_evaluation_jobs"),
        max_proposal_jobs=config.get("max_proposal_jobs"),
        max_db_workers=config.get("max_db_workers"),
        debug=False,
        verbose=True,
    )
    runner.run()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config_path", default="r38_heurica.yaml")
    main(ap.parse_args().config_path)

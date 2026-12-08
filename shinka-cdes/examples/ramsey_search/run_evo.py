#!/usr/bin/env python3
"""CDES-enabled evolution of Ramsey SEARCH ALGORITHMS (solver evolution, not graph evolution).

Same runner structure as ramsey_number-3-8/run_evo.py; what changes is the task message,
the CDES contract, the evaluator (multi-instance suite) and the seed program (a solver).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from shinka.core import EvolutionConfig, ShinkaEvolveRunner
from shinka.database import DatabaseConfig
from shinka.launch import LocalJobConfig

HERE = Path(__file__).resolve().parent

SEARCH_TASK_SYS_MSG = """You are an expert in combinatorial search (SAT/CSP local search, CDCL, tabu search, simulated annealing) and in Ramsey theory.

You are evolving a SEARCH ALGORITHM, solve(task, ctx), not a particular graph. The evaluator runs your solver on a suite of Ramsey instances you do not see: for each instance (r, s, n) find a graph on n vertices with no K_r and no independent set of size s. Some instances are "extension" instances: vertices 0..m-1 must induce a given graph task.base exactly (randomly relabelled each time), and only pairs touching a vertex >= m may be chosen. Instances come from several families (R(3,k) for several k, R(4,4), R(4,5), ...), several sizes up to the extremal ones, and several seeds. Each run has a CPU budget (task.budget seconds); when it is spent your solver is interrupted, so call ctx.report(adj) whenever you improve.

Score: for each instance, 1 + 0.5*(1 - cpu_used/budget) if solved, else up to 0.4 partial credit that grows as the number of violations (K_r + I_s) of your best graph falls. Instances are tier-weighted (bigger, near-extremal ones count more) and a held-out set of different families is scored too. Hard-coding graphs or instance-specific constants does not generalise and will score poorly on held-out and re-randomised instances.

SAT view that is useful: each r-subset is a clause "not all pairs are edges" and each s-subset is a clause "not all pairs are non-edges". Ideas known to matter:
- incremental bookkeeping of violations per pair (delta of flipping uv = #(r-2)-cliques in common neighbourhood vs #(s-2)-independent sets in common non-neighbourhood),
- clause weighting (SAPS/PAWS/probSAT style), tabu tenure, noise, plateau moves, restarts,
- structural restrictions with fallback (circulant / block-circulant / Cayley graphs; vertex transitivity reduces checks to one vertex),
- for r = 3 keep the graph triangle-free and only fight independent sets (new neighbourhoods must be independent sets hitting all (s-1)-independent sets: a hitting-set / exact-cover subproblem),
- for extension instances, solve the free vertices with a small exact search (DFS with propagation) when few are free,
- budget portfolios: split time between strategies adaptively, abandon a strategy that is not progressing.

Use only the Python standard library; single-threaded; no file or network access. Graphs are bitmask adjacency rows: adj[u] has bit v set iff uv is an edge."""

CDES_CONTRACT = """Task contract: evolve solve(task, ctx) — a general Ramsey graph SEARCH ALGORITHM.

Hard requirements:
1. Preserve the EVOLVE-BLOCK markers and the signature solve(task, ctx); keep everything outside the block unchanged.
2. Work for any r >= 3, s >= 3, n up to ~45, and any fixed prefix task.base of size task.m (including m == 0). Never modify pairs inside the prefix.
3. Return a list of task.n int bitmask rows (symmetric, no self-loops, bits < 2^n) or None; never return a malformed graph.
4. Respect the CPU budget via ctx.time_left(); report improvements with ctx.report(adj). Do not catch BaseException.
5. No hard-coded adjacency matrices, graph6 strings or lookup tables keyed on (r, s, n); no imports beyond the standard library; no threads, processes, files or network.
6. Seed all randomness from task.seed.

Failure-context policy:
- Evaluator feedback lists per-instance status, violations split into K_r vs I_s, solver stats you logged with ctx.log, and stagnation diagnoses. Treat these as conflict evidence: e.g. "I_s dominate" means the search is too sparse or poorly spread; "stagnation" means the move/weighting scheme plateaus; a crash on one instance invalidates the whole solver.
- If a strategy repeatedly fails on the same tier, change the algorithmic idea (move rule, weighting, structure, exact sub-solver), not just constants.
"""


def main(config_path: str) -> None:
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    config["evo_config"]["task_sys_msg"] = SEARCH_TASK_SYS_MSG
    config["evo_config"]["cdes_contract"] = CDES_CONTRACT
    init_program = config["evo_config"].get("init_program_path", "initial.py")
    config["evo_config"]["init_program_path"] = str(HERE / init_program)
    if config["evo_config"].get("results_dir"):
        config["evo_config"]["results_dir"] = str(HERE / config["evo_config"]["results_dir"])

    evo_config = EvolutionConfig(**config["evo_config"])
    db_config = DatabaseConfig(**config["db_config"])
    job_config = LocalJobConfig(
        eval_program_path=str(HERE / "evaluate.py"),
        time=config.get("eval_time_limit", "00:15:00"),
    )

    runner = ShinkaEvolveRunner(
        evo_config=evo_config,
        job_config=job_config,
        db_config=db_config,
        max_evaluation_jobs=config.get("max_evaluation_jobs"),
        max_proposal_jobs=config.get("max_proposal_jobs"),
        max_db_workers=config.get("max_db_workers"),
        debug=False,
        verbose=True,
    )
    runner.run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CDES evolution of Ramsey search algorithms")
    parser.add_argument("--config_path", type=str, default="cdes_solver.yaml")
    args = parser.parse_args()
    main(args.config_path)

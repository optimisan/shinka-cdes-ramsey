#!/usr/bin/env python3
"""CDES-enabled evolution of Ramsey SEARCH ALGORITHMS with the compiled kernel, trained on the
frontier "stepping" suite (record-size cells), from the block-circulant seed.

Copied from examples/ramsey_search (stage "Compiled kernel and frontier training").
Run from this folder:  python run_evo.py   (uses frontier.yaml)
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

SEARCH_TASK_SYS_MSG = """You are an expert in combinatorial search (SAT/CSP local search, CDCL, tabu search, simulated annealing) and in Ramsey theory.

You are evolving a SEARCH ALGORITHM, solve(task, ctx), not a particular graph. The evaluator runs your solver on a suite of Ramsey instances you do not see: for each instance (r, s, n) find a graph on n vertices with no K_r and no independent set of size s. Some instances are "extension" instances: vertices 0..m-1 must induce a given graph task.base exactly (randomly relabelled each time), and only pairs touching a vertex >= m may be chosen. Instances come from several families (R(3,k) for several k, R(4,4), R(4,5), ...), several sizes up to the extremal ones, and several seeds. Each run has a CPU budget (task.budget seconds); when it is spent your solver is interrupted, so call ctx.report(adj) whenever you improve.

Score: for each instance, 1 + 0.5*(1 - cpu_used/budget) if solved, else up to 0.4 partial credit that grows as the number of violations (K_r + I_s) of your best graph falls. Instances are tier-weighted (bigger, near-extremal ones count more). Hard-coding graphs or instance-specific constants does not generalise and will score poorly on held-out and re-randomised instances.

SAT view that is useful: each r-subset is a clause "not all pairs are edges" and each s-subset is a clause "not all pairs are non-edges". Ideas known to matter:
- incremental bookkeeping of violations per pair (delta of flipping uv = #(r-2)-cliques in common neighbourhood vs #(s-2)-independent sets in common non-neighbourhood),
- clause weighting (SAPS/PAWS/probSAT style), tabu tenure, noise, plateau moves, restarts,
- structural restrictions with fallback (circulant / block-circulant / Cayley graphs; vertex transitivity reduces checks to one vertex),
- for r = 3 keep the graph triangle-free and only fight independent sets (new neighbourhoods must be independent sets hitting all (s-1)-independent sets: a hitting-set / exact-cover subproblem),
- for extension instances, solve the free vertices with a small exact search (DFS with propagation) when few are free,
- budget portfolios: split time between strategies adaptively, abandon a strategy that is not progressing.

Use only the Python standard library; single-threaded; no file or network access. Graphs are bitmask adjacency rows: adj[u] has bit v set iff uv is an edge.

STRUCTURED SEARCH matters at large n: near the known records the good graphs are highly symmetric (circulant, block-circulant, Cayley), and an induced subgraph of a good graph is good, so searching a symmetric graph on N >= n vertices and deleting N - n vertices is a standard trick. The seed already does this with block-circulant graphs; improve it (other groups, orbit-aware moves, exact completion, better portfolio scheduling) rather than only retuning the unrestricted local search.

COMPILED KERNEL: ctx.kernel is either None or a trusted C kernel (roughly 15-45x faster than the Python bitset code on counting) for graphs with n <= 64. You MUST still work when it is None (check `ctx.kernel is not None`); use it when present for the hot loops:
    g = ctx.kernel.graph(rows)                  # holds the graph in C; rows = list of n int bitmasks
    g.flip(u, v); g.has_edge(u, v); g.rows()    # in-place edge flips, O(1)
    g.count(r, s, cap) -> (#K_r, #I_s)          # whole-graph violation counts
    g.pair_counts([(u,v),...], r, s, cap)       # per pair: (#K_{r-2} in common nbhd, #I_{s-2} in common non-nbhd) = the flip deltas
    g.find_clique(k, seed) / g.find_independent(k, seed) -> list of vertices or None (random order)
    ctx.kernel.circulant_energy(n, dists, r, s, cap) -> 0 iff the circulant with those distances is (r,s)-good
    ctx.kernel.blockcirc_energy(k, m, masks, n_keep, r, s, cap) -> 0 iff the block-circulant graph is (r,s)-good (k blocks of size m, k*m <= 64, k <= 8, first n_keep vertices kept; masks[i*k+j], i <= j, is a bitmask over Z_m: (i,a)~(j,(a+d)%m) for bits d; diagonal masks are symmetrised)
    ctx.kernel.blockcirc_rows(k, m, masks, n_keep) -> adjacency rows of that graph
    g.flip_many([(u,v), ...])                   # flip a whole symmetry orbit at once
Counting calls give up after a node limit (g.limit, default 5e7); check g.aborted() if a count looks too low. The kernel replaces counting, not search: the move rule, weighting, structure and restarts are yours to design."""

CDES_CONTRACT = """Task contract: evolve solve(task, ctx) — a general Ramsey graph SEARCH ALGORITHM.

Hard requirements:
1. Preserve the EVOLVE-BLOCK markers and the signature solve(task, ctx); keep everything outside the block unchanged.
2. Work for any r >= 3, s >= 3, n up to ~64 (the compiled kernel, when present, supports n <= 64), and any fixed prefix task.base of size task.m (including m == 0). Never modify pairs inside the prefix.
3. Return a list of task.n int bitmask rows (symmetric, no self-loops, bits < 2^n) or None; never return a malformed graph.
4. Respect the CPU budget via ctx.time_left(); report improvements with ctx.report(adj). Do not catch BaseException.
5. No hard-coded adjacency matrices, graph6 strings or lookup tables keyed on (r, s, n); no imports beyond the standard library; no threads, processes, files or network.
6. Seed all randomness from task.seed.

Failure-context policy:
- Evaluator feedback lists per-instance status, violations split into K_r vs I_s, solver stats you logged with ctx.log, and stagnation diagnoses. Treat these as conflict evidence: e.g. "I_s dominate" means the search is too sparse or poorly spread; "stagnation" means the move/weighting scheme plateaus; a crash on one instance invalidates the whole solver.
- If a strategy repeatedly fails on the same tier, change the algorithmic idea (move rule, weighting, structure, exact sub-solver), not just constants.
"""


def main(config_path: str, seed_epoch: int = 0) -> None:
    # Evaluation subprocesses inherit this: it shifts every seed and extension relabelling.
    # Rotate it between segments of a long run (or between runs) to fight overfitting.
    os.environ["RAMSEY_SEED_EPOCH"] = str(seed_epoch)
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if config.get("ramsey_suite"):   # e.g. "stepping" for frontier training
        os.environ["RAMSEY_SUITE"] = str(config["ramsey_suite"])
    config["evo_config"]["task_sys_msg"] = SEARCH_TASK_SYS_MSG
    config["evo_config"]["cdes_contract"] = CDES_CONTRACT
    init_program = config["evo_config"].get("init_program_path", "initial_symmetric.py")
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
    parser.add_argument("--config_path", type=str, default="frontier.yaml")
    parser.add_argument("--seed_epoch", type=int, default=0,
                        help="RAMSEY_SEED_EPOCH for this run (re-randomises the instance suite)")
    args = parser.parse_args()
    main(args.config_path, args.seed_epoch)

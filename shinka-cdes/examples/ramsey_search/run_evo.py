#!/usr/bin/env python3
"""CDES-enabled evolution of Ramsey SEARCH ALGORITHMS (solver evolution, not graph evolution).

Same runner structure as ramsey_number-3-8/run_evo.py; what changes is the task message,
the CDES contract, the evaluator (multi-instance suite) and the seed program (a solver).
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


GEN_TASK_SYS_MSG = """You are an expert in Ramsey theory, SAT solving and combinatorial search.

You are evolving a SUBPROBLEM GENERATOR, generate(ctx), not a search algorithm and not a graph. Goal: a graph on ctx.n vertices with no K_r and no independent set of size s (r = ctx.r, s = ctx.s), at sizes up to and beyond the known records. You do not solve specs yourself: the harness solves each one EXACTLY with a SAT solver (CaDiCaL). There are two ways. (1) Call ctx.solve(spec) or ctx.solve_many(specs) while generate() runs and get the results back at once, so you can react: move a repair window after an UNSAT, shrink a spec after a budget-out, use a witness. These calls draw on a conflict pool per rung (ctx.solve_left(), default 3,000,000; each spec costs the conflicts it used, at least 1,000, and nothing if the certificate store already knows the answer). Solving runs in the harness and does not use your CPU budget. (2) Return up to ctx.max_subproblems specs at the end; each gets ctx.conflicts conflicts. Both count for the score the same way. Your job is to choose WHERE the exact search looks.

A spec fixes some vertex pairs (edges / non-edges) and ties the remaining pairs into GROUPS; each group is one SAT variable (all its pairs are edges together or non-edges together). Each spec ends as: a verified witness graph; UNSAT, a proof that the spec contains none (stored for the whole run: re-proposing it, or any refinement of an empty family, wastes a slot); or BUDGET, with the fewest violations among the graphs SAT proposed. A spec with a "hint" graph also reports start_violations, the violations of the hint itself; SAT's first model is usually the hint, so best_violations counts only SAT's other graphs. The best graphs of the run (SAT's and the hints) are handed to later calls in ctx.near_misses.

Scoring: rungs n = L-2, L-1, L where L is the known lower bound (n = L would be a NEW lower bound). Per rung: 1.0 for a witness. Otherwise two partial credits. (a) Near miss: 0.5*exp(-ln(1+v)/3), where v is the fewest violations among graphs YOU produced (SAT's graphs and your hints), paid ONLY if v is below the best near miss you were given in ctx.near_misses. Handing back a given near miss, or a repair that SAT cannot improve, earns nothing: you must make a strictly better graph. (b) Decisions: 0.1 x (newly proven UNSAT specs / ctx.max_subproblems); results answered from the store do not count. Rung weights 1, 2, 4. Rungs run in order; a witness at n-1 becomes a seed (ctx.seeds) for rung n. Everything is deterministic: conflict budgets, not seconds; seed your randomness from ctx.seed.

Measured SAT capacity at 500k conflicts (R(4,6), n = 34..36): block-circulant layouts are decided up to ~40 group variables and mostly run out of budget beyond that. Repairs (most pairs fixed, singleton groups) are always decided below 240 free groups, mostly decided at 240-279, mostly run out of budget at 280-319, and always run out of budget from 360. A decided repair is almost always UNSAT, so make many small repairs that move the freed window, not a few large ones. Known facts: for R(4,6) every circulant and every 2-block layout on 36..42 vertices, and 3x12, 3x14, are proven empty at n = 36; the known 35-vertex (4,6)-graphs are not circulant, not 2-block and not 3x12. Ideas: extend smaller good graphs (delete d, add d+1); repair near misses by freeing the vertices that cover their violations; partly symmetric layouts (a symmetric core plus a few free vertices, orbits of a subgroup, block layouts with some blocks free); split a hard layout into several specs by fixing a few groups each way (each half is easier, together they cover the layout); spend local search CPU (sp_lib.local_search) to get better near misses to repair.

API (import sp_lib; all helpers return spec dicts):
    sp_lib.block_circulant(k, m, n)                 # k blocks of size m, first n vertices kept
    sp_lib.cyclic_orbits(N, n, multipliers)         # circulant on Z_N, distances tied by multiplier orbits
    sp_lib.extend(rows, drop, add)                  # delete `drop` vertices from a graph, add `add` free vertices
    sp_lib.free_vertices(rows, verts) / sp_lib.free_pairs(rows, pairs)   # repair moves on a graph
    sp_lib.violations(rows, r, s, max_sets, seed) / sp_lib.count_violations(rows, r, s)
    sp_lib.local_search(r, s, n, steps, seed, start=None) -> (rows, violations)
    sp_lib.cover_vertices(sets, limit, rng) / sp_lib.induced(rows, keep) / sp_lib.degree_bounds(r, s, n)
    ctx.solve(spec, conflicts=None) -> result; ctx.solve_many(specs, conflicts=None) -> [result] (parallel, preferred)
        result: status sat|unsat|budget|invalid|error|skipped, label, conflicts, cached, reason, nvars,
        start_violations/start_rows (hint graph), best_violations/best_rows (SAT's best other graph), graph (rows, if sat)
        conflicts = per-spec cap (default/maximum ctx.conflicts, minimum 1000); "skipped" once ctx.solve_left() runs out
    or build a dict yourself: {"n", "groups": [[(u,v),...],...], "fixed_edges", "fixed_nonedges", "label"}
ctx: r, s, n, seed, max_subproblems, conflicts, budget (CPU s for generate), time_left(), seeds (good graphs on
fewer vertices, adjacency-row lists), near_misses [(rows, violations)], tried [{"label","status","nvars"}],
kernel (compiled counting kernel, may be used directly), log(**numbers), partial (set ctx.partial = specs so far:
used if the CPU budget runs out inside generate). Graphs are lists of int bitmask rows."""

GEN_CDES_CONTRACT = """Task contract: evolve generate(ctx) -> list of subproblem specs for an exact SAT harness.

Hard requirements:
1. Preserve the EVOLVE-BLOCK markers and the signature generate(ctx); keep everything outside the block unchanged.
2. Return a list (at most ctx.max_subproblems used) of spec dicts from sp_lib or built by hand; every pair (u, v), u < v < ctx.n, in exactly one group or fixed. Invalid specs score nothing. ctx.solve / ctx.solve_many are the only way to get SAT answers inside generate(); stop calling them once ctx.solve_left() is below 1000.
3. Work for any r >= 3, s >= 3, n <= 64, with or without seeds and near misses.
4. Stay within ctx.budget CPU seconds (check ctx.time_left()); set ctx.partial to keep partial work. Do not catch BaseException.
5. No hard-coded adjacency matrices, graph6 strings or tables keyed on (r, s, n); standard library and sp_lib only; no threads, processes, files or network.
6. Seed all randomness from ctx.seed.

Failure-context policy:
- Feedback lists each spec with its status (sat / unsat / budget), group and fixed-pair counts, conflicts used, start_violations (its hint) and best_violations (SAT's other graphs), and per rung the near-miss reference you had to beat. UNSAT specs are certificates: never propose them (or refinements of them) again. BUDGET specs are too large: split them or fix more pairs. If best_violations is never below start_violations, the SAT repair is not improving the graph: change the window or improve the graph by local search first.
- If one kind of spec keeps failing on a rung, change the kind of spec, not just its size.
"""


def main(config_path: str, seed_epoch: int = 0) -> None:
    # Evaluation subprocesses inherit this: it shifts every seed and extension relabelling.
    # Rotate it between segments of a long run (or between runs) to fight overfitting.
    os.environ["RAMSEY_SEED_EPOCH"] = str(seed_epoch)
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if config.get("ramsey_suite"):   # e.g. "stepping" for frontier training
        os.environ["RAMSEY_SUITE"] = str(config["ramsey_suite"])
    generator = config.get("task", "solver") == "generator"
    for key, val in (config.get("gen_env") or {}).items():   # RAMSEY_GEN_* settings for gen_evaluate.py
        if key == "RAMSEY_CERTS" and not os.path.isabs(str(val)):
            val = HERE / str(val)   # evaluations may run from another working directory
        os.environ[str(key)] = str(val)
    config["evo_config"]["task_sys_msg"] = GEN_TASK_SYS_MSG if generator else SEARCH_TASK_SYS_MSG
    config["evo_config"]["cdes_contract"] = GEN_CDES_CONTRACT if generator else CDES_CONTRACT
    init_program = config["evo_config"].get("init_program_path", "initial.py")
    config["evo_config"]["init_program_path"] = str(HERE / init_program)
    if config["evo_config"].get("results_dir"):
        config["evo_config"]["results_dir"] = str(HERE / config["evo_config"]["results_dir"])

    evo_config = EvolutionConfig(**config["evo_config"])
    db_config = DatabaseConfig(**config["db_config"])
    job_config = LocalJobConfig(
        eval_program_path=str(HERE / ("gen_evaluate.py" if generator else "evaluate.py")),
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
    parser.add_argument("--config_path", type=str, default="cdes_small.yaml")
    parser.add_argument("--seed_epoch", type=int, default=0,
                        help="RAMSEY_SEED_EPOCH for this run (re-randomises the instance suite)")
    args = parser.parse_args()
    main(args.config_path, args.seed_epoch)

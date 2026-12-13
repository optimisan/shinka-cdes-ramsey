#!/usr/bin/env python3
"""Shinka-CDES evolution over the fixed Ramsey BASE SOLVER (see Plan.md and README.md).

    python run_evo.py --config_path l1.yaml     # Level 1: evolve how the connection set is chosen
    python run_evo.py --config_path l2.yaml     # Level 2: evolve thinning and extension

Same runner structure as ../ramsey_search/run_evo.py; what changes is the task message, the
CDES contract, the evaluator and the seed program. The base solver (base_kernel.c, checker.py,
cyclotomy.py, the runners and evaluators) is never edited by evolution.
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

L1_TASK_SYS_MSG = """You are an expert in Ramsey theory, finite fields and combinatorial search.

You are evolving choose_connection_set(ctx): given a prime p and a Ramsey cell (r, s) (r = 4 here), return a connection set S of distances so that the circulant C_p(S) (vertices Z_p, i ~ j iff i - j = +-d for some d in S) has no K_r and no independent set of size s. Such a graph proves R(r, s) > p. A fixed, exact base solver checks your answer; you only decide WHICH distances to use.

Exact facts the checker uses (vertex transitivity): C_p(S) has no K_4 iff the neighbourhood N(0) = S u -S is triangle-free; alpha(C_p(S)) = 1 + alpha(residual), where the residual is the set of non-neighbours of 0 (p - 1 - 2|S| vertices). Valid iff the residual has no independent (s-1)-set.

Score per instance: 1.0 if valid (proven). Otherwise, if K_r-free: 0.5 * f / (1 + (alpha - s)), with f from 1 down to 0.5 as the number of independent alpha-sets through vertex 0 grows (capped at 1e5); with a K_r: at most 0.1. Instances are weighted; the calibration suite is Yu's R(4,20) >= 252 (p = 251, s = 20) and R(4,21) >= 242 (p = 241, s = 21); the frontier suite asks for cells where a valid graph would be a NEW lower bound. A verification that runs out of its node limit scores 0.

Base builder and oracles (ctx; all exact, from a trusted C kernel):
  ctx.p, ctx.r, ctx.s, ctx.seed, ctx.budget (CPU s), ctx.time_left(), ctx.report(S) (fallback answer), ctx.log(**numbers)
  ctx.g (primitive root), ctx.ks (divisors k of p-1 with classes of >= 4 distances), ctx.dlog(x)
  ctx.base(k).classes  -> list of distance lists (1..(p-1)/2): the cyclotomic classes g^i H, H = k-th powers, each closed under negation (pairs merged when -1 is not a k-th power); ctx.base(k).class_of(d)
  ctx.kr_count(S, cap=1) -> number of K_r through vertex 0 (about 10 microseconds; 0 = K_r-free)
  ctx.residual_search(S, t, limit) -> Search(status 'found'|'none'|'limit', verts, nodes): an independent t-set in the residual; t = s-1 and 'none' means VALID
  ctx.residual_count(S, t, cap, limit) -> Count(count, exact, nodes): independent t-sets in the residual (= independent (t+1)-sets through 0)
  ctx.check(S, limit) -> the evaluator's own check dict (valid, k_r, alpha, alpha_exact, alpha_sets)
  ctx.graph(S) -> kernel graph (rows as int bitmasks, nbrs(v), non_nbrs(v), find_independent/count_independent/list_independent(t, subset, cap, limit), independence_number(subset, lb, limit))
VERTEX SETS ARE PYTHON INT BITMASKS (bit v = vertex v), never lists: g.non_nbrs(0) is an int; pass it as subset=..., combine with & | ~, and list its vertices with base_kernel.bits(mask) (import base_kernel).
Typical costs at p ~ 250: a residual search that finds a set takes milliseconds; proving 'none' at t = s-1 about 0.3-3 s; counting 1e5 sets about 1 s. ALWAYS pass a node limit (about 5e6 nodes per second).

THE NEAR-BIPARTITE TRAP (several earlier programs fell into it and scored ~0): maximising |S| (the degree) under "N(0) triangle-free" drives S towards a bipartite-like structure (e.g. mostly odd distances, or distances in a few arithmetic bands). Such graphs are K_4-free and dense, but their independence number is about p/4 or more (alpha 50-70 at p ~ 250, when s is about 20). Degree is not the objective: the good graphs have |S| around a quarter of the (p-1)/2 distances (Yu: 32 of 125 at p = 251), and pushing |S| higher than the point where the count of independent (s-1)-sets in the residual stops falling makes alpha WORSE. Always rank candidates by (alpha, count of independent alpha-sets), measured with the exact oracles, never by |S| alone; reject a candidate at once when the residual has an independent set much larger than s (one cheap ctx.residual_search(S, 2*s, limit) tells you).

Known ideas: Yu grew S inside the union of two cyclotomic classes (k = 5 at p = 251, five classes of 25 distances) by a restricted K_4-free process, then annealed inside the pool; the final S has 32 distances (degree 64). Large degree with a triangle-free N(0) tends to lower alpha, but |S| alone does not decide it: the count of independent (s-1)-sets in the residual is a smooth objective that reaches 0 exactly at a valid S. Multipliers in H map classes to themselves, so S and m*S (m a k-th power) give isomorphic graphs: use this to avoid re-testing equivalent sets. Other levers: which k and which pools, starting sets, move sets (swap one distance for another), tabu lists, restarts, and how to split the CPU budget between growing, annealing and exact screening."""

L1_CDES_CONTRACT = """Task contract: evolve choose_connection_set(ctx) -> list of distances.

Hard requirements:
1. Preserve the EVOLVE-BLOCK markers and the signature choose_connection_set(ctx); keep everything outside the block unchanged.
2. Return a list of ints (distances mod p; d and p-d are the same edge). Work for any prime p up to ~400 and any cell (r, s) with r >= 3.
3. Stay within ctx.budget CPU seconds (check ctx.time_left()); call ctx.report(S) when you improve. Pass a node limit to every kernel search; a search without one can overrun the budget and the whole program is killed. Do not catch BaseException.
4. No hard-coded connection sets, adjacency data or tables keyed on (p, s); standard library only; no threads, processes, files or network.
5. Seed all randomness from ctx.seed.

Failure-context policy:
- Feedback lists per instance: validity, |S| and degree, K_r count, alpha and the number of independent alpha-sets through 0, how S splits over the cyclotomic classes, CPU used, and your ctx.log numbers. Treat them as conflict evidence: K_r present means the growth rule is broken; alpha = s with many sets means S is too sparse or badly placed; few sets means you are close: refine locally with the count as the objective.
- If a strategy keeps failing on one instance, change the idea (pool, objective, move set), not only constants.
"""

L2_TASK_SYS_MSG = """You are an expert in Ramsey theory and combinatorial search.

You are evolving improve(ctx): start from certified good graphs (ctx.bases: no K_r and independence number base.alpha, for example a 251-vertex circulant with alpha 19) and return graphs with MORE vertices that have no K_r and no independent s-set (r = ctx.r, s = ctx.s). Two moves are known to work: EXTENDING (add a vertex x with a neighbourhood N: safe iff N has no K_(r-1) and the non-neighbours V - N have no independent (s-1)-set) and THINNING (delete a few vertices so that every bad independent set loses a member, which can make room for new vertices). Others pushed R(4,21) from 252 to 266 this way from circulant bases.

Return up to 5 candidates, each {"rows": [int bitmask per vertex], "base": base.name, "keep": [base vertex of new vertex 0, 1, ...]} (base/keep optional). A true claim (vertices 0..len(keep)-1 induce the base on keep) lets the exact verifier search only for bad sets that touch the other vertices, which is much faster. Score per instance: (largest verified vertex count - base size) + up to 0.9 for a candidate with one more vertex, falling with its number of violations (#K_r + #independent s-sets). Instances: R(4,21) from the 251-vertex (4,20) circulant (calibration) and R(4,20) from the same base (any verified graph above 251 vertices is a NEW lower bound).

ctx: r, s, seed, budget (CPU s), time_left(), report(candidate), log(**numbers), bases (name, n, alpha, rows, p, S)
  Vertex sets are python int bitmasks (bit v = vertex v); list one with base_kernel.bits(mask) (import base_kernel).
  ctx.graph(rows) -> kernel graph: n, rows, nbrs(v), non_nbrs(v), has_edge, find_clique / find_independent(t, subset=bitmask, limit) -> Search(status 'found'|'none'|'limit', verts, nodes), count_cliques / count_independent(t, subset, cap, limit) -> Count(count, exact, nodes) (no .status), list_independent(t, subset, cap, limit) -> (sets, exact), independence_number(subset, lb, limit)
  ctx.check(rows, certified, certified_alpha, limit) -> the verifier (single process here); ctx.count_violations(...); ctx.induced(rows, keep); ctx.circulant(p, S); ctx.cyclotomic(p, k)
Searches cost ~5e6 nodes per second; ALWAYS pass a node limit.

TIME BUDGET (the main failure so far): the seed extends the R(4,21) base to 254 vertices in about 40 CPU s and returns a near miss for R(4,20) in about 10 s. Children that added open-ended thinning or repair loops spent the whole budget, were cut off at 252 vertices and often returned no near miss, scoring 1.0 instead of 3.3. So: (1) extend first, cheaply, and ctx.report() each valid graph at once; (2) only after extension stalls, spend at most about 60% of the REMAINING time on thinning or repair, checking ctx.time_left() inside every loop and giving each kernel search a node limit that fits the time left; (3) always ctx.report() the best near miss (one vertex past the largest valid graph, fewest violations) before time runs out, since it earns up to 0.9 points."""

L2_CDES_CONTRACT = """Task contract: evolve improve(ctx) -> list of candidate graphs.

Hard requirements:
1. Preserve the EVOLVE-BLOCK markers and the signature improve(ctx); keep everything outside the block unchanged.
2. Each candidate: {"rows": list of int bitmasks (symmetric, no loops), "base": name, "keep": list} or just {"rows": ...}. At most 5 are verified, largest first.
3. Stay within ctx.budget CPU seconds; ctx.report(candidate) after each improvement; pass a node limit to every kernel search. Do not catch BaseException.
4. No hard-coded graphs or tables; standard library only; no threads, processes, files or network.
5. Seed all randomness from ctx.seed.
6. Budget time: extend first; cap thinning or repair at about 60% of the time left once extension stalls; check ctx.time_left() in every loop; always report the best valid graph and the best near miss (one vertex larger) well before the budget ends.

Failure-context policy:
- Feedback lists every verified candidate (valid / invalid with violation counts) and your ctx.log numbers. If extension stalls, the remaining independent (s-1)-sets cannot be hit by a K_(r-1)-free set: delete (thin) vertices that lie in many of them, or change how new vertices connect to each other.
"""

LEVELS = {
    "l1": (L1_TASK_SYS_MSG, L1_CDES_CONTRACT, "l1_evaluate.py", "initial_l1.py"),
    "l2": (L2_TASK_SYS_MSG, L2_CDES_CONTRACT, "l2_evaluate.py", "initial_l2.py"),
}


def main(config_path: str) -> None:
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    level = config.get("level", "l1")
    sys_msg, contract, evaluator, seed_program = LEVELS[level]
    for key, val in (config.get("env") or {}).items():   # L1_* / L2_* settings for the evaluator
        os.environ[str(key)] = str(val)
    config["evo_config"]["task_sys_msg"] = sys_msg
    config["evo_config"]["cdes_contract"] = contract
    init_program = config["evo_config"].get("init_program_path", seed_program)
    config["evo_config"]["init_program_path"] = str(HERE / init_program)
    if config["evo_config"].get("results_dir"):
        config["evo_config"]["results_dir"] = str(HERE / config["evo_config"]["results_dir"])

    evo_config = EvolutionConfig(**config["evo_config"])
    db_config = DatabaseConfig(**config["db_config"])
    job_config = LocalJobConfig(eval_program_path=str(HERE / evaluator),
                                time=config.get("eval_time_limit", "00:30:00"))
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
    parser = argparse.ArgumentParser(description="Shinka-CDES evolution over the Ramsey base solver")
    parser.add_argument("--config_path", type=str, default="l1.yaml")
    args = parser.parse_args()
    main(args.config_path)

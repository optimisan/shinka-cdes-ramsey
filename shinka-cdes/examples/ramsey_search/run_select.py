#!/usr/bin/env python3
"""CLAUSE-SELECTION EVOLUTION: the LLM evolves select(fresh, ctx) inside the CEGAR loop, scored on
deciding undecided R(3,10) n=40 symmetric families (select_evaluate.py).

    python run_select.py --config_path select.yaml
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

TASK_SYS_MSG = """You are an expert in SAT solving (CDCL, CEGAR / lazy clause generation) and Ramsey theory.

You are evolving select(fresh, ctx), the CLAUSE-SELECTION rule inside a CEGAR loop that decides whether a triangle-free graph on 40 vertices with no independent set of size 10 exists inside a symmetric family (graphs invariant under one permutation of a given cycle type; each pair-orbit is one boolean variable). Each round, CaDiCaL proposes a graph, an exact kernel lists violated sets (triangles and independent 10-sets) and turns each into a clause over orbit variables; select chooses WHICH of these candidate clauses to add before the next SAT call.

fresh is a list of (clause, indep, cset): clause is a tuple of signed ints (literals over orbit variables), indep is True for an independent-set clause (all-positive: 'some pair here is an edge') and False for a triangle clause (all-negative), cset is the tuple of vertices of the violated set. ctx is a dict: iteration, n, r, s, nvars, clauses_so_far. Return a list of indices into fresh. Every candidate is a real violation, so ANY subset is sound; returning [] adds one clause. The answer (SAT/UNSAT) never depends on your rule, only the time to reach it.

Score: speed on 2 warm-up instances already known to be UNSAT (sum of 1 - time/budget), plus 3 points for every currently UNDECIDED instance your rule decides within the budget (each such result is a genuinely new proof). Known facts: adding fewer clauses per round cut wall time by 34% in earlier tests; preferring the shortest clauses helped, preferring the longest hurt badly; combining 'shortest 50' with degree constraints was 2.9x faster than the baseline on a hard family. Ideas: diversity across orbit variables (cover many variables, avoid redundant clauses that share most literals), balance triangle vs independent-set clauses, adapt the number of clauses to the iteration or to clauses_so_far, prefer clauses touching variables that appear in many violations this round (VSIDS-like scoring), cap per-variable counts, keep it fast (select runs every round)."""

CONTRACT = """Task contract: evolve select(fresh, ctx).
1. Keep the EVOLVE-BLOCK markers and the signature select(fresh, ctx).
2. Return a list of distinct ints in range(len(fresh)) (may be empty).
3. Must be fast: at most a few milliseconds per call for len(fresh) up to a few thousand. Standard library only; no files, network, threads, randomness without a fixed seed, or global state that grows without bound.
4. Never raise an exception."""


def main(config_path: str) -> None:
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    for key, val in (config.get("select_env") or {}).items():
        if key == "RAMSEY_CERTS" and not os.path.isabs(str(val)):
            val = HERE / str(val)
        os.environ[str(key)] = str(val)
    ev = config["evo_config"]
    ev["task_sys_msg"] = TASK_SYS_MSG
    ev["cdes_contract"] = CONTRACT
    ev["init_program_path"] = str(HERE / ev.get("init_program_path", "initial_select.py"))
    ev["results_dir"] = str(HERE / ev.get("results_dir", "results/results_select"))
    runner = ShinkaEvolveRunner(
        evo_config=EvolutionConfig(**ev),
        job_config=LocalJobConfig(eval_program_path=str(HERE / "select_evaluate.py"),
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
    ap.add_argument("--config_path", default="select.yaml")
    main(ap.parse_args().config_path)

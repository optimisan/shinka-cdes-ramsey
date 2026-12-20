#!/usr/bin/env python3
"""PATTERN EVOLUTION: the LLM evolves propose_patterns(ctx), which invents symmetry groups;
an exact SAT search decides every proposed pattern (pattern_evaluate.py).

    python run_pattern.py --config_path pattern.yaml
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

TASK_SYS_MSG = """You are an expert in algebraic graph theory, permutation groups and Ramsey theory.

You are evolving propose_patterns(ctx): it INVENTS SYMMETRY PATTERNS for Ramsey graphs. You never build a graph yourself. For a cell (ctx.r, ctx.s, ctx.n) you return up to ctx.max_patterns patterns; each pattern is a dict {"label": str, "generators": [perm, ...]} where every perm is a list that is a permutation of 0..ctx.n-1. The evaluator computes the orbits of vertex PAIRS under the group these permutations generate: every orbit is one yes/no variable (all its pairs are edges, or none are). An exact CEGAR + CaDiCaL search then decides whether ANY graph with no K_r and no independent set of size s has this symmetry.

Outcomes per pattern: FOUND (a good graph: worth 1.0 on a calibration cell and 100 on an OPEN cell, which would be a new mathematical result), proven EMPTY (credit = number of MOVING orbits / number of pairs, where a moving orbit contains at least one vertex your symmetry moves: pairs between two fixed vertices are free choices the symmetry does not touch and count for nothing; a proof that needs fewer than 100 solver conflicts is trivial and earns nothing; identical orbit partitions in one batch are skipped; capped at 0.5 per cell). So the credit rewards proving that a genuinely WIDE symmetric family is empty, not padding a tiny impossible core with fixed vertices, or UNDECIDED (the pattern was too wide for the ~20 s budget: credit 0). Patterns already decided in earlier evaluations are answered from a shared certificate store and earn nothing, so you must keep inventing NEW patterns. ctx.tried lists recent results for this cell (label, status, number of orbits).

The cells: R(3,10) on 39 vertices (calibration: good graphs exist but NONE is circulant, the largest circulant one has 38 vertices, so a cleverer symmetry is needed), R(3,10) on 40 vertices (OPEN: nobody knows if one exists) and R(4,6) on 36 vertices (OPEN). Ideas: cycles of different lengths, affine maps x -> a*x + b mod p on a prime-size part plus fixed points, products of a rotation and a reflection, groups with a few fixed vertices, wreath-like block permutations, groups acting on pairs/triples, symmetries of known structures (Paley-like, cyclotomic, generalized quadrangles), subgroups of a pattern that was proven empty (wider), or supergroups of an undecided one (narrower). Sweet spot: about 30-120 orbits. Use the label to describe the idea, since that is what you will see in feedback."""

CONTRACT = """Task contract: evolve propose_patterns(ctx).
1. Keep the EVOLVE-BLOCK markers and the signature propose_patterns(ctx).
2. Return a list of at most ctx.max_patterns dicts {"label": str, "generators": [list of ints, ...]}; every generator is a permutation of range(ctx.n); 1 to 20 generators.
3. Work for any ctx.n between 10 and 64 and any ctx.r, ctx.s. Finish in under 60 seconds.
4. Standard library only; no files, network, threads or processes. No hard-coded adjacency matrices or graph6 strings.
5. Make the patterns depend on ctx.tried so already decided patterns are not repeated."""


def main(config_path: str) -> None:
    with open(HERE / config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    for key, val in (config.get("pattern_env") or {}).items():
        if key == "RAMSEY_CERTS" and not os.path.isabs(str(val)):
            val = HERE / str(val)
        os.environ[str(key)] = str(val)
    ev = config["evo_config"]
    ev["task_sys_msg"] = TASK_SYS_MSG
    ev["cdes_contract"] = CONTRACT
    ev["init_program_path"] = str(HERE / ev.get("init_program_path", "initial_pattern.py"))
    ev["results_dir"] = str(HERE / ev.get("results_dir", "results/results_pattern"))
    runner = ShinkaEvolveRunner(
        evo_config=EvolutionConfig(**ev),
        job_config=LocalJobConfig(eval_program_path=str(HERE / "pattern_evaluate.py"),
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
    ap.add_argument("--config_path", default="pattern.yaml")
    main(ap.parse_args().config_path)

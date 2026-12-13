# Ramsey base solver + Shinka-CDES

This folder implements [Plan.md](Plan.md). A fixed, exact base solver builds and checks Ramsey graphs. Shinka-CDES evolves only the heuristics:

- **Level 1** evolves `choose_connection_set(ctx)`, which chooses the connection set S of a circulant on a prime number of vertices.
- **Level 2** evolves `improve(ctx)`, which thins and extends a certified graph.

Evolution never edits the base solver.

## Files

| File | Role | Evolved? |
| --- | --- | --- |
| `base_kernel.c`, `base_kernel.py` | Multiword bitset graphs (n ≤ 4096) and an exact BBMC clique search with decide, count, max and list modes. On the complement it finds independent sets. Also a fast count of K_(r−1) inside N(0) for circulants (about 10 µs). | no |
| `cyclotomy.py` | Base builder: primitive root, discrete log, and the cyclotomic classes as symmetric distance sets. Classes are merged in pairs when −1 is not a k-th power. | no |
| `checker.py` | Fast checker for circulants (vertex 0 only). Slow checker for any graph: rooted subproblems split again BBMC-style and run in a process pool. When a certified base is present, only bad sets that touch new vertices are searched. Also the Level 1 scorer and a violation counter. | no |
| `l1_runner.py`, `l1_evaluate.py` | Level 1 harness: the CPU-limited run, exact verification, score, feedback, and witnesses saved to `witnesses/`. | no |
| `l2_runner.py`, `l2_evaluate.py` | Level 2 harness: certifies the bases from `witnesses/`, runs the program, and verifies candidates largest first. | no |
| `initial_l1.py` | Level 1 seed, following Yu's published outline (see below). | **yes** |
| `initial_l2.py` | Level 2 seed: greedy extension. Each new vertex's neighbourhood is built by an exact counterexample loop (find an independent (s−1)-set outside N, add one of its vertices, repeat until none is left). | **yes** |
| `run_evo.py`, `l1.yaml`, `l2.yaml` | Runner, task prompts, CDES contracts and configs. | no |
| `test_base_kernel.py`, `test_checker.py`, `test_evaluate.py` | Kernel against networkx and brute force; checkers against brute force; evaluators end to end. | – |

## Checks done so far

- **Kernel.** Max clique, α, counts and lists match networkx and brute force on random graphs, including graphs that cross 64-bit word boundaries.
- **Yu's graph.** The class table from `cyclotomy.py` matches Table 1 of the paper exactly. Yu's S gives a 64-regular circulant on 251 vertices whose N(0) is triangle-free. Its 186-vertex residual has no independent 19-set, proven in **0.36 s on one thread** (1.7 M nodes; Yu reports 2.7×10⁷ nodes on 12 threads). So α = 19, and there are 15,048 independent 19-sets through vertex 0. The slow checker, treating the graph as a general graph, agrees in 1.1 s on 8 processes.
- **Milestone 1** (our own code rebuilds a valid 251-vertex graph) is met by the Level 1 *seed*, in 16 s of CPU. Its S is all of class D2 plus {2, 5, 10, 20, 50, 51, 100} from D0. That is degree 64, a different set from Yu's (D2 plus {1, 2, 4, 10, 25, 50, 100}).

## Suites and seed baselines

Level 1 (`L1_SUITE`, 120 s of CPU per instance, seed `initial_l1.py`, one evaluation):

| Suite | Instance | Weight | Seed result |
| --- | --- | --- | --- |
| calibration | R(4,20), p = 251 (Yu) | 1 | **valid**, α = 19 |
| calibration | R(4,21), p = 241 (Yu) | 2 | α = 29, value 0.001 (an earlier seed version reached α = 21 with 1,197 sets) |
| r420 | R(4,20), p = 257 / 271 / 281 | 4 each | α = 24 / 27 / 28 |
| r419 | R(4,19), p = 229 / 233 | 3 each | α = 27 / 23 |

On `all`, the seed scores 1.18. A valid r420 graph would give R(4,20) ≥ p + 1 > 252, and a valid r419 graph would beat R(4,19) ≥ 219. Both claims assume those are still the records. People are working in this row right now, so check the latest bounds before announcing anything.

Level 2 (`L2_SUITE`, seed `initial_l2.py`, base = the seed's own 251-vertex (4,20) circulant in `witnesses/`):

| Suite | Instance | Weight | Seed result |
| --- | --- | --- | --- |
| calibration | R(4,21) from the 251-vertex base | 1 | 254 vertices (+3: a triangle of new vertices). Then stuck, with 6,864 bad sets left for the best new vertex. Others reached 266 from a similar start. |
| frontier | R(4,20) from the 251-vertex base | 4 | +0. The best new vertex leaves 22,946 independent 20-sets, which earns near-miss credit only. |

## Running

```bash
python -m pytest -q test_base_kernel.py test_checker.py test_evaluate.py

# one evaluation of a seed (no LLM calls)
python l1_evaluate.py --program_path initial_l1.py --results_dir results/l1_smoke
python l2_evaluate.py --program_path initial_l2.py --results_dir results/l2_smoke   # needs witnesses/l1_r4_s20_p251.json

# evolution (spends API money)
python run_evo.py --config_path l1.yaml
python run_evo.py --config_path l2.yaml
```

The Level 1 suite is chosen with `L1_SUITE` or `L1_INSTANCES="r,s,p,weight;..."`, and the Level 2 suite with `L2_SUITE` or `L2_INSTANCES`. See the docstrings of `l1_evaluate.py` and `l2_evaluate.py`.

## Scoring

**Level 1**, per instance (r, s, p), in [0, 1], times the instance weight:

| Outcome | Value |
| --- | --- |
| Valid: no K_r and α ≤ s−1, proven | 1 |
| K_r-free but α ≥ s | `L1_SCORING=v1`: 0.5 · 0.5^(α−s) · f. `v2` (set in `l1.yaml`): 0.5 · f / (1 + (α−s)). Here f falls from 1 to 0.5 as the number of independent α-sets through vertex 0 grows (cap 10⁵). The two agree at α = s and s+1; v2 keeps progress visible further out (α = s+10: 0.036 vs 0.0004). |
| Has a K_r | at most 0.1 |
| Verification hit its node limit | 0 |

A K_r-free graph with α ≥ 2s gets a NEAR-BIPARTITE TRAP line in its feedback. Maximising |S| under a triangle-free N(0) produces bipartite-like graphs with α around p/4, and in the first run (`results/results_l1`, v1) about a third of the children did exactly that.

The searches that decide validity have a node limit of 2×10¹⁰ (about an hour). Partial-credit searches are limited to 10⁸ nodes, so an invalid graph cannot stall an evaluation.

**Level 2**, per instance: (largest verified vertex count − base size), plus up to 0.9 for a candidate with exactly one more vertex. That extra falls with the candidate's number of violations.

## Notes

- `witnesses/` holds every valid set found. Level 2 reads its bases from there, so keep it. `results/` (evolution runs) is ignored by git.
- CPU budgets are process CPU time (SIGPROF), so a busy or sleeping machine slows evaluations without changing scores. A kernel call cannot be interrupted mid-call, so evolved code must pass node limits. The runners kill a program at 2 × budget + 60 s of wall time.
- An evaluation of `l1.yaml` with suite `all` runs 7 instances on 4 workers: about 5–6 min of wall time, 4 cores per evaluation job.

# Ramsey search: status report

This folder evolves a Ramsey graph search algorithm with shinka-cdes. The long-term goal is to raise lower bounds on Ramsey numbers R(r, s) beyond the values in `ramsey-sota-numbers.png`. A graph on n vertices with no K_r and no independent set of size s proves R(r, s) > n.

## Approach

The LLM evolves a solver function `solve(task, ctx)`. It does not evolve individual graphs. The evaluator runs the solver on a suite of known Ramsey instances under a CPU budget. A solver that solves known instances quickly and generally should later find witnesses on open instances.

## Files

| File | Role |
|---|---|
| `initial.py` | Seed solver (the code inside the EVOLVE-BLOCK). |
| `evaluate.py` | Builds the instance suite, runs the solver, and scores it. |
| `task_runner.py` | Runs one instance in a separate process with a CPU timer. |
| `ramsey_core.py` | Trusted clique counting and graph checks. The evaluator re-verifies every claimed solution with these functions. |
| `instance_pool.json` | Known witnesses for R(4,4;17), R(4,5;24), R(3,6;17), R(3,7;22), R(3,8;26), R(3,8;27), R(3,9;35). The evaluator builds extension instances from these. |
| `run_evo.py`, `cdes_small.yaml` | Runner, task prompt, CDES contract, and evolution config. |
| `results/smoke/` | Single evaluation of the seed. |
| `results/results_ramsey_solver_cdes/` | The evolution run. |

## Evaluation

The evaluator gives each instance a tuple (r, s, n, m, seed). Two kinds of instance exist:

- A free instance (m = 0) asks for any (r, s)-good graph on n vertices.
- An extension instance (m > 0) fixes the induced subgraph on vertices 0..m-1. The evaluator takes this prefix from a random relabelling of a known witness, so every extension instance is feasible.

The `default` suite contains 20 training instances in four tiers and 4 held-out instances.

| Tier | Weight | CPU budget | Instances |
|---|---|---|---|
| A | 1 | 3 s | R(3,5;13), R(4,4;17), R(3,6;17) |
| B | 2 | 8 s | R(3,7;22) ×2, R(3,8;25), extensions of R(3,6;17), R(3,7;22), R(4,4;17) |
| C | 4 | 20 s | R(3,8;27) ×2, extensions of R(3,8;27) ×2 and R(3,8;26), R(3,9;35), R(4,5;24) |
| D | 6 | 30 s | extensions of R(3,8;27), R(3,9;35), R(4,5;24); free R(3,9;34) |
| H (held-out) | 1 | 12 s | R(4,5;23), R(3,9;33), extensions of R(4,5;24), R(3,9;35) |

A solved instance scores 1 + 0.5 × (fraction of budget left). An unsolved instance scores up to 0.4. The partial credit grows as the violation count of the best reported graph falls relative to the expected count in G(n, 1/2). The combined score equals 10 × (weighted training mean) + 2.5 × (held-out mean). Any crash or malformed graph sets the combined score to 0.

The evaluator writes per-instance text feedback for the next mutation. The feedback lists status, CPU used, the split of violations into K_r and I_s, solver statistics, and diagnoses such as "too sparse" or "stagnation".

The evaluator also has two other suites. The `calibration` suite runs hard known cells with 60 s budgets. The `open` suite runs four open cells with 600 s budgets and adds 100 points per verified witness. The open cells are R(3,10;40), R(4,6;36), R(3,11;47) and R(3,13;61). Each n equals the value in the figure, so a witness would raise that bound by one. No run has used the `calibration` or `open` suite yet.

## Seed solver

The seed (`initial.py`) has two phases.

1. On free instances it spends 30% of the budget on a tabu search over circulant graphs. It flips one distance in the distance set per step. Vertex transitivity lets it count violations through vertex 0 only.
2. It then runs a min-conflicts local search. The search starts from G(n, p) at the density that balances expected K_r and I_s counts. Each step finds one violated clique or independent set and flips the pair inside it with the best weighted delta. The search uses tabu tenure, 2% random moves, slowly adapting clause-type weights, and restarts after stagnation.

The seed scores 9.27. It solves 10 of 20 training instances and 3 of 4 held-out instances. It solves the small cells, R(3,9;35) and R(4,5;24) through the circulant phase, and the easy extensions. It fails every R(3,8;27) instance and every R(3,9) instance in tier D.

## Evolution run

The config sets 60 generations, a $5 API budget, 2 islands, and the model `deepseek-v4-pro` through OpenRouter. CDES runs with blockwise full rewrites and up to 6 repair rounds. The run started on 2026-11-25 and stopped after generation 21. OpenRouter returned HTTP 402 errors from that point because the account ran out of credits. The run spent $4.58 and recorded 25 certificates.

| Generation | Score | Training solved | Note |
|---|---|---|---|
| 0 | 9.27 | 10/20 | seed |
| 1 | 13.59 | 17/20 | |
| 2 | 14.93 | 18/20 | first big jump |
| 5 | **15.97** | 19/20 | best program, in `best/main.py` |
| 11 | 15.88 | 19/20 | child of gen 5 |
| 21 | 15.60 | 19/20 | last program |

Four of the 21 children scored below the seed. Generation 15 crashed and scored 0. Scores plateaued at about 15.6 to 16.0 from generation 5 onward.

## Best solver (generation 5)

The best solver treats r = 3 as a special case.

- For free r = 3 instances it first runs the circulant tabu search on n vertices. If that fails, it searches circulants on n + 1 and n + 2 vertices and deletes the extra vertices. This trick solves R(3,9;34) in 2 s by deleting one vertex from a circulant R(3,9;35) graph.
- It then runs a triangle-free local search. The search keeps the graph triangle-free at all times and only repairs independent s-sets. A move either removes an edge, adds an edge between vertices with no common neighbour, or adds an edge and removes one edge to each common neighbour (up to 4). The search accepts worsening moves with a simulated-annealing rule. It alternates sparse random starts with greedy maximal triangle-free starts.
- For r ≥ 4 it keeps a min-conflicts search close to the seed's.

The best solver solves 19 of 20 training instances. It solves all R(3,8;27) instances in 0.5 s to 6.6 s. It still fails the tier D extension of R(3,9;35) with a 12-vertex prefix. It ends that instance with 205 independent 9-sets.

## Gaps

- No run has tested a solver on an open cell. The run found no new Ramsey graphs, and the figure's bounds are unchanged.
- The held-out mean did not improve (1.122 for the seed, 1.109 for the best). Both solve the same 3 of 4 held-out instances. Both fail the R(3,9;35) extension with a 20-vertex prefix, and the best solver ends with more violations there than the seed.
- Every evaluation used seed epoch 0. The suite never changed during the run, so the scores may reflect overfitting to these 24 instances.
- All training instances lie at or below known extremal sizes up to n = 35. The open cells need n from 36 to 61. Most cells in the figure need n above 80, and the green R(4, s) cells need n from 139 to 237. The pure-Python bitmask clique counter and the contract's limit of n ≈ 45 do not reach those sizes.
- The search gains on r = 3 come from triangle-free moves and circulant structure. Neither helps R(4,6) or the other r ≥ 4 cells.

## Next steps

1. Add OpenRouter credits and resume the run, or start a new run with a larger `max_api_costs`.
2. Run `RAMSEY_SUITE=calibration python evaluate.py --program_path results/results_ramsey_solver_cdes/best/main.py` to measure the best solver with long budgets on known cells.
3. Run the `open` suite on the best solver. Expect no hits on R(3,10;40) without new ideas, since that cell sits one below the known upper bound.
4. Re-randomise the suite with `RAMSEY_SEED_EPOCH` during evolution to reduce overfitting.
5. Add harder R(3,9) extension instances and r ≥ 4 instances to the training suite. Both are the solver's weakest areas.

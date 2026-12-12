# Ramsey search: status report

This folder evolves a Ramsey graph search algorithm with shinka-cdes. The long-term goal is to raise lower bounds on Ramsey numbers R(r, s) beyond the values in `ramsey-sota-numbers.png`, with one correction: R(4,20) ≥ 252 (arXiv 2608.18169) supersedes the figure's 237. The code keeps these bounds in `SOTA_LOWER` in `evaluate.py`. A graph on n vertices with no K_r and no independent set of size s proves R(r, s) > n.

## Approach

The LLM evolves a solver function `solve(task, ctx)`. It does not evolve individual graphs. The evaluator runs the solver on a suite of known Ramsey instances under a CPU budget. A solver that solves known instances quickly and generally should later find witnesses on open instances.

## Files

| File | Role |
|---|---|
| `initial.py` | Seed solver (the code inside the EVOLVE-BLOCK). |
| `evaluate.py` | Builds the instance suite, runs the solver, and scores it. |
| `task_runner.py` | Runs one instance in a separate process with a CPU timer. |
| `ramsey_kernel.c`, `ramsey_kernel.py` | Trusted compiled kernel (n ≤ 64): clique counting, per-pair flip deltas, violated-set search, circulant energy. Solvers reach it as `ctx.kernel`, which is `None` when no C compiler exists. `test_ramsey_kernel.py` checks it against `ramsey_core`. |
| `initial_kernel.py` | The seed algorithm with counting routed through the kernel; used to measure what the kernel alone buys. |
| `ramsey_core.py` | Trusted clique counting and graph checks. The evaluator re-verifies every claimed solution with these functions. |
| `instance_pool.json` | Known witnesses for R(4,4;17), R(4,5;24), R(3,6;17), R(3,7;22), R(3,8;26), R(3,8;27), R(3,9;35). The evaluator builds extension instances from these. |
| `run_evo.py`, `cdes_small.yaml` | Runner, task prompt, CDES contract, and evolution config. |
| `sat_search.py`, `test_sat_search.py` | Exact SAT search (CEGAR + CaDiCaL) over block-circulant layouts, and the extension mode (`--extend`). |
| `subproblem.py`, `test_subproblem.py` | The subproblem format, exact solver with conflict budget, hint phases, optional degree bounds, double verification (ramsey_core + networkx), and the SQLite certificate store. |
| `sp_lib.py` | Helpers that generators use to build subproblems (block layouts, cyclic orbits, extend, free vertices or pairs, local search, violation cover). |
| `gen_runner.py`, `gen_evaluate.py`, `test_gen_evaluate.py` | Runs an evolved generator in a CPU-limited process, solves its subproblems exactly, and scores the rungs. |
| `initial_generator.py`, `gen.yaml` | Seed generator and the run config for evolution + SAT (`python run_evo.py --config_path gen.yaml`). |
| `results/sat/` | SAT campaign logs, seed graphs (`seeds/`) and `undecided_layouts.json`, the 29 layouts queued for the cluster. |
| `results/smoke/` | Single evaluation of the seed. |
| `results/results_ramsey_solver_cdes/` | The evolution run. |

## Evaluation

The evaluator gives each instance a tuple (r, s, n, m, seed). Two kinds of instance exist:

- A free instance (m = 0) asks for any (r, s)-good graph on n vertices.
- An extension instance (m > 0) fixes the induced subgraph on vertices 0..m-1. The evaluator takes this prefix from a random relabelling of a known witness, so every extension instance is feasible.

The `default` suite contains 20 training instances in four tiers and 4 held-out instances. The held-out instances are reported in `metrics.json` under `private` and **no longer enter `combined_score`**; the first run did include them, so evolution selected on them.

**Suite changes after the first run** (scores below the table are from the old suite and are not comparable with new scores): the free R(3,9;35) and R(4,5;24) cells were dropped from training, because the circulant phase solves them in under 0.1 s, and replaced by an extension of R(3,9;35) with a 24-vertex prefix and an extension of R(4,5;24) with a 12-vertex prefix. R(3,9;34) free was replaced by free R(4,5;23). The tier table below shows the old suite.

| Tier | Weight | CPU budget | Instances |
|---|---|---|---|
| A | 1 | 3 s | R(3,5;13), R(4,4;17), R(3,6;17) |
| B | 2 | 8 s | R(3,7;22) ×2, R(3,8;25), extensions of R(3,6;17), R(3,7;22), R(4,4;17) |
| C | 4 | 20 s | R(3,8;27) ×2, extensions of R(3,8;27) ×2 and R(3,8;26), R(3,9;35), R(4,5;24) |
| D | 6 | 30 s | extensions of R(3,8;27), R(3,9;35), R(4,5;24); free R(3,9;34) |
| H (held-out) | 1 | 12 s | R(4,5;23), R(3,9;33), extensions of R(4,5;24), R(3,9;35) |

A solved instance scores 1 + 0.5 × (fraction of budget left). An unsolved instance scores up to 0.4. The partial credit grows as the violation count of the best reported graph falls relative to the expected count in G(n, 1/2). The combined score is now 10 × (weighted training mean) (it was 10 × training + 2.5 × held-out). Any crash or malformed graph sets the combined score to 0.

The evaluator writes per-instance text feedback for the next mutation. The feedback lists status, CPU used, the split of violations into K_r and I_s, solver statistics, and diagnoses such as "too sparse" or "stagnation".

The evaluator also has three other suites. The `calibration` suite runs hard known cells with 60 s budgets. The `milestone` suite runs the known record cells one size below the frontier, R(3,10;39), R(4,6;35), R(3,11;46) and R(3,13;60), from scratch with 120 s budgets. The `open` suite runs four open cells with 600 s budgets and adds 100 points per verified witness. The open cells are R(3,10;40), R(4,6;36), R(3,11;47) and R(3,13;61). Each n equals the lower bound, so a witness would raise that bound by one. `RAMSEY_REPLICAS` runs extra seeds per instance and `run_evo.py --seed_epoch` re-randomises the suite.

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
- All training instances lie at or below known extremal sizes up to n = 35. The open cells need n from 36 to 61. Most cells in the figure need n above 80, and the R(4, s) cells need n from 139 to 252. The kernel covers n ≤ 64 only (uint64 rows), so it reaches the four open cells above but not the large ones. Extending it to 128 or 256 bits is the next step for those.
- The search gains on r = 3 come from triangle-free moves and circulant structure. Neither helps R(4,6) or the other r ≥ 4 cells.

## Changes after the first run

All numbers here use the new default suite unless stated.

| Solver | Score | Training solved | Note |
|---|---|---|---|
| `initial.py` (pure Python) | 7.03 | 11/20 | |
| `initial_kernel.py` (same algorithm, kernel counting) | 10.90 | 17/20 | the kernel alone solves 6 more instances, including four of the five R(3,8;27) instances the pure-Python seed never solved |
| generation-5 best (does not use the kernel) | 11.59 | 17/20 | |

Kernel primitive speed against the pure-Python counter, measured on random graphs with identical results: 13× to 47× for per-pair deltas and 14× to 47× for whole-graph counts, rising with n.

The `milestone` suite, run once with `initial_kernel.py`, solved none of its four cells. The best graph for each ended with this many violations:

| Cell | Violations |
|---|---|
| R(3,10;39) | 49 |
| R(4,6;35) | 74 |
| R(3,11;46) | 72 |
| R(3,13;60) | 153 |

These are the numbers to beat before the `open` suite means anything.

Not yet done: no evolution run has used the new suite or the kernel, and the CDES single-block problem is unchanged.

## Frontier training (stepping suite, symmetric seed)

The kernel run (`results/results_with_kernel`) improved the default-suite score only from 10.88 to 11.30 and left the milestone cells where they were (54, 76, 79 and 147 violations). The default suite rewards solving small cells fast, not reaching record sizes, so the frontier work uses a separate objective.

- **`stepping` suite** (`RAMSEY_SUITE=stepping`, used by `frontier.yaml`). For each open cell with lower bound L it runs n = L-2 (60 s, weight 1) and n = L-1, the known record size (90 s, weight 2). Both are feasible. Unsolved instances in the stepping, milestone and open suites get finer credit, 0.9 × exp(−ln(1+v)/3), so 10 violations score 0.40 and 150 score 0.17. An L-4 rung was tried and dropped: circulants solve three of its four cells in under 0.1 s.
- **Kernel additions.** `blockcirc_energy` and `blockcirc_rows` evaluate block-circulant graphs (k ≤ 8 blocks of size m, k·m ≤ 64, optional vertex deletion) in one call. `flip_many` flips a whole orbit. All are tested against an independent Python construction.
- **`initial_symmetric.py`** is the kernel seed plus a block-circulant phase. It anneals over every k×m decomposition of N in [n, n+6], deletes surplus vertices, and passes its best graph to the local search as a start.

Results at the record sizes, 90 s each, one seed. Two runs of the symmetric seed are shown because CPU-time slicing makes the runs noisy:

| Cell (n = L-1) | `initial_kernel.py` | `initial_symmetric.py`, run 1 | run 2 |
|---|---|---|---|
| R(3,10;39) | 61 | 13 | 10 |
| R(4,6;35) | 64 | 21 | 28 |
| R(3,11;46) | 77 | 23 | 23 |
| R(3,13;60) | 147 | 60 | 90 |

At n = L-2, R(3,10;38) and R(3,11;45) are solved at once by circulants. R(4,6;34) ends at 17 violations and R(3,13;59) at 75. The symmetric seed scores 4.98 on the stepping suite. On the default suite it scores 10.08 (15/20), below `initial_kernel.py`'s 10.90, because its symmetric phase takes half the budget on R(3,8;27). It is meant for frontier runs, not the default suite.

## Frontier evolution run and change of direction

`results/results_frontier` (stepping suite, `initial_symmetric.py` seed, $2.77 spent, 18 children): **no child beat the seed.** Generation 0 scored 5.01. The children scored between 0 and 4.53: most landed at about 4.4, with violations at the record sizes roughly doubled. Generations 7 and 18 crashed, and 8 and 9 never produced metrics. At this budget and with these models, LLM rewrites of a ~460-line solver make it worse. LLM evolution is paused for the frontier work.

**New tool: `sat_search.py`**, a complete SAT search with lazily added clauses (CEGAR) inside block-circulant families.
- Each edge orbit is one SAT variable: k·(m//2) + C(k,2)·m of them, against C(n,2) for an unrestricted graph.
- Each proposed graph is checked by the kernel, which lists violated K_r and I_s sets (new `list_sets`). Each set becomes a clause over the orbit variables.
- It ends with a verified witness (graph6 + JSON), with UNSAT, which proves no graph in the family works, or with a timeout.
- `--auto` covers every family with N in [n, n+6] (with vertex deletion), and `--jobs` runs families in parallel.
- `test_sat_search.py` checks it against known answers. R(3,4;9), R(3,5;14) and R(4,4;18) come out UNSAT. R(3,5;13), R(4,4;17), R(3,7;22), R(3,9;35) and R(4,5;23) (by deletion from 2×12) come out SAT, each re-checked by `ramsey_core`.
- The built-in fallback solver (pure-Python DPLL) handles families of up to about 25 variables. With it, **no circulant graph is (4,6)-good on 35 vertices (UNSAT, 17 variables)**. Families with 36 or more variables time out, so the frontier needs a real solver: `python-sat` (CaDiCaL). Installing it was blocked in the session; install it with `uv pip install --python .venv/bin/python python-sat`.

## SAT campaign (python-sat installed)

Changes to `sat_search.py` once CaDiCaL was available:
- **CaDiCaL timeouts.** pysat's CaDiCaL has no `interrupt()`, so the time limit is enforced in conflict-budget chunks of roughly 2 s each.
- **Symmetry breaking, which is sound and covered by tests.**
  - Rotating a fully kept block j ≥ 1 maps the family to itself. So WLOG, if blocks 0 and j are joined at all, difference 0 is one of the joining edges.
  - Fully kept blocks 1..k-1 are interchangeable, so their diagonal masks are lex-ordered, using auxiliary variables.
  - `test_symmetry_breaking_sound` checks that SAT/UNSAT never changes, over random small cells. An offline sweep of 287 cells gave 0 mismatches.
  - Effect: R(4,6;35) on 3×12 went from a timeout at 90 s to UNSAT in 62 s, and R(4,6;36) on 3×12 went from a timeout to UNSAT in 16 s.
- **Extension mode** (`--extend seeds.g6 --d D`). It takes a good graph on n−1 vertices, deletes D vertices (a random set on each attempt) and solves for the edges of D+1 new vertices. Only the pairs that touch new vertices are variables. It takes a graph6 file with many seed graphs and logs the deletion sets that timed out, so they can be retried.
- **Seeds.** Exoo's 37 known (4,6)-graphs on 35 vertices come from McKay's data page (`results/sat/seeds/r46_35some.g6`), and all 37 verify as good. Exoo's own site refused connections, so no record graphs for R(3,10), R(3,11) or R(3,13) are available yet.
- **Caveat on UNSAT.** With deletion (N > n), UNSAT only covers deleting the last N−n vertices, not every possible deletion.

Results (`results/sat/campaign/`). Block layouts with N in [n, n+6], 20 min per layout, 6 in parallel. "circ" means one circulant block; "a×b" means a blocks of b vertices. Numbers in brackets are SAT variables.

| Cell | Proven empty (UNSAT) | Undecided at 20 min |
|---|---|---|
| R(4,6;36), open | circ N=36..42, 2×18, 2×19, 2×20, 2×21, 3×12, 3×14 (13 of 21) | 3×13 (57), 4×9 (70), 4×10 (80), 5×8 (100), 6×6 (108), 6×7 (123), 7×6 (147), 8×5 (156) |
| R(3,10;40), open | circ N=40..46, 2×20, 2×21, 2×22, 2×23, 3×14, 3×15, 4×10 (14 of 20) | 4×11 (86), 5×8 (100), 5×9 (110), 6×7 (123), 7×6 (147), 8×5 (156) |
| R(3,11;47), open | circ N=47..53, 2×24, 2×25 (9 of 18) | 2×26 (52), 3×16 (72), 3×17 (75), 4×12 (96), 4×13 (102), 5×10 (125), 6×8 (144), 7×7 (168), 8×6 (192) |
| R(3,13;61), open | circ N=61..64 (4 of 10) | 2×31 (61), 2×32 (64), 3×21 (93), 4×16 (128), 7×9 (217), 8×8 (256) |

The largest layout proven empty had 80 variables (R(3,10), 4×10, 574 s). Above about 60 variables most layouts stay undecided, and for R(3,11) and R(3,13) even the 2-block layouts of 52 to 64 variables time out. No graph was found in any layout.

Extension of Exoo's graphs towards R(4,6;36):

| Move | Attempts | Result |
|---|---|---|
| Add one vertex to each of the 37 graphs | 37 | all UNSAT, 0.1 s in total |
| Delete 7 random vertices, add 8 | 740 (37 graphs × 20) | 698 UNSAT, 42 undecided at 60 s, no graph |

Probe at the known size R(4,6;35): circulants, 2-block layouts and 3×12 are all UNSAT, so the known 35-vertex graphs lie outside the small symmetric layouts. The repair capacity of the extension search is about 224 free pairs in under 1 s (d = 6); at 279 pairs (d = 8) results are mixed, and at 330 (d = 10) it times out at 120 s.

What this shows:
- **Small symmetric layouts are exhausted** for all four open cells: every circulant and most 2-block layouts are proven empty.
- **The remaining space is in larger layouts and in partly symmetric graphs**, where plain SAT stalls at about 60 variables.
- **SAT is fast and exact on subproblems of the right size**, but it needs something to pick those subproblems.

## Evolution + SAT harness

The harness for the combined approach is built and tested. An evolved `generate(ctx)` returns **subproblem specs**: each one fixes some vertex pairs and ties the others into groups, with one SAT variable per group. The harness solves every spec exactly. Block layouts (large groups, nothing fixed) and extensions or repairs (most pairs fixed, one pair per group) are both special cases.

How a generator is scored (`gen_evaluate.py`):
- **Rungs.** For each cell, rungs n = L−2, L−1, L are run in order, where L is the known bound (n = L is open). A graph found at one rung is a seed for the next.
- **Generator.** It runs in a separate process with a CPU budget (`RAMSEY_GEN_CPU`, 60 s), and may return up to 6 specs per rung.
- **Solving.** Each spec is solved by `subproblem.solve` with a conflict budget (500,000 conflicts), 4 in parallel. The result is a graph, a proof that the spec is empty, or "budget" with the fewest violations reached.
- **Solve callback.** While `generate(ctx)` runs, it can call `ctx.solve(spec)` or `ctx.solve_many(specs)` and get exact results back at once. This is how a generator runs its own loop, for example many small repair windows that move after each UNSAT.
  - The runner sends the specs to the evaluator process (a `SOLVE_JSON` line on stdout) and waits for the reply on stdin. The evaluator solves them in its worker pool through the certificate store and keeps the results itself, so the generator cannot alter them.
  - Each rung has a pool of `RAMSEY_GEN_SOLVE_CONFLICTS` conflicts (3,000,000). A spec is charged the conflicts it used, at least 1,000, and nothing if the store answers it. At most 2,000 specs per rung.
  - Callback results are scored exactly like returned specs. Solving time does not count against the generator's CPU budget or its wall limit.
- **Verification.** Every graph is checked by `ramsey_core` and, independently, by networkx exact maximum clique on the graph and its complement.
- **Score.** Per rung, 1.0 for a graph. Otherwise there are two partial credits (changed after the first run, see "Generator run 1"):
  - 0.5·exp(−ln(1+v)/3) for the fewest violations v among the program's own graphs (SAT's graphs and its hint graphs), paid only if v is below the best near miss in `ctx.near_misses`;
  - 0.1 × (newly proven empty specs) / 6, counting only specs decided now with at least 1,000 conflicts.

  Rung weights are 1, 2 and 4. Conflict budgets make it deterministic, unlike the CPU-second scoring of the solver runs. `solve()` reports a hinted spec's starting graph as `start_violations` and keeps it out of `best_violations`.
- **Certificate store.** A SQLite store shared by the whole run keeps every result. A spec already decided, or one that refines a family already proven empty, is answered from the store at no cost. Generators see what was tried (`ctx.tried`) and the best near misses so far (`ctx.near_misses`).

Measurements from building it:

| Question | Result |
|---|---|
| Do degree bounds help? (n − R(r,s−1) ≤ deg ≤ R(r−1,s) − 1) | No. On five layouts with known answers, conflicts were within ±15% and time was often worse; on the two that ran out of budget, one used half the conflicts but still did not finish. Kept as an option, off by default. |
| Does a hint graph help repairs? | Yes, once the phases are set after the variables exist. SAT's first model is then the hint, so a repair never reports a worse near miss than its start (42 against 116 without the hint); one case took 9 s instead of 33 s. The same fact made budget-out repairs echo their start as the near miss; the hint is now reported apart (`start_violations`). |
| Is the new solver slower than `sat_search.py`? | No. Both reach about 3,100 iterations and 280,000 clauses on R(3,10;40) 3×14 in 150 s. The slow benchmark run was CPU contention from 9 parallel jobs. |
| Can AlphaEvolve's R(3,13) 60-vertex graph be extended to 61? | No graph was found within reach. One new vertex: impossible. Delete d and add d + 1: impossible for d = 1 to 6, 3 random deletions each, every one decided in under 2 s. d = 8 runs out of budget at 120 s (495 free pairs). |
| Smoke run of the seed generator on R(4,6) (100k conflicts, 4 specs) | Runs end to end, score 0.31. Repairs of local-search near misses (10 freed vertices, about 300 free pairs) run out of budget at 34 and 35; at 36 the repair is proven empty. |

Seed graphs now in `results/sat/seeds/`: Exoo's 37 R(4,6;35) graphs, and AlphaEvolve's R(3,13;60) and R(3,12;52) graphs from the google-research repository. All are re-verified on load. A bug that read 60-vertex graph6 files (first character `{`) as JSON is fixed.

## Generator run 1 (`gen.yaml`, 10 Dec 2026, stopped at generation 22)

The run cost $1.80 of its $2.00 cap. The best score rose from 0.524 (seed) to 1.349 at generation 4. Ten later programs scored exactly 1.349. No rung was solved.

- **The plateau was a copy of the store.** Generation 4's local search reached near misses with 16, 14 and 18 violations at n = 34, 35, 36, and the store kept them. Later programs read them from `ctx.near_misses` and repaired them. Under the hint phases SAT's first model is the hint itself, so every repair that ran out of budget reported its start: 194 of 194 such repairs returned exactly the starting count. With the new reporting, 81 of 81 hinted budget-outs in the re-score found nothing better than the start (for example 16 → 55).
- **Repair windows were too large.** By free groups: under 240, every repair was decided (all UNSAT); 240–279, 24 UNSAT and 9 budget; 280–319, 17 UNSAT and 97 budget; 320–359, 13 UNSAT and 67 budget; from 360, all budget. The system prompt claimed 150–400 groups were "decided in seconds"; it now gives these numbers.

Re-score with the new evaluator, same settings. A = empty store (the program's own work). B = a copy of the run's final store (what continuing the run would pay).

| Generation | Old score | A: fresh store | B: run's store |
|---|---|---|---|
| 0 (seed) | 0.524 | 1.123 | 0.100 |
| 3 | 0.919 | 0.365 | 0.500 |
| 4 | 1.349 | 1.063 | 0.000 |
| 5 | 1.322 | 0.000 | 0.000 |
| 9 | 1.349 | 1.196 | 0.000 |
| 11 | 0.885 | 1.296 | 0.333 |
| 21 | 1.349 | 1.351 | 0.300 |

- In B no program beats the store's 16/14/18, so B scores are UNSAT credit only. Generations 4 and 9, two of the old leaders, score 0; generation 5 scores 0 in both modes (with an empty store it proposes only layouts that are decided in under 1,000 conflicts).
- Generation 3 leads in B with small repair windows (183–252 groups), all decided UNSAT in 1,800–11,000 conflicts.
- In A the best own near misses are 11 violations at n = 34 (generation 11, which the old score ranked low), 35 at n = 35 and 57 at n = 36. The run's 14 and 18 came from local search restarted on stored near misses across generations, not from SAT.

## Generator run 2 (`gen.yaml`, `results/results_gen2`, 10–11 Dec 2026)

This run used the new scoring and the `ctx.solve` callback, with a fresh store. It was stopped at generation 102: from 02:05 OpenRouter refused almost every request ("402 Payment Required": the account balance no longer covered `max_tokens: 65535`). The run itself spent $0.96 of its $2.00 cap. No rung was solved.

- **Scores.** The best was 1.530 (generation 27), then 1.511 (19) and the seed's 1.433. 56 of 104 programs scored exactly 0.7, the UNSAT-only maximum: that credit saturates and no longer separates programs. 8 programs failed (errors in their own code, or wall timeouts during the memory problem below).
- **The callback was adopted at once.** 281 of 288 scored rungs used `ctx.solve`, with a median of 132 specs per rung. The store reached 33,904 UNSAT and 9,193 budget-out certificates (340 MB).
- **Near misses improved across generations, then stalled.** The store's best near misses fell to 9, 23 and 13 violations at n = 34, 35, 36 (run 1: 16, 14, 18). At n = 36 the best went 53 → 36 → 16 → 14 → 13 in the first hour, and nothing changed after about 23:00. The gains came from the generators' own local search and from SAT models of block layouts, not from repairs. No spec found a witness, and among 9,174 hinted specs that ran out of budget, SAT's best graph beat the starting graph only 4 times.
- **Harness fixes made during the run (same results, only speed and memory).**
  - The refinement lookup scanned and parsed every empty family per spec. It now caches each family's fixed-edge and fixed-non-edge bitmasks and parses a family only when its masks pass, about 9 ms per lookup on a 23,000-family store, down from about 360 ms.
  - The first version of that cache kept whole parsed specs: 1.3 GB per process, which caused memory pressure, killed workers and gave 17-minute evaluations. It now keeps only the masks, about 10 MB. One store and one worker pool serve a whole evaluation.
- **Applied after the run.** `solve()` now reports `start_violations` before the "fixed edges contain K_r" early exit, so a hinted spec that is rejected at once still reports its starting graph. In this run, a program whose local search reached 11 violations at n = 34 (below the store's 12) got no credit for this reason.

## Next steps

1. **Cluster (tonight).** Run the 29 layouts in `results/sat/undecided_layouts.json` with long time limits, one Slurm array task per layout, smallest first. Build the kernel on a compute node: `-march=native` code built on a login node may crash on older compute nodes.
2. **Baseline of the seed generator** at the `gen.yaml` settings (done): score **0.524**, 5.5 min wall per evaluation (190 s CPU), well inside the 30-min limit.
   - Repairs of local-search near misses ran out of budget at 34 and 35 without improving them (best 17 and 26 violations); at 36 the repair was proven empty.
   - The other 5 slots per rung went to single-block circulant layouts, all proven empty in under 500 conflicts. These are easy wins for evolution: skip known-empty families, and spend slots on repairs and partly symmetric specs.
3. **Evolution + SAT run on R(4,6)**: `python run_evo.py --config_path gen.yaml`.
   - `gen.yaml` sets 150 generations. The frontier run cost $2.77 for 18, so expect roughly $20–25 at the same models; `max_api_costs` is still 2.5 and caps the run first. Raise it if you want the full 150.
   - Calibration test: rediscover a 35-vertex graph with no seeds (`RAMSEY_GEN_USE_SEEDS=0`).
   - Then switch to `RAMSEY_GEN_USE_SEEDS=1` and the open rung 36, and add `3,13` to `RAMSEY_GEN_CELLS`.
4. **Open items from the plan.**
   - Automorphism groups of Exoo's 37 graphs (needs nauty or pynauty).
   - Canonical forms under vertex relabelling (also nauty): the store only matches specs at the same labels.
   - A pilot on one large cell before lifting the 64-vertex kernel limit.

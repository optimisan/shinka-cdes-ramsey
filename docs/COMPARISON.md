# ShinkaEvolve vs OpenEvolve vs EvoX

Reviewed on 2026-09-10 against the revisions in [upstream-lock.json](../upstream-lock.json). Findings below come from the pinned implementation, not just README claims. Optional features are distinguished from defaults. No performance ranking was measured.

## Shared starting point

All three can take a task, a starting program, and a user-written evaluator. They generate a candidate, run the evaluator, store the result, and use earlier programs to propose the next candidate.

- **Candidate** means a proposed program or edit.
- **Evaluator** means the code that checks a candidate and returns measurements.
- **Parent** means an earlier program selected for modification.
- **Context programs** or **inspirations** are other examples shown to the LLM.
- **Island** means a separate search population, sometimes exchanging candidates with other islands.
- **Mutation** means an LLM-generated edit or replacement, not model retraining.
- **Archive** means retained programs that search can reuse.

The evaluator supplies the meaning of correctness and quality. None of these generic optimization loops automatically knows the physics or proves a CPU-to-CUDA translation correct.

## Functionality at a glance

| Capability | ShinkaEvolve | OpenEvolve | EvoX inside SkyDiscover |
| --- | --- | --- | --- |
| Main adaptation | Model choice, candidate selection, optional prompts | Candidate population under configured selection rules | Candidate programs and executable search-strategy code |
| Population | SQLite programs, islands, elite archive, configurable parent samplers | MAP-Elites feature cells within islands, archive, migration | Seed solution database, then replaceable database strategy |
| Mutation | Diff, full rewrite, crossover; dedicated fix mode | SEARCH/REPLACE diffs or full rewrite, parent plus inspirations | Solution generation plus generated exploration/refinement guidance |
| LLM selection | Default UCB selector with cost-aware configuration; fixed and Thompson alternatives | Configured weighted random model selection | Weighted model pool, plus a separate search-evolution controller |
| Failure information | Persisted failures, optional text feedback, fix prompts | Evaluation artifacts and error context included in prompts | Evaluation artifacts, strategy validation errors, failed-strategy fallback |
| Duplicate control | Embedding similarity and optional LLM novelty judge | Feature diversity, optional embedding and LLM novelty checks | Depends on the active strategy; not a fixed Shinka-style novelty pipeline |
| Evaluation | User evaluation job, explicit correctness result, repeat/aggregate helper | User evaluator with optional three-stage cascade and LLM feedback | Python evaluator, two-stage cascade, Docker or Harbor adapters |
| Execution | Async proposal/evaluation pipeline, local jobs and native Slurm launchers | Local process-pool execution | Async discovery and concurrent evaluation, optional container infrastructure |
| Search-code evolution | Optional system-prompt evolution, not database-code replacement | No database-code evolution in the inspected core | Generates, validates, loads, and can revert a new database implementation |
| Multi-objective handling | Weighted archive criteria and crowding option | Feature coverage plus scalar fitness is not automatically Pareto optimization | Explicit optional Pareto support in the seed database |
| Observability | SQLite, WebUI, ancestry, timing/cost metadata, optional W&B | Checkpoints, program artifacts, prompt/response logs, evolution trace | Checkpoints, monitor, code/score history, human-feedback interface |
| Formal correctness | Must be supplied by the task evaluator or an added controller | Must be supplied by the task evaluator or an added controller | Strategy validation is executable testing, not a semantic proof |

## 1. ShinkaEvolve

### What it gives us

Shinka is a practical experiment runner as well as a search algorithm. Proposal generation can continue while earlier candidates are being evaluated. Local and Slurm jobs have a common scheduling interface. The database records code, correctness, score, ancestry, and metadata.

Its model selector treats each **LLM model as an arm**. A bandit allocates calls between models using observed outcomes and exploration. The default configuration chooses UCB and supplies a cost-aware coefficient. This is adaptation outside the LLM. It does not mean the LLM's next-token generator is itself a contextual-bandit implementation.

[Evolution configuration](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/config.py#L20), [AsymmetricUCB](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/llm/prioritization.py#L295), [Cost-aware default](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/defaults.py#L30), [Reward update from evaluated programs](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_runner.py#L4486).

### Important features beyond the basic loop

- Diff, full, and crossover mutation types. Default probabilities are 0.6, 0.3, and 0.1.
- Weighted, power-law, beam, and other implemented parent samplers.
- Novelty filtering using code embeddings and, when configured, an LLM comparison. Similarity is not correctness or scientific novelty.
- Textual evaluation feedback is supported but `use_text_feedback` defaults to false.
- A fix path operates when no correct programs are available. Patch retries are also configurable. It is not a general theorem-backed repair engine.
- Meta recommendations and optional system-prompt evolution. `evolve_prompts` defaults to false.
- Cost accounting and an optional API-cost stopping threshold. Concurrent in-flight requests still need attention when treating a budget as a hard cap.

[Mutation defaults](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/defaults.py#L13), [Parent selection](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/database/parents.py#L669), [Async novelty filter](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_novelty_judge.py#L17), [Fix path](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_runner.py#L3408), [Prompt evolution](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/prompt_evolver.py#L168).

### Evaluator interface

The job receives a candidate path and result directory. The evaluation helper writes `metrics.json` and a separate `correct.json`. This is useful for distinguishing speed from validity, but the actual validation function must come from us.

[Result contract](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/wrap_eval.py#L81), [Job configuration](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/launch/scheduler.py#L58), [Slurm submission](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/launch/slurm.py#L281).

**Fit for us**  
The most direct foundation for the existing cluster workflow. Extend the proposal/controller boundary for certificate restrictions and keep physics checks in a separately trusted evaluator.

## 2. OpenEvolve

### What it gives us

OpenEvolve emphasizes a diverse population. Its MAP-Elites database divides candidates into cells using features such as complexity and diversity, retaining strong examples from different cells. Rather than only keeping the single fastest program, it can retain a compact version, a structurally different version, and other useful alternatives.

Islands maintain separate feature maps and periodically exchange programs. Selection balances configured exploration, exploitation, and elites. This is not the same as learning a new selection algorithm.

[Database design](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L119), [Adding a candidate](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L213), [Sampling](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L402), [Migration](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L1833).

### Evaluation and feedback

The evaluator can define `evaluate_stage1`, `evaluate_stage2`, and `evaluate_stage3`. Thresholds decide whether a candidate advances. For example, compile first, test second, benchmark last. These stages must be implemented by the task author. Enabling the cascade option alone does not create checks.

Failures can produce stderr, traceback, timeout, and stage artifacts. Those artifacts can enter later prompts. This already goes beyond giving only a numerical score, but it is not automatically a learned logical restriction on future edits.

[Cascade configuration validation](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/evaluator.py#L101), [Cascade implementation](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/evaluator.py#L360), [Artifacts in prompts](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/prompt/sampler.py#L141).

### Important boundaries

- The model ensemble samples with configured weights. The inspected selector does not update weights from rewards like Shinka's UCB.
- A multidimensional feature grid is not automatically a Pareto-front optimizer. The implementation combines diversity coverage with a scalar fitness.
- The config explicitly says evaluator memory/CPU limits and distributed evaluation are not implemented. A config field is not proof of an enforced resource limit.
- Python subprocesses and thread timeouts should not be treated as a security sandbox.
- CLI-backed generation is available through a Claude Code provider. That is separate from a general evaluator-tool planner.

[Weighted model pool](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/llm/ensemble.py#L37), [Evaluator capabilities and unimplemented fields](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/config.py#L373), [Process-based execution](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/process_parallel.py#L1).

**Fit for us**  
A useful baseline for checking whether certificate control improves on a strong population search with staged tests and failure feedback. Also useful when we want different implementation families rather than small variations of the fastest candidate.

## 3. EvoX inside SkyDiscover

### What changes

EvoX has two loops.

1. The inner loop generates and evaluates solution programs.
2. The outer loop generates Python code for the database/search policy itself when progress stalls.

The generated `EvolvedProgramDatabase` controls how programs are stored and how parents and context examples are selected. EvoX also generates task-specific exploration and refinement guidance. This is a broader change than picking a different model or revising one prompt.

The controller's default stagnation threshold uses improvement greater than 0.01 and a switch window derived from 10% of the iteration budget unless configured otherwise. That is a score-scale-sensitive default, not a universal stopping rule.

[Co-evolution controller](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L33), [Stagnation trigger](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L247), [Seed database](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/database/initial_search_strategy.py#L18), [Variation-operator generation](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L345).

### How a new strategy is checked

The strategy evaluator checks the expected class and interface, adding and retrieving programs, the shape of sampled results, preservation of measured metrics, error-valued metrics, and compatibility with migrated programs.

After validation, EvoX loads the new database and migrates prior programs. If it fails during use, the controller can restore the previous strategy and preserve newly discovered programs. This rollback is fault recovery, not CDCL backjumping over a proof-derived conflict.

These are concrete software-contract tests. They do not prove that a strategy is correct for every possible history or that generated Python is safe to execute.

[Strategy validator](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/database/search_strategy_evaluator.py#L57), [Strategy replacement](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L477), [Fallback and preservation](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L530).

The outer loop scores a strategy from the improvement achieved during its window, weighted by starting score and divided by the square root of the horizon. It does not retrain the underlying LLM.

[Search-window score](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/utils/search_scorer.py#L50).

### What belongs to SkyDiscover rather than EvoX

Python, persistent Docker, and Harbor evaluators, a monitor, external framework adapters, and optional agentic file-reading/search support are shared infrastructure. The inspected agentic generator exposes `read_file` and `search`, not an unrestricted formal-methods tool planner.

Other algorithms, including AdaEvolve, are separate choices in the repository. Do not attribute AdaEvolve's UCB/island policy to EvoX just because both ship together. SkyDiscover's broader synthesis tooling is also distinct from the EvoX optimization loop.

[Container evaluator and train/test modes](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/evaluation/container_evaluator.py#L19), [Agentic generator](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/llm/agentic_generator.py#L1), [Algorithm registration](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/route.py#L58).

**Fit for us**  
The most relevant of these three for studying whether the search procedure itself should evolve. It also increases the trusted-code boundary. Certificate soundness and final acceptance should not become editable parts of the evolved strategy.

## A small example in plain words

Suppose the task is to make a CPU function run faster on a GPU.

- **Shinka** might choose a model that has recently produced useful edits, generate a loop rewrite, send it to a Slurm evaluator, and retain its score and failure details.
- **OpenEvolve** might keep separate families of loop, layout, and scheduling changes, reject a compilation failure early, and benchmark only candidates that pass earlier stages.
- **EvoX** might notice that the search is stuck, generate a new policy that selects parents and combines previous examples differently, test that policy, and resume with the accumulated candidate history.

These are illustrations of the mechanisms, not experiments run in this project. None guarantees that an incorrect numerical rewrite will be rejected unless the evaluator actually checks for it.

## What this means for CDES

Do not claim that failure feedback, retries, novelty filtering, agentic generation, or self-adjusting search is absent from the baselines.

The useful distinction to implement and measure is **justified restrictions that the controller enforces**, with explicit assumptions, source binding, and targeted undo of incompatible decisions. A negative test is evidence about a candidate, not automatically a universally valid clause.

A clean extension boundary would keep three things outside the mutator and any evolved search strategy

- The definition of correctness and the final audit.
- Validation of proposed certificate restrictions and their scope.
- Enforcement that cannot be bypassed by a new sampling policy.

This is a design recommendation, not a claim that a new CDES integration was built here.

## Compatibility findings in these exact checkouts

1. **SkyDiscover to Shinka is not current-API compatible.** The adapter imports `shinka.core.runner.EvolutionConfig` and `AsyncEvolutionRunner`. The pinned Shinka has no `core/runner.py` and exports `ShinkaEvolveRunner` instead. Its adapter-written evaluator also emits only `metrics.json`, while the current Shinka helper has a separate correctness file. Merely changing one class name may not be sufficient.
2. **The OpenEvolve diff flag mapping is inconsistent.** SkyDiscover assigns `oe.diff_based_generation`, while the pinned OpenEvolve config and worker read `diff_based_evolution`. In this code path the intended override can be ignored.
3. **An EvoX README path is stale.** It names `coevolve_controller.py`, while the implementation is `controller.py`. The code guide uses the real path.

[Shinka config import](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/extras/external/shinkaevolve_backend.py#L25), [Old runner and evaluator bridge](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/extras/external/shinkaevolve_backend.py#L161), [Current Shinka exports](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/__init__.py#L1), [Diff-setting bridge](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/extras/external/openevolve_backend.py#L123), [Actual OpenEvolve setting](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/config.py#L436).

These are source-confirmed compatibility findings, not a report from an installed cross-framework runtime. We have not patched upstream code.

## Verification and scope

The static audit records commit hashes, parses selected source files without importing them, checks implementation symbols, and reproduces the two adapter-name mismatches. It also confirms that the three upstream working trees are unchanged.

No LLM requests, benchmark evaluations, cluster jobs, dependency installations, or framework test suites were run. Claims about relative search quality, wall time, dollar efficiency, or correctness improvement require a matched experiment. The paper links below describe the authors' reported studies, not results independently reproduced here.

- [ShinkaEvolve paper](https://arxiv.org/abs/2509.19349)
- [EvoX paper](https://arxiv.org/abs/2602.23413)
- [OpenEvolve repository and citation instructions](https://github.com/algorithmicsuperintelligence/openevolve)

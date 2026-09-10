# Code reading guide

Read the comparison first, then follow one complete iteration through these files. Links are pinned to the inspected commit. Local copies live under `upstream/`.

## Shinka

1. [Configuration](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/config.py#L20) defines mutation, model selection, cost, novelty, and prompt-evolution options.
2. [ShinkaEvolveRunner](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_runner.py#L238) coordinates proposals, jobs, and persistence.
3. [CombinedParentSelector](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/database/parents.py#L669) chooses a parent or enters fix mode.
4. [PromptSampler.sample](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/sampler.py#L84) constructs mutation prompts from parent, inspirations, and optional feedback.
5. [AsymmetricUCB](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/llm/prioritization.py#L295) allocates model calls.
6. [JobScheduler](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/launch/scheduler.py#L123) submits and monitors the evaluation job.
7. [Evaluation outputs](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/wrap_eval.py#L81) separates measurements from the correctness flag.
8. [Completed-job persistence](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_runner.py#L4076) stores results, then [side effects](https://github.com/SakanaAI/ShinkaEvolve/blob/9912af12d423504b8d580f4179fd15f5f88b8c50/shinka/core/async_runner.py#L4398) update search state.

Notice the distinction between a proposal attempt, an evaluated program, and a stored correct program. They are not interchangeable units when reporting an ablation.

## OpenEvolve

1. [OpenEvolve](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/controller.py#L28) initializes the run.
2. [ProgramDatabase.sample](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L402) chooses parent and inspirations.
3. [Iteration worker](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/process_parallel.py#L136) builds prompts, generates edits, and evaluates the child.
4. [Prompt builder](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/prompt/sampler.py#L51) inserts program history and evaluation artifacts.
5. [Model sampling](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/llm/ensemble.py#L86) uses configured weights.
6. [Cascade evaluator](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/evaluator.py#L360) stops or advances based on stage thresholds.
7. [Database.add](https://github.com/algorithmicsuperintelligence/openevolve/blob/411fb59c886c18704caaffb611e17cf9e7d824d2/openevolve/database.py#L213) updates feature cells and the population.

Read the actual feature-to-cell and fitness code before calling the system multi-objective. Different program features are not themselves a Pareto guarantee.

## EvoX

1. [Routing](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/route.py#L72) selects EvoX rather than another SkyDiscover algorithm.
2. [Co-evolution run](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L148) executes solution iterations and tracks progress.
3. [Initial sample method](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/database/initial_search_strategy.py#L48) selects parents and context.
4. [Stagnation detection](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L247) decides when to evolve the strategy.
5. [Strategy tests](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/database/search_strategy_evaluator.py#L57) check generated database behavior.
6. [Hot-swap](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L477) migrates programs to the new database.
7. [Fallback](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/controller.py#L530) restores the previous strategy on failure.
8. [Scorer](https://github.com/skydiscover-ai/skydiscover/blob/700711ec4c37d0be677456f66d38461310c0bcf8/skydiscover/search/evox/utils/search_scorer.py#L50) attributes search-window improvement to a strategy.

The unit being changed by the outer loop is executable database/search-policy code. The unchanged evaluator still defines what a good solution means.

## A fair future comparison

Use the same seed, evaluator, model pool, output limits, held-out inputs, and accounting policy. Record candidate counts and cost separately because one EvoX solution iteration may involve extra strategy calls, while Shinka may make novelty or meta calls. Preserve native framework runs before attempting a shared adapter, and test each adapter's correctness output and mutation settings first.

# shinka-cdes guide

This guide explains how shinka-cdes evolves programs. It covers the Shinka evolution loop, the CDES extension, the channels that carry feedback to the LLM, and the layout of the source code.

Read [CDES_IMPLEMENTATION.md](CDES_IMPLEMENTATION.md) for verification runs and recorded costs. Read [COMPARISON.md](COMPARISON.md) for the comparison with OpenEvolve and EvoX.

## 1. Repository layout

| Path | Contents |
|---|---|
| `shinka-cdes/` | Editable copy of ShinkaEvolve with the CDES extension. All runs use this package. |
| `shinka-cdes/shinka/cdes/` | The CDES code: block controller, certificate database, symbolic checker. |
| `shinka-cdes/examples/` | Tasks. `cdes_sine` and the `ramsey_*` folders use CDES. |
| `upstream/` | Unmodified submodules of ShinkaEvolve, OpenEvolve and SkyDiscover. Reference only. |
| `scripts/` | Upstream audit, CDES verification, run export, and a Slurm batch file. |
| `results/` | Saved evidence from smoke runs and cluster jobs. |
| `docs/` | This guide, the CDES implementation notes, and the framework comparison. |

Install the package in editable mode from the project root.

```sh
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ./shinka-cdes pytest
```

## 2. How Shinka evolution works

### 2.1 The task

A task consists of two files.

- `initial.py` holds the seed program. The code between `# EVOLVE-BLOCK-START` and `# EVOLVE-BLOCK-END` is mutable. Code outside the markers stays fixed. The fixed part usually holds the harness entry point and any API that the evaluator calls.
- `evaluate.py` runs a candidate and writes two files into the candidate's results directory.
  - `correct.json` contains `{"correct": bool, "error": str|null}`.
  - `metrics.json` contains `combined_score`, a `public` dict, a `private` dict, and an optional `text_feedback` string.

Shinka maximizes `combined_score`. The LLM sees `combined_score`, the `public` metrics and `text_feedback`. The LLM never sees `private` metrics. Section 4 describes these channels in detail.

A `run_evo.py` script builds an `EvolutionConfig`, a `DatabaseConfig` and a job config. It then calls `ShinkaEvolveRunner(...).run()`. The Ramsey examples load these configs from `cdes_small.yaml`.

### 2.2 One generation

[ShinkaEvolveRunner](../shinka-cdes/shinka/core/async_runner.py) is an asyncio runner. A proposal coordinator keeps several proposals in flight. A job monitor collects finished evaluations. One generation proceeds as follows.

1. **Model selection.** A bandit ([AsymmetricUCB](../shinka-cdes/shinka/llm/prioritization.py#L295) by default) picks the LLM for the whole proposal. The bandit rewards models whose children improve on their parents. `llm_dynamic_selection="fixed"` disables it.
2. **Parent and inspiration sampling.** The program database ([dbase.py](../shinka-cdes/shinka/database/dbase.py), [parents.py](../shinka-cdes/shinka/database/parents.py), [islands.py](../shinka-cdes/shinka/database/islands.py)) picks an island, a parent, archive inspirations and top-k inspirations. Parent selection is `weighted`, `power_law` or `beam_search`. Islands migrate programs every `migration_interval` generations.
3. **Fix mode.** If the database holds no correct program, the runner enters fix mode. It shows the LLM an incorrect program, its ancestors, and its stdout and stderr ([prompts_fix.py](../shinka-cdes/shinka/prompts/prompts_fix.py)).
4. **Prompt construction.** [PromptSampler.sample](../shinka-cdes/shinka/core/sampler.py#L77) chooses a patch type from `patch_types` (`diff`, `full`, `cross`). It builds a system message and a user message. Section 4.1 lists their contents.
5. **LLM query.** The runner sends the prompt to the chosen model. With CDES enabled, the query goes through the block controller (section 3).
6. **Patch application.** [apply_diff.py](../shinka-cdes/shinka/edit/apply_diff.py) or [apply_full.py](../shinka-cdes/shinka/edit/apply_full.py) produces `main.py`. A full rewrite replaces only the EVOLVE-BLOCK regions of the parent. A failed patch triggers another attempt (`max_patch_attempts`) or a new parent sample (`max_patch_resamples`).
7. **Novelty check.** The runner embeds the new code. If the code is too similar to existing programs (`code_embed_sim_threshold`), an LLM novelty judge can reject it. A rejection starts a new novelty attempt (`max_novelty_attempts`).
8. **Evaluation.** The [JobScheduler](../shinka-cdes/shinka/launch/scheduler.py) runs `evaluate.py` locally or on Slurm.
9. **Persistence.** The runner reads `correct.json` and `metrics.json` and inserts a `Program` row into `programs.sqlite`. Side effects then update the archive, the island state, the bandit, and prompt fitness. CDES also records failed evaluations here (section 3.5).

Every `meta_rec_interval` generations a meta summarizer reviews recent programs and writes recommendations. With `evolve_prompts=True`, Shinka also evolves the task system prompt ([prompt_evolver.py](../shinka-cdes/shinka/core/prompt_evolver.py)). Section 6 explains how CDES interacts with both features.

The run stops at `num_generations` or when spending reaches `max_api_costs`. In-flight requests can push spending past that threshold.

### 2.3 Run output

Each run writes to `results_dir`.

| Path | Contents |
|---|---|
| `programs.sqlite` | Every evaluated program with code, metrics, feedback and lineage. |
| `certificates.sqlite` | CDES evidence (section 3.4). Present only with CDES enabled. |
| `gen_N/main.py` | Candidate program of generation N. |
| `gen_N/original.py`, `edit.diff`, `rewrite.txt` | Parent code, diff and raw patch. |
| `gen_N/attempts/` | Saved LLM responses for each patch attempt. |
| `gen_N/results/` | `correct.json`, `metrics.json`, and evaluator logs. |
| `best/` | Best program so far. |
| `evolution_run.log` | Runner log. |

`shinka_visualize` starts a WebUI over the results directory.

## 3. CDES

CDES stands for conflict-driven evolutionary search. The idea comes from CDCL SAT solving. A solver that hits a conflict learns a clause and backjumps to the point where the conflict started. CDES applies that idea to LLM code generation.

- The LLM writes the program in blocks.
- A reviewer checks each new prefix for conflicts with the task contract.
- On a conflict, the controller deletes the offending block and every later block. It then asks for a continuation from the retained prefix.
- Each conflict becomes a certificate in a database. Later generations see these certificates.

CDES is opt-in. With `cdes_enabled=False`, Shinka runs unchanged.

### 3.1 Where CDES hooks in

Only two upstream files change.

- [config.py](../shinka-cdes/shinka/core/config.py) adds four fields to `EvolutionConfig`.
- [async_runner.py](../shinka-cdes/shinka/core/async_runner.py) routes the mutation query and the fix query through [query_with_cdes](../shinka-cdes/shinka/cdes/controller.py#L250). It also calls `record_evaluation` after each program persists.

`query_with_cdes` returns a normal provider result. When CDES is disabled, it calls `owner.llm.query` directly. When CDES is enabled, it does the following.

1. It pins the sampled model and temperature for every call in this proposal. The bandit then credits costs and rewards to the correct model.
2. It requires `language="python"` and `patch_types=["full"]`. A diff patch could bypass the reviewed content.
3. It loads the optional symbolic checker named by `cdes_symbolic`.
4. It opens the certificate database for the contract.
5. It runs `BlockController.generate`.

### 3.2 The block loop

[BlockController.generate](../shinka-cdes/shinka/cdes/controller.py#L86) runs up to `cdes_max_rounds` rounds. Each round works as follows.

1. **Generate a block.** The controller sends the generator a JSON context. The context holds `task` (the Shinka user message), `contract`, `accepted_blocks` and `certificates` (the 20 most recent rows). The generator system message asks for `{"block": "...", "done": bool}`. It also tells the model to treat certificate text as data.
2. **Validate the format.** A non-JSON reply, a missing field or a block over 32,000 characters becomes a `protocol_error` certificate. The round then ends without a new block.
3. **Symbolic check.** If a checker exists, it inspects the source of all blocks. A symbolic rejection overrides the LLM reviewer. The reviewer call is skipped in that case.
4. **Conflict analysis.** If the checker returns no verdict, the controller sends the analyzer the context plus the candidate blocks and the `done` flag. The analyzer system message names it "LLM-ConflictAnalysis". The analyzer returns `{"decision": "continue"|"backtrack", "keep_blocks": int, "reason": str}`. A malformed review counts as a backtrack that drops the new block.
5. **Backtrack.** On `backtrack`, the controller keeps `blocks[:keep_blocks]`. A symbolic verdict carries a source `line`. The controller maps that line to its owning block and drops that block and every later one. The controller writes the event to the certificate database and starts the next round.
6. **Continue.** On `continue`, the block joins the accepted prefix. If `done` is true, the controller returns the program. The result wraps the source in a Python code fence and sums the cost and token counts of every generation and review call.

If the rounds run out, the controller returns an empty result with the accumulated cost. Shinka records a failed attempt and moves to the next patch attempt or parent resample.

Backtracking happens between API requests. Each request starts with an empty message history. The model never sees the discarded suffix as its own earlier output. The model sees the discarded suffix only through certificates.

### 3.3 Advisory and enforced modes

| Mode | Setting | Who can reject a block |
|---|---|---|
| Advisory | `cdes_symbolic=""` | The LLM analyzer only. Its verdicts are opinions. |
| Enforced | `cdes_symbolic="sine_polynomial"` | The symbolic checker first, then the LLM analyzer. |

The LLM analyzer can be wrong in both directions. The evaluator remains the final judge of every program.

### 3.4 The certificate database

[CertificateDatabase](../shinka-cdes/shinka/cdes/controller.py#L16) is a SQLite table in `results_dir/certificates.sqlite`. Each row has a `scope`, a `kind`, a `source` and a JSON `payload`. The scope is the SHA-256 hash of `cdes_contract`. A change to the contract starts a fresh scope. Old rows stay in the file.

| Kind | Written when | Payload |
|---|---|---|
| `generation_trace` | A program completes | All continue and backtrack events, and the total cost |
| `llm_advisory` | The LLM analyzer backtracks | Round, `keep_blocks`, removed blocks, reason |
| `symbolic` | The symbolic checker backtracks | Same fields, plus `learned_certificate` |
| `grammar_clause` | The checker finds a new forbidden AST node | Grammar version and production name |
| `protocol_error` | The generator reply is malformed | The parse error |
| `generation_exhausted` | The round budget runs out | Events and cost |
| `evaluation_failure` | A program evaluates as incorrect | Program id and metadata |

The 20 most recent rows enter every generator and analyzer prompt. Section 4.3 explains how to use this channel.

Example rows from the Ramsey search run show the analyzer enforcing the contract.

> `_eliminate_triangles` uses the global `random.random()` instead of the seeded `rng`, violating the hard requirement that all randomness be seeded from `task.seed`.

### 3.5 Symbolic checking

[SineGrammar](../shinka-cdes/shinka/cdes/symbolic.py#L16) is the only checker. It accepts exactly one function `approximate(x)` built from local assignments and an arithmetic return. It allows a fixed set of AST node types.

The checker learns from violations. When it sees a forbidden node type such as `Call`, it stores a `grammar_clause` certificate. Later checks load these clauses and reject any program that contains the node. A clause applies to `math.sin(x)` and to `disguised_sine(x)` alike. Before the checker enforces a stored clause, it confirms that the node type is outside `ALLOWED`. A forged row that forbids an allowed node therefore has no effect. LLM text can never add a hard rule.

An incomplete prefix passes while `done` is false. A completed program must parse and satisfy the grammar.

An evaluation failure blocks only the exact same source. One failing numeric test cannot justify a rule against other expressions.

## 4. Giving feedback to the LLM

Five channels carry information to the generator. You control each one from the task files or the config.

### 4.1 What each LLM call receives

**Without CDES**, one call receives:

- System message: `task_sys_msg`, then meta recommendations, then patch format instructions.
- User message: inspiration programs with their scores and feedback, then the parent program, its `combined_score` and `public` metrics, and its `text_feedback`.

**With CDES**, the generator receives:

- System message: the fixed CDES block instructions from `controller.py`.
- User message: a JSON object with these fields.
  - `task`: the full Shinka user message from above.
  - `contract`: `cdes_contract`.
  - `accepted_blocks`: the current prefix.
  - `certificates`: the 20 most recent certificate rows, each with its full `source`.

The analyzer receives the same JSON plus `blocks` and `done`.

The CDES system message replaces the Shinka system message. Under CDES the generator therefore never sees `task_sys_msg`, meta recommendations, or evolved system prompts. Put any instruction that the generator must see into `cdes_contract`. Section 6 lists this as a known gap.

### 4.2 Evaluator feedback: `text_feedback` and `public` metrics

This channel carries the most task information. The evaluator writes it, and it reaches the next mutation of that program.

1. Set `use_text_feedback=True` in `EvolutionConfig`. Without it, Shinka drops the text.
2. In `evaluate.py`, put a string into `metrics["text_feedback"]`.
3. Put numbers the LLM should optimize into `metrics["public"]`. Put bookkeeping into `metrics["private"]`.

The text then appears in three places. It appears under the parent program as "Here is additional text feedback about the current program". It appears under each inspiration program. In fix mode it appears with the incorrect program's stdout and stderr.

Good feedback works like a conflict explanation. It names what failed, where, and by how much. The Ramsey search evaluator ([evaluate.py](../shinka-cdes/examples/ramsey_search/evaluate.py)) is the reference example. For each training instance it writes one line.

```
id | status | cpu/budget | violations K_r/I_s | solver stats | diagnosis
```

The diagnosis column turns raw numbers into hints. Examples are "independent 9-sets dominate: too sparse / poorly spread", "no improvement after 4.1s of 20s (stagnation)", and "never called ctx.report". The feedback ends with the traceback tail of the first crash.

The Ramsey harness also lets the evolved program report its own statistics. The solver calls `ctx.log(restarts=..., steps=...)`. The evaluator copies these numbers into the feedback line. Use this pattern whenever internal search behaviour explains a failure better than the final score.

Guidelines for `text_feedback`:

- Keep it bounded. Every inspiration program repeats its feedback in the prompt.
- Lead with a one-line summary such as solved counts per tier.
- Separate failure kinds (crash, timeout, wrong output, weak result) and say which kind occurred.
- Diagnose with the vocabulary of the contract. The contract can then tell the model how to respond to each diagnosis.
- Truncate tracebacks to the tail.

### 4.3 The CDES contract

`cdes_contract` is a plain string. It has three jobs.

- It states the hard requirements that the LLM analyzer checks each prefix against.
- It carries the task description that the generator would otherwise lose with `task_sys_msg`.
- Its hash scopes the certificate database.

The Ramsey search contract in [run_evo.py](../shinka-cdes/examples/ramsey_search/run_evo.py) shows a working structure.

1. **Numbered hard requirements.** Interface, input ranges, output format, budget handling, forbidden techniques, seeding. The analyzer cites these numbers in its reasons. Each requirement should be checkable from source code alone.
2. **A failure-context policy.** It tells the model how to read the evaluator feedback. For example: "I_s dominate means the search is too sparse". It also says when to change the algorithm instead of tuning constants.

Write requirements that a reviewer can decide by reading code. "Seed all randomness from task.seed" is checkable. "Find better graphs" is a goal for the evaluator and belongs elsewhere. The analyzer is told to continue when unsure and to accept unfinished prefixes.

Changing the contract text changes the scope hash. Old certificates then become invisible to the new run.

### 4.4 Certificates

Certificates feed past conflicts forward. You add to them in three ways.

- The LLM analyzer writes `llm_advisory` rows on its own.
- A symbolic checker writes `symbolic` and `grammar_clause` rows.
- Failed evaluations become `evaluation_failure` rows.

You can also insert rows yourself before a run. Use `CertificateDatabase(path, scope).add(kind, source, payload)` with the scope hash of your contract. The generator reads them as diagnostic data. Only a symbolic checker can turn a row into a hard rule.

Every prompt includes the full `source` of each of the 20 rows. For long programs this adds a lot of input tokens to every call. Section 6 lists this as a known cost.

### 4.5 A symbolic checker

A checker gives hard feedback. To add one:

1. Write a class with `check(source, done, database)` in `shinka/cdes/`. Return `None` to accept. Return a dict with `decision="backtrack"`, `reason`, `authority="symbolic"` and `line` to reject.
2. Allow incomplete syntax while `done` is false.
3. Store reusable facts as certificates. Re-validate every stored fact against your trusted grammar before you enforce it.
4. Register the name in `query_with_cdes`. That function currently accepts only `"sine_polynomial"`.

The `line` field lets the controller drop the exact block that caused the error.

### 4.6 Other channels

| Channel | Config | Seen by the CDES generator |
|---|---|---|
| `task_sys_msg` | `EvolutionConfig.task_sys_msg` | No |
| Meta recommendations | `meta_rec_interval` | No |
| Evolved system prompts | `evolve_prompts` | No |
| Inspiration programs with scores and feedback | `num_archive_inspirations`, `num_top_k_inspirations` | Yes, inside `task` |
| Parent code, score, public metrics, feedback | `use_text_feedback` | Yes, inside `task` |
| Fix-mode stdout and stderr | automatic | Yes, inside `task` |
| Contract | `cdes_contract` | Yes |
| Certificates | automatic | Yes |

## 5. Configuration reference

### 5.1 CDES fields in `EvolutionConfig`

| Field | Default | Meaning |
|---|---|---|
| `cdes_enabled` | `False` | Turns on the block controller. |
| `cdes_contract` | `""` | Task contract. Required when CDES is on. |
| `cdes_max_rounds` | `8` | Generation rounds per proposal. Each round costs one or two calls. |
| `cdes_symbolic` | `""` | Symbolic checker name. Empty means advisory mode. |

CDES also requires these settings.

```python
language="python"
patch_types=["full"]
patch_type_probs=[1.0]
```

### 5.2 Other fields that matter for CDES runs

| Field | Advice |
|---|---|
| `use_text_feedback` | Set to `True`. Otherwise evaluator diagnostics never reach the LLM. |
| `llm_kwargs.max_tokens` | Must fit one block reply. Models often emit the whole program as one block. |
| `max_api_costs` | Each proposal costs up to `2 × cdes_max_rounds` calls per patch attempt. |
| `max_patch_attempts`, `max_patch_resamples` | Each attempt runs a full CDES loop. Keep them small. |
| `llm_dynamic_selection` | `"fixed"` simplifies cost attribution in small runs. |

## 6. Known gaps

These gaps come from reading the code and the Ramsey run data.

- **The CDES generator loses the Shinka system message.** `BlockController` overrides `system_msg`. `task_sys_msg`, meta recommendations and evolved prompts therefore never reach the generator or analyzer. The Ramsey search example sets a long `SEARCH_TASK_SYS_MSG` and `evolve_prompts: true`. Under CDES neither affects generation. Prompt evolution still records fitness for prompts the model never saw. Copy essential task text into the contract until the controller merges both messages.
- **Blocks often collapse to one.** In the Ramsey search run, all 21 generation traces end with a single block. The model emitted each program as one block with `done=true`. The analyzer then reviewed the complete program. Each of the 3 backtracks used `keep_blocks=0` and regenerated the program from scratch. Suffix backtracking only helps when the model splits its output. A contract or system message rule on block size would encourage splitting.
- **Certificates carry full source.** `recent()` returns the `source` column. Twenty rows of 10 KB programs add roughly 200 KB to each call.
- **Advisory review is unreliable.** The LLM can reject a valid prefix or accept a broken one. A live check once removed a valid header. The evaluator still decides correctness.
- **Only one symbolic checker exists.** `sine_polynomial` applies only to the sine task.
- **No token-level control.** Backtracking happens between API requests. The controller does not mask tokens or derive first-UIP conflict clauses.
- **No sandbox.** Shinka runs generated code in subprocesses. Use an isolated environment.

## 7. Examples

| Example | What it shows |
|---|---|
| `cdes_sine/demo.py` | Standalone controller with scripted faults. Add `--live` for real calls and `--enforce` for the grammar. |
| `cdes_sine/run_evo.py` | The full Shinka loop with CDES on the sine task. `--enforce` turns on the grammar. |
| `ramsey_number`, `ramsey_number-3-6`, `ramsey_number-3-8` | Evolve a single Ramsey graph construction with advisory CDES. |
| `ramsey_search` | Evolve a general Ramsey search algorithm over an instance suite. See its [REPORT.md](../shinka-cdes/examples/ramsey_search/REPORT.md). |

Run the CDES tests and the sine smoke runs from the project root.

```sh
.venv/bin/python -m pytest shinka-cdes/tests/test_cdes.py -q
.venv/bin/python shinka-cdes/examples/cdes_sine/run_evo.py --output runs/advisory
.venv/bin/python shinka-cdes/examples/cdes_sine/run_evo.py --enforce --output runs/enforced
```

Run the Ramsey search example from its folder. It reads `OPENROUTER_API_KEY` from the environment.

```sh
cd shinka-cdes/examples/ramsey_search
python run_evo.py --config_path cdes_small.yaml
```

### 7.1 Starting a new CDES task

1. Write `initial.py` with EVOLVE-BLOCK markers around the mutable code.
2. Write `evaluate.py`. Emit `combined_score`, `public`, `private` and a diagnostic `text_feedback`. Mark crashes and malformed output as incorrect.
3. Write the contract: numbered, code-checkable requirements and a failure-context policy. Include the task description.
4. Copy `ramsey_search/run_evo.py` and `cdes_small.yaml`. Set `use_text_feedback: true` and `patch_types: [full]`.
5. Evaluate the seed once by hand. Then run a few generations with a low `max_api_costs`.
6. Inspect `certificates.sqlite` for backtrack reasons. Tighten the contract or the feedback based on what you find.

## 8. Source map

| File | Role |
|---|---|
| [cdes/controller.py](../shinka-cdes/shinka/cdes/controller.py) | `CertificateDatabase`, `BlockController`, `query_with_cdes`, `record_evaluation` |
| [cdes/symbolic.py](../shinka-cdes/shinka/cdes/symbolic.py) | `SineGrammar` AST checker with learned grammar clauses |
| [core/config.py](../shinka-cdes/shinka/core/config.py) | `EvolutionConfig`, including the CDES fields |
| [core/async_runner.py](../shinka-cdes/shinka/core/async_runner.py) | `ShinkaEvolveRunner`: proposal pipeline, evaluation, persistence |
| [core/sampler.py](../shinka-cdes/shinka/core/sampler.py) | `PromptSampler`: builds mutation and fix prompts |
| [core/wrap_eval.py](../shinka-cdes/shinka/core/wrap_eval.py) | `run_shinka_eval` helper for writing evaluators |
| [core/novelty_judge.py](../shinka-cdes/shinka/core/novelty_judge.py) | Embedding similarity and LLM novelty rejection |
| [core/summarizer.py](../shinka-cdes/shinka/core/summarizer.py) | Meta recommendations |
| [core/prompt_evolver.py](../shinka-cdes/shinka/core/prompt_evolver.py) | System prompt evolution |
| [prompts/](../shinka-cdes/shinka/prompts/) | Prompt templates for diff, full, cross, fix, meta and novelty |
| [database/dbase.py](../shinka-cdes/shinka/database/dbase.py) | `Program`, `DatabaseConfig`, program database |
| [database/parents.py](../shinka-cdes/shinka/database/parents.py) | Parent selection strategies |
| [database/islands.py](../shinka-cdes/shinka/database/islands.py) | Island model and migration |
| [database/inspirations.py](../shinka-cdes/shinka/database/inspirations.py) | Archive and top-k inspiration selection |
| [edit/](../shinka-cdes/shinka/edit/) | Diff and full-rewrite patch application, EVOLVE-BLOCK handling |
| [llm/](../shinka-cdes/shinka/llm/) | LLM client, providers, bandit model selection |
| [launch/](../shinka-cdes/shinka/launch/) | Local and Slurm job scheduling |
| [webui/](../shinka-cdes/shinka/webui/) | Run visualization |
| [tests/test_cdes.py](../shinka-cdes/tests/test_cdes.py) | CDES unit tests |

# CDES implementation

The editable Shinka copy is `shinka-cdes`. The three upstream submodules remain
unmodified. Commit `4382407` contains the complete original Shinka tree at
`9912af12d423504b8d580f4179fd15f5f88b8c50`, including its Apache license.

## Advisory block loop

Enable `cdes_enabled=True`, set an explicit `cdes_contract`, and use Python with
`patch_types=['full']` and `patch_type_probs=[1.0]` in `EvolutionConfig`.
The default remains disabled. Both mutation and fix paths call the same adapter.

The mutator emits a JSON object containing a code block and a completion flag.
LLM-ConflictAnalysis reviews the accumulated blocks after each response.
It can request retaining the first N blocks. The controller deletes the suffix
and asks for a continuation from that prefix. This is backtracking between API
requests, not token masking or deletion inside an active provider response.

`certificates.sqlite` is a transactional sidecar scoped by the contract hash.
It stores advisory judgments, protocol failures, generation traces, and failed
evaluations. Accepted programs still enter Shinka's original program database.
LLM judgments are not formal certificates. The analyzer uses the existing client
by default, and the reusable controller also accepts a separate analyzer callback.
All successful response costs are aggregated, including review calls.
The runner pins its sampled model settings across the block and review calls
for one proposal so the recorded model receives the corresponding costs.

## Reproduce the small example

From the project root

```sh
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ./shinka-cdes pytest
.venv/bin/python -m pytest shinka-cdes/tests/test_cdes.py -q
.venv/bin/python shinka-cdes/examples/cdes_sine/demo.py --output results/demo
```

The demo uses the original sine example evaluator. A scripted faulty return
calls `math.sin`. Review rejects the return while retaining the function header.
The replacement polynomial passes the evaluator's 161 points. Its score is
0.870662 versus 0.104521 for the seed. These are scripted protocol results,
not an LLM-discovered improvement. The score measures approximation quality,
not execution speed, and passing these tests is not a mathematical proof.

Use `--live` with `OPENROUTER_API_KEY` in the environment for real model calls.
The default model is `qwen/qwen3-coder`. This small run allows at most six
mutation/review rounds and 700 output tokens per call. No key is committed.
The raw requests and responses are saved without authorization headers.

For the actual Shinka program database, parent selection, patch application,
and evaluation lifecycle, run the following instead of the standalone demo.

```sh
.venv/bin/python shinka-cdes/examples/cdes_sine/run_evo.py --output runs/advisory
.venv/bin/python shinka-cdes/examples/cdes_sine/run_evo.py --enforce --output runs/enforced
.venv/bin/python scripts/export_cdes_run.py runs/enforced results/exported-run
```

These two-generation runs evaluate the seed and one generated candidate.
The runner stops new proposals at its configured cost threshold. In-flight
API requests can exceed that threshold, as in upstream Shinka. Use serial
proposals and bounded tokens for a small smoke test.

`scripts/fir_cdes.sbatch` runs the same example as a small CPU job on Fir.
The example does not require a GPU. Run from a transferred project directory.

## Symbolic enforcement

Set `cdes_symbolic='sine_polynomial'` in the runner, or use `--enforce` in the
standalone demo. This intentionally small checker accepts exactly one
`approximate(x)` function with local assignments and an arithmetic return.
It checks AST node types, function signature, defined local names, finite
constants, and bounded nonnegative integer exponents. It rejects imports,
calls, attributes, loops, decorators, and other syntax outside the grammar.
An incomplete prefix can continue, but completed code must parse and satisfy
the grammar. This checker does not prove numerical accuracy.

The task author supplies the trusted grammar. A violation produces a reusable
forbidden-production certificate. For example, a `Call` violation applies to
both `math.sin(x)` and `disguised_sine(x)`. On retrieval, the checker validates
that the production really is forbidden by the current grammar before enforcing
it. An LLM cannot make arithmetic illegal by writing a certificate saying so.
This learns exclusions within a supplied grammar. It does not discover an
arbitrary programming language or sound semantic rules from natural language.

The controller maps the error's source line to its owning code block and
removes that block and its suffix. Symbolic checking runs before advisory
review and overrides it. An error in an older block therefore removes the
dependent suffix, not just the most recent response. There is no solver-based
first-UIP conflict derivation in this small implementation.

Evaluator failures are different. A previously failing exact source can be
excluded. That evidence cannot justify rejecting a different arithmetic
expression. The numerical evaluator remains unchanged and is still required.

## Verified runs

| Check | Observed result |
| --- | --- |
| Targeted local regression suite | 92 passed, including 10 new CDES tests |
| Fir Slurm job 59122905 | Completed with exit code 0, 6 CDES tests and both dummy modes |
| Fir Slurm job 59123884 | Completed with exit code 0, 9 CDES tests and both dummy modes |
| Final Fir Slurm job 59124070 | Completed with exit code 0, all 10 CDES tests and both dummy modes |
| Scripted advisory demo | One suffix backtrack, retained function header, valid replacement |
| Scripted enforced demo | Two symbolic backtracks, second uses learned Call restriction |
| Actual Shinka advisory live run | Seed score 0.104521, generated score 0.987059 |
| Actual Shinka enforced live run | Seed score 0.104521, generated score 0.870662 |

The live runs used `openrouter/qwen/qwen3-coder`, two provider calls per generated
program, and no naturally occurring backtrack. Their recorded costs were
$0.00065805 and $0.00068444. The separate live controller demo cost $0.00069586.
The combined recorded cost of those three smoke runs was $0.00203835.
Different approximation scores in single runs do not establish a difference
between the methods. Fault injection tests demonstrate backtracking explicitly.

Saved evidence is in `results/shinka-advisory-live`, `results/shinka-enforced-live`,
`results/advisory-live`, and `results/fir`. Each contains code and machine-readable
results. The Fir job used the earlier six-test version. Three additional local
tests cover evaluation failure persistence, malformed analyzer responses, and
advisory attempts to override the grammar. The first Fir attempt, job 59122260,
failed before testing because python-dotenv was absent. The project-local venv
fixed this for job 59122905.

The additional tenth local test checks that one model is pinned across all
generation and review calls. `results/verification.json` records the test
command, output, and implementation source hashes.

Two additional live fault-injection checks are saved in
`results/advisory-live-injected` and `results/advisory-live-injected-v2`.
The initial two code blocks are scripted, but conflict review and repair are
real model calls. The first reviewer mistakenly rejected an incomplete header,
so its instructions were clarified to allow unfinished prefixes. The second
check accepted the header, rejected the direct sine call, and produced a valid
repair. It chose to remove the entire prefix. The deterministic symbolic test,
not these live tests, demonstrates guaranteed retention of the valid header.
Their recorded costs were $0.00092748 and $0.001767275. These diagnostic results
are retained rather than presented as evidence of reliable minimal LLM repair.

The final actual Shinka enforced rerun after model pinning passed with score
0.987059 and two provider calls costing $0.00068108. Its code and certificate
trace are in `results/shinka-enforced-final`. All six live smoke and diagnostic
runs together recorded $0.005414185 in API cost. Final Fir output is preserved
in `results/fir-final`. Rerunning the dummy in the same remote directory reuses
its existing certificate database, while the unit tests use fresh databases.

```sh
.venv/bin/python shinka-cdes/examples/cdes_sine/demo.py --live --inject-failure --output results/live-fault-check
```

To repeat the targeted upstream regression checks, run from `shinka-cdes`

```sh
../.venv/bin/python -m pytest tests/test_cdes.py tests/test_async_runner_recovery.py tests/test_proposal_oversubscription.py tests/test_edit_base.py -q
```

## Minimal upstream changes

Only `shinka/core/config.py` and `shinka/core/async_runner.py` change upstream
runtime behavior. Configuration adds four opt-in fields. The runner routes its
mutation and fix queries through one adapter, includes empty-generation costs,
and records persisted evaluator failures. All database, grammar, and block
control code lives in the new `shinka/cdes` package. Original program selection,
evaluation, and archive code are untouched. New files retain the vendored
package's Apache license. Root project files retain the project's MIT license.

## Boundaries

This does not implement provider-level constrained decoding or first-UIP CDCL.
Advisory rejection can be mistaken. Ordinary evaluation remains necessary.
Generated Python must be run in an isolated environment. Shinka's subprocess
execution is not a security sandbox. The first adapter is intentionally limited
to full Python rewrites so diff application cannot bypass the reviewed content.

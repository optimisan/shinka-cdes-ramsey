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

## Reproduce the small example

From the project root

```sh
uv venv .venv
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

`scripts/fir_cdes.sbatch` runs the same example as a small CPU job on Fir.
The example does not require a GPU. Run from a transferred project directory.

## Boundaries

This does not implement provider-level constrained decoding or first-UIP CDCL.
Advisory rejection can be mistaken. Ordinary evaluation remains necessary.
Generated Python must be run in an isolated environment. Shinka's subprocess
execution is not a security sandbox. The first adapter is intentionally limited
to full Python rewrites so diff application cannot bypass the reviewed content.

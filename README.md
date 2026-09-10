# shinka-cdes-general

Code-based comparison of ShinkaEvolve, OpenEvolve, and EvoX, with a starting point for future CDES integration.

## The shortest explanation

- **ShinkaEvolve** improves programs while adapting which LLM to use and managing concurrent experiments.
- **OpenEvolve** improves programs while maintaining a diverse population and filtering candidates through staged evaluations.
- **EvoX** improves programs and can also rewrite the search strategy that selects and combines past experience.

EvoX is part of **SkyDiscover**. This is not the unrelated EvoX numerical evolutionary-computation library. These are independent AlphaEvolve-inspired projects, not three releases of DeepMind's code.

## What is here

| Directory or file | Purpose |
| --- | --- |
| `upstream/shinkaevolve/` | Unmodified ShinkaEvolve clone |
| `upstream/openevolve/` | Unmodified OpenEvolve clone |
| `upstream/skydiscover/` | Unmodified SkyDiscover clone containing EvoX |
| [Framework comparison](docs/COMPARISON.md) | Functionality, differences, worked example, and implications for CDES |
| [Code reading guide](docs/CODE_GUIDE.md) | Where to start reading each implementation |
| [Revision lock](upstream-lock.json) | Exact source revisions inspected |
| [Static audit results](docs/STATIC_AUDIT.json) | Reproducible source checks and compatibility findings |

The upstreams are Git submodules. This keeps their histories and licenses separate and pins exact commits. This project's existing MIT license is preserved. Each upstream retains its own Apache-2.0 license and notices.

## Clone and inspect

```sh
git clone https://github.com/piyush-J/shinka-cdes-general.git
cd shinka-cdes-general
git submodule update --init --depth 1
python3 scripts/audit_upstreams.py
```

This fetches the three top-level submodules. SkyDiscover has its own optional nested benchmark submodules, which are not needed for this code comparison.

## Practical choice for our work

Start with Shinka for the existing Slurm-based CDES workflow. Use OpenEvolve as a diversity-search and staged-evaluation comparison. Use EvoX when the research question includes changing the search strategy itself.

This comparison is an engineering assessment from inspected code, not a benchmark ranking. It originally involved no model calls. The later CDES extension below has separately recorded tests and live smoke runs.

**Compatibility warning**

SkyDiscover's external Shinka adapter targets an older runner API. Its OpenEvolve adapter also assigns a differently named diff setting. The three freshly pinned versions should not be treated as a tested, plug-and-play unified installation. Details and reproducing checks are in the comparison and audit.

## CDES extension

`shinka-cdes/` is the editable complete Shinka copy. The original upstream
submodules remain unchanged. CDES adds opt-in blockwise generation,
LLM-ConflictAnalysis, a contract-scoped certificate database, and suffix
backtracking. See [implementation and dummy example](docs/CDES_IMPLEMENTATION.md).
Original Shinka defaults remain unchanged. No API credential is committed.

The optional symbolic checker learns reusable forbidden syntax patterns within
a task-supplied grammar. It can block a proposal despite LLM approval. It is
not token-level constrained decoding or a proof of numerical equivalence.

Verified on the sine example with 92 targeted local tests, successful Fir
Slurm job, and actual Shinka live smoke runs in advisory and enforced modes.
See [advisory code and results](results/shinka-advisory-live/summary.json),
[enforced code and results](results/shinka-enforced-live/summary.json), and
[Fir backtracking trace](results/fir/fir-enforced/result.json).

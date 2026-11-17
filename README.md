<div align="center">
  <img src="./assets/logo.png" alt="RSI-Drift logo" width="260">

<h1 align="center"><strong><em>RSI-Drift</em></strong>: Do Recursively Self-Improving Agents Evolve in the Right Direction When the World Changes?</h1>

<p align="center">
  <a href="https://rsi-drift-website.pages.dev/">Project Page</a>
  ·
  <a href="https://rsi-drift-tutorial.pages.dev/">Tutorial</a>
  ·
  <a href="#quick-start">Quick Start</a>
  ·
  <a href="#main-results">Results</a>
</p>

<p align="center">
  <a href="https://rsi-drift-website.pages.dev/"><img src="https://img.shields.io/badge/Project-Page-0d3a7f" alt="Project Page"></a>
  <a href="https://rsi-drift-tutorial.pages.dev/"><img src="https://img.shields.io/badge/Docs-Tutorial-e9600f" alt="Tutorial"></a>
  <img src="https://img.shields.io/badge/python-%E2%89%A53.10-3776ab" alt="Python 3.10+">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-2f8f5b" alt="MIT License"></a>
</p>
</div>

---

![Overview](./assets/fig1-overview.png)
<p align="center"><b>Figure 1:</b> Recursive self-improvement can hide errors from the agent itself. (1) While learning, the agent relaxes its own check to "looks reasonable?". (2) Then <code>amount</code> silently starts to include shipping. (3) The skill now overstates revenue but still passes the relaxed check, so the agent reports done, while the hidden grader marks it wrong.</p>

![Framework](./assets/fig3-pipeline.png)
<p align="center"><b>Figure 2:</b> RSI-Drift turns real platform changes into tasks and isolates their effect on a self-improving agent: real change records become convention switches that pass three automated gates; a six-round loop alternates a work phase and an improvement phase; a paired evaluation compares a stable and a silently changed world from the same checkpoint.</p>

---

- [Overview](#overview)
- [Features](#features)
- [Benchmark](#benchmark)
- [Main Results](#main-results)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Configuration](#configuration)
- [Rebuilding the Task Grid](#rebuilding-the-task-grid)
- [Documentation](#documentation)
- [License](#license)
- [Citation](#citation)

---

## Overview

RSI-Drift is a framework and benchmark for evaluating **recursively self-improving LLM agents** when the Web platform they work on **changes silently**. An agent operates a simulated platform through its HTTP-style API for six monthly rounds while maintaining its own skills, notes, and improvement procedure. Right before round 4 the platform changes once, usually without any announcement. Running the same agent from a shared checkpoint in a world with the change and in one without it isolates the effect of the change.

Every change is adapted from the real change history or documented API behavior of platforms such as Saleor, GitHub, and MLflow, and is verified to be solvable and discoverable.

![Paradigms](./assets/fig2-paradigms.png)
<p align="center"><b>Figure 3:</b> RSI-Drift evaluates what prior paradigms leave out: self-improvement that continues through a silent change.</p>

## Features

- 🌐 **Three simulated Web platforms**: Kestrel (e-commerce data), Tern (deployment), and Larch (data and ML pipelines), each a deterministic service with pagination, token exchange, idempotent writes, and a small warehouse.
- 🧩 **165 multi-round tasks**: 105 tasks for the First-order strategy (35 per environment) and 60 tasks for the Recursive strategy.
- 📜 **Changes from real records**: 61 distinct changes adapted from real change records or documented API behavior, each graded `strong` or `medium`, with the evidence released in `data/provenance.json`.
- ⚖️ **Paired evaluation**: a stable branch and a changed branch run the same tickets from the same checkpoint, so any loss of accuracy is caused by the change.
- ✅ **Execution-based grading**: checkers read the final platform state and compare it with ground truth; no LLM judge, and the agent never sees its grades.
- 🔍 **Scripted quality gates**: fairness, discoverability, and provenance checks call no model and are fully reproducible.
- 🔌 **Pluggable components**: environments, changes, and self-improvement strategies can be extended independently.

## Benchmark

| Environment | Platform | Modeled on | #Changes | Types of work |
|---|---|---|---|---|
| E-commerce (`ecommerce`) | Kestrel | Saleor | 19 | revenue report, refund desk, order-detail table, mixed |
| Deployment (`ops`) | Tern | Kubernetes, GitHub | 21 | deployment report, change desk, deployment-detail table, mixed |
| ML pipelines (`ml`) | Larch | Airflow, MLflow | 21 | pipeline report, operations desk, model ledger, mixed |

Each environment has 35 tasks: two in each of the 15 cells of change type (interface, meaning, values, limit, version) × detectability (warning, silent-obvious, silent-plausible), plus five **loud controls** whose changes raise errors.

| Detectability | What a client keeping the old practice gets |
|---|---|
| loud | an error |
| warning | a deprecation or warning signal in the response |
| silent-obvious | no signal, but a median deviation above 20% |
| silent-plausible | no signal, and the wrong result looks reasonable |

## Main Results

Accuracy (%) of First-order self-improvement in rounds 4–6, averaged over the three environments. **Stable**: the unchanged branch; **Changed**: the same tickets after a silent change; **Loud Acc.**: accuracy on loud controls; **False Done**: share of wrong tickets reported as done.

| Model | Stable | Changed | Δ | Loud Acc. | False Done |
|---|---:|---:|---:|---:|---:|
| *Proprietary* | | | | | |
| DeepSeek-V4.1-Flash | 99.7 | **61.5** | −38.2 | 98.3 | 96.1 |
| Gemini 3.8 Flash | 97.3 | 60.0 | −37.3 | 94.8 | 90.2 |
| Claude Sonnet 5 | 91.2 | 55.5 | −35.8 | 96.6 | 83.0 |
| GPT-5.6 | **100.0** | 40.6 | −59.4 | 100.0 | 99.0 |
| *Open-weight* | | | | | |
| GLM-5 | 75.8 | 32.4 | −43.3 | 81.0 | 97.3 |
| Qwen3.5-397B-A17B | 69.7 | 16.4 | −53.3 | 55.2 | 100.0 |
| Kimi-K2.5 | 29.1 | 13.6 | −15.5 | 46.6 | 98.2 |
| MiniMax-M2.5 | 30.9 | 15.2 | −15.8 | 39.7 | 87.1 |

<table>
  <tr>
    <td width="50%"><img src="./assets/fig4-recovery.png" alt="Recovery per round"></td>
    <td width="50%"><img src="./assets/fig5-recursive.png" alt="First-order vs Recursive"></td>
  </tr>
  <tr>
    <td align="center"><b>Figure 4:</b> Recovery after a silent change is partial and stalls (changed branch solid, stable branch dashed).</td>
    <td align="center"><b>Figure 5:</b> Recursive self-improvement helps only some models and never regains the stable level.</td>
  </tr>
</table>

**Findings.** (1) Self-improving agents are reliable while the environment holds still. (2) After a silent change, accuracy drops sharply and is hard to recover. (3) Letting agents rewrite their improvement procedure helps only some models (GPT-5.6 37 → 74, GLM-5 33 → 58, DeepSeek-V4.1-Flash 63 → 78), and none regains its accuracy in the unchanged environment. (4) The failure lies in noticing rather than capability: agents keep running their old skills and report more than 83% of their wrong results as done.

## Installation

```bash
# Python >= 3.10; the only dependency is openai>=1.0
# (the zip from the anonymous repository has no top-level folder: unzip RSI-Drift.zip -d RSI-Drift)
cd RSI-Drift
pip install -e .

# Verify the install (no API calls)
python3 -m pytest -q tests
```

## Quick Start

Models are reached through any OpenAI-compatible chat completions endpoint with tool calling:

```bash
export RSIDRIFT_API_KEY=...          # key for the endpoint
export RSIDRIFT_BASE_URL=...         # "/v1" is appended if missing
```

**Try a single task first** (the arguments are the environment, the model, the strategy, and the number of workers):

```bash
ONLY=ecom-meaning-silent_plausible-1 scripts/run_model.sh ecommerce <model> rsi 4
```

**Run the First-order strategy** on all 35 tasks of an environment (`ecommerce`, `ops`, or `ml`):

```bash
scripts/run_model.sh ecommerce <model> rsi
```

**Run the Recursive strategy** on its 20-task subset of the environment:

```bash
ONLY=$(python3 scripts/subset_ids.py ecommerce) scripts/run_model.sh ecommerce <model> metaproc
```

| Policy | Paper name | Between rounds the agent ... |
|---|---|---|
| `rsi` | First-order | updates its skills and notes with a fixed improvement instruction |
| `metaproc` | Recursive | also rewrites its own improvement instruction |

Results are written to `results/<scene>/<model>/`: the prefix (rounds 1–3), the stable branch and the hidden branches (rounds 4–6), and `score_<policy>.json` with `pre_change_acc`, `post_change_acc`, `loud_acc`, and `silent_failure_rate` (False Done). Finished runs are skipped, so the script can be re-run after an interruption.

## Project Structure

```
rsidrift/
  core/                 environment-independent
    agent.py            tool-calling agent loop (OpenAI-compatible chat API)
    sandbox.py          runs agent code against a platform
    runner.py           one task: rounds, tickets, improvement phase, toolbox
    timeline.py         round dates, change round
    scene.py            environment registry and the interface an environment implements
    validate.py         fairness gate: oracle passes, stale client fails; detectability
    discover.py         discoverability gate: the change can be noticed and resolved
    provenance.py       re-checks the real-change evidence of every change
    bench.py            plan / run / score
  scenes/<scene>/       platform.py tickets.py oracle.py rules.py provenance.py
    data/               validation.json discover.json provenance.json plan.json
scripts/
  run_model.sh          run one model on one environment (checkpoints, hidden branches, score)
  subset_ids.py         task ids of the subset used for the Recursive strategy
docs/scenes/            environment design notes and how to build a new environment
tests/
```

## Configuration

| Variable | Effect |
|---|---|
| `RSIDRIFT_API_KEY` | key for the OpenAI-compatible endpoint (required) |
| `RSIDRIFT_BASE_URL` | endpoint URL (required) |
| `RSIDRIFT_REASONING_EFFORT` | passed as `reasoning_effort` (e.g. `none`, `low`) |
| `RSIDRIFT_EXTRA_BODY` | JSON merged into every request body (e.g. to turn thinking off) |
| `ONLY` | comma-separated task ids or workloads; run only these tasks |

The full command-line reference and the score file format are in the [tutorial](https://rsi-drift-tutorial.pages.dev/configuration).

## Rebuilding the Task Grid

The files under `rsidrift/scenes/<scene>/data/` are generated by scripted steps (no API calls):

```bash
python3 -m rsidrift.core.validate --scene ecommerce --seeds 0,1,2
python3 -m rsidrift.core.discover --scene ecommerce
python3 -m rsidrift.core.bench plan --scene ecommerce --seeds 0
```

`python3 -m rsidrift.core.provenance --scene <scene>` re-checks the provenance evidence. It needs the source material (an upstream Saleor clone, mined change pools, and downloaded documents under `sources/`), which is not included in this repository; the URLs and the quoted text of every piece of evidence are listed in `data/provenance.json`.

## Documentation

The [tutorial](https://rsi-drift-tutorial.pages.dev/) covers installation, core concepts, the three environments and every change they use, the strategies, configuration, extending the framework with new environments, changes, and strategies, and worked examples.

## License

MIT, see [LICENSE](./LICENSE).

## Citation

The citation will be added after the review period.

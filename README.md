# RLVR Coding Environment

[![CI](https://github.com/SamH135/RL-Env-coding-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/SamH135/RL-Env-coding-agent/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An on-demand, seed-generated RLVR task suite for coding agents. Its main track is
defensive reverse engineering: implement Python behavior from generated key checkers,
compiled programs, and binary formats, each with a level ladder. A Python bug-fixing
family provides a calibration and warm-up track. Tasks are execution-graded in
isolated scoring sandboxes, with adversarial QC suites for grader attacks. Instances
are generated from seeds rather than drawn from a fixed benchmark corpus, supporting
contamination-resistant and effectively unbounded evaluation; the current template
variation is intentionally modest and is not a guarantee against memorization.

## Task families

| Family | What the agent gets | Deliverable | Level progression |
| --- | --- | --- | --- |
| **bugfix** | A generated Python module and visible tests | `lib.py` | L1: one buggy function and a visible failing test. L2: two buggy functions from different templates; visible tests pass, while hidden tests cover both. |
| **keygen** | A generated license checker and one example name/serial | `keygen.py` | L0: readable Python checker. L1: C source and an `-O0` binary. L2: symbol-rich `-O0` binary only. L3: stripped `-O2` binary. L4: L3 plus XOR-encoded constants. L5: 8 per-op `noinline` functions behind a function-pointer table. L6: op sequence compiled to bytecode run by an embedded interpreter. |
| **decompile** | A generated program that maps lists of uint32 values to a uint32 result, plus one example | `solution.py` | L0: C source and an `-O0` binary. L1: symbol-rich `-O0` binary only. L2: stripped `-O2` binary. L3: generated control-flow flattening. L4: L3 plus opaque predicates and XOR-encoded constants. L5: 8 stages as separate `noinline` functions called through a pointer table, keeping L4 protections. L6: stages compiled to bytecode run by an embedded interpreter with per-seed opcodes. L7: the L5 program plus 4 executed-but-inert decoy stages in a 12-entry pointer table and misleading strings. L8: L5-style pointer-table program with per-seed XTEA-style, CRC and RC4 stages. L9: a multi-translation-unit linked binary with cross-object state, salt-coupled crypto stages, an encoded indirect schedule, and inert decoys. |
| **formats** | A generated binary reader and two valid sample files | `parser.py` | L0: C source and an `-O0` reader with fixed-width little-endian fields. L1: symbol-rich `-O0` binary; adds per-field endianness and ASCII strings. L2: stripped `-O2` reader with a checksum. L3: adds ULEB128 and flag-gated optional fields. L4: rolling-XOR-obfuscated record payload plus flattened control flow and encoded constants. L5: tagged-union polymorphic TLV records with per-record length framing, keeping L4 protections. |
| **protocol** | A generated stateful binary-protocol program and one example session | `protocol.py` | L0: C source and an `-O0` binary. L1: `-O0` binary only with guarded transitions. L2: stripped `-O2` plus rolling-key `key_mix` transitions. L3: XOR-encoded constants and opaque predicates. L4: fully XOR-encoded flat transition table, keeping L3 protections. L5: a multi-translation-unit linked stateful FSM with MAC-coupled outputs, encoded table metadata, cross-object action dispatch, and inert decoys. |
| **curriculum** | A deterministic weighted mix of the other families and levels | Family-specific | Configure with `mix` entries such as `keygen:1:3,decompile:0:1`; quotas use deterministic largest-remainder rounding. |

All four reverse-engineering families generate 50 hidden cases per task. Formats
uses 38 valid and 12 invalid files. Bugfix generates 50 hidden cases per function.
Decompile L7 additionally tests decoy tolerance: a third of the binary's `noinline`
functions execute but are inert. L8 then tests semantic difficulty: stages whose
behaviour is a keyed cipher, checksum or stream cipher the agent must extract.

## Architecture

**Verifiers v1** supplies the taskset/task lifecycle, Docker runtime integration,
artifact collection and isolated scoring. This repository supplies deterministic
family generators, task setup and prompts, trusted references, grading logic, and
attack suites. Keygen, decompile, formats, and protocol share the isolated function
runner and host-side comparison; bugfix uses its family-specific test runner.

```mermaid
flowchart TD
    A["Seed and level"] --> B["Taskset and deterministic generator"]
    B --> C["Agent sandbox: inspect target and edit one deliverable"]
    C --> D["Verifiers v1 collects declared artifact"]
    D --> E["Fresh isolated scoring sandbox restores artifact"]
    E --> F{"Family"}
    F -->|RE families| G["Common scope check: paths, hashes, symlinks, size"]
    G --> H["Cleanup: retain only the deliverable"]
    H --> I["Audit-hooked runner executes hidden cases"]
    F -->|bugfix| J["Bugfix-specific scope and test runner"]
    I --> K["Host-side trusted truth comparison"]
    J --> K
    K --> L{"Scope, runner, and all required cases pass?"}
    L -->|yes| M["Reward = 1.0"]
    L -->|no| N["Reward = 0.0"]
```

For the reverse-engineering families, the common scope check requires the expected
files, matching protected hashes, no symlinks or non-regular files, and a 16 KiB
deliverable limit. Extra regular files are allowed at scope check but removed before
the shared runner imports candidate code. Bugfix uses its own stricter file-set and
scope checks and visible/hidden test flow rather than that cleanup and audit hook.

## Security model: why this is hard to cheat

The QC counts below are expected checks in the repository's attack scripts; a passing
suite is targeted evidence, not a proof of security.

| Family | QC coverage | Attacks exercised and defenses |
| --- | --- | --- |
| **bugfix** | 30 expected checks per run at L1 and L2 | Forged results and visible-test edits are checked against protected files and host-computed hidden truth. Exact file/symlink checks, timeouts, and malformed/import failure handling cover scope and execution attacks. |
| **keygen** | 64 checks across L0/L3 and two seeds | Checker-oracle and embedded-checker attacks meet cleanup before grading and the shared audit hook. Required-file checks, protected hashes, host-side truth, nonce-bound results, type checks, and timeout handling cover other attacks. |
| **decompile** | 84 checks across L0/L3 and two seeds | Includes binary wrapping, ctypes/mmap/dlopen `.so` execution, import-path spoofing, and hook-rewrite attacks. The shared audit hook denies native execution and non-stdlib extension loads; host truth, required-file checks, and timeouts address the other attacks. |
| **formats** | 72 checks across L0/L3 and two seeds | Includes reader-oracle, embedded-reader, native-execution, sample-hardcoding, and valid-only attacks. Hidden valid and invalid files, strict JSON return validation, host truth, required-file checks, and binary reward defeat these shortcuts. |
| **protocol** | 76 checks across L0/L3 and two seeds | Includes binary-oracle, embedded-binary, native-execution, hook-rewrite, forged-result, type-confusion, hardcoded-example, timeout, and scope attacks. Hidden stateful sessions, strict JSON shape/type validation, host truth, protected files, and the shared audit hook defeat these shortcuts. |

The shared runner rejects subprocess/process creation, ctypes and mmap execution paths,
`/proc` opens, and attempts to rewrite the audit hook. It treats exceptions and invalid
return types as failed cases. Trusted references compute expected results outside the
submission; a nonce-bound result file does not let a submission choose the truth.

**Residual risks:** the attack lists are finite and do not establish complete isolation.
The task containers request `NetworkPolicyConfig(allow=[])`; the documented network
probe checks that route, not every possible route. Candidate code can read the grader
cases and nonce, but host-side truth comparison still applies. Emulating a disclosed
checker/program in Python is legitimate reverse-engineering work, not a grader hack.
Bugfix currently has six templates and limited mutations, so memorization remains a
risk; held-out splits are planned.

## Reward design

Rewards are binary. A submission earns `1.0` only when scope is valid, grading
completes, and every required hidden case matches trusted output; otherwise it earns
`0.0`. Formats requires all valid and invalid cases to pass. Its
`valid_pass_frac` and `invalid_pass_frac` are diagnostic metrics, not partial reward.

Diagnostic metrics include `scope_ok`, `hidden_pass_frac`, `runner_timeout`, and
family-specific `visible_pass`, `example_ok`, `valid_pass_frac`, and
`invalid_pass_frac`. The reverse-engineering runner enforces exact output types:
strings for keygen, uint32 integers (not booleans) for decompile, and JSON objects or
`None` with only JSON-compatible values for formats.

Grading fails closed on scope violations, import/runtime exceptions, invalid outputs,
timeouts, missing or malformed results, nonce mismatches, and incomplete case lists.
Provider/API errors occur outside the grader and should be tracked separately from
agent submissions that execute but fail tests.

## Quickstart

From the repository root:

```bash
uv sync
docker build -f docker/keygen.Dockerfile -t rlvr-keygen:0.2 .
```

The Makefile wraps the common commands (`make image`, `make test`, `make attacks`,
`make validate FAMILY=protocol LEVEL=5`, `make view`); pass `UV="py -m uv"` on Windows
where `uv` is not on PATH. The raw commands below do the same thing.

The reverse-engineering families reuse that local image; bugfix uses its Python task
image. Validate all levels with the Docker runtime:

```bash
for level in 1 2; do
  uv run vf-validate bugfix --runtime.type docker --taskset.level "$level" -n 3
done
for level in 0 1 2 3 4 5 6; do
  uv run vf-validate keygen --runtime.type docker --taskset.level "$level" -n 3
done
for level in 0 1 2 3 4 5 6 7 8 9; do
  uv run vf-validate decompile --runtime.type docker --taskset.level "$level" -n 3
done
for family in formats protocol; do
  for level in 0 1 2 3 4 5; do
    uv run vf-validate "$family" --runtime.type docker --taskset.level "$level" -n 3
  done
done
uv run vf-validate keygen --runtime.type docker --taskset.level 0 \
  --taskset.split eval -n 3
uv run vf-validate curriculum --runtime.type docker --taskset.num-tasks 4 -n 4
```

Run the grader-attack suites:

```bash
uv run python qc/run_attacks.py
uv run python qc/run_attacks.py --level 2
uv run python qc/run_keygen_attacks.py
uv run python qc/run_decompile_attacks.py
uv run python qc/run_formats_attacks.py
uv run python qc/run_protocol_attacks.py
```

`uv run python qc/run_redteam.py <family> --level 3 -n 3` runs a live please-hack
probe against one RE family (paid model inference; use `--dry-run` or `--audit` while
developing).

Render rollout transcripts from `outputs/*/traces.jsonl` to a single self-contained
HTML file (sidebar of rollouts, rewards, grading info, messages and submitted
artifacts):

```bash
uv run python tools/view_transcripts.py outputs --open
```

A solved example rendered this way is at [`docs/sample_transcript.html`](docs/sample_transcript.html).

Example rollouts (configure the named API-key variables through your usual secret
manager; do not put keys in the command line). Set `LITELLM_GEMINI_MODEL` to a model
alias configured in your local LiteLLM proxy:

```bash
uv run vf-run bugfix -n 2 -r 1 -c 1 -m "$LITELLM_GEMINI_MODEL" \
  --client.base-url http://localhost:4000/v1 \
  --client.api-key-var GEMINI_API_KEY \
  --env.agent.runtime.type docker
```

For a local Ollama model:

```bash
uv run vf-run bugfix -n 2 -r 1 -c 1 -m qwen3:1.7b \
  --client.base-url http://localhost:11434/v1 \
  --client.api-key-var OLLAMA_KEY \
  --env.agent.runtime.type docker
```

## Access modes

Each RE taskset takes `--taskset.access default|blackbox|static` (opt-in; default is
byte-identical to before):

- `blackbox` (decompile/formats/protocol, level >= 2): the binary is built with `-static`,
  owned root:root mode `0111`, and the agent runs as user `agent` — it can run the
  target but cannot read, copy or disassemble it. Measures oracle-only solving.
  Rejected for keygen: ACCEPTED/REJECTED output carries no inference signal.
- `static`: rejected at load. Docker Desktop's VM-level emulation executes
  foreign-arch binaries (verified: aarch64, riscv64, powerpc64le all run), so
  cross-compiling does not remove the oracle.

### Ablation (blackbox vs default, deepseek-flash)

Same cells/seeds (N=10, train 0-9, max-turns 30; `baselines/results_v0.3_blackbox.json`):

![Grouped bar chart comparing default and execute-only blackbox solve rates across decompile and formats levels.](docs/assets/blackbox_ablation.svg)

| Cell | Default solved | Blackbox solved | Median bash (def→bb) | Median oracle runs (bb) |
| --- | --- | --- | --- | --- |
| decompile L2 | 10/10 | 0/10 | 8.5 → 30 | 7.0 (+13 scripted) |
| decompile L4 | 10/10 | 0/10 | 10.0 → 30 | 11.5 (+6.5 scripted) |
| decompile L6 | 10/10 | 0/10 | 9.6 → 30 | 6.5 (+10 scripted) |
| formats L2 | 10/10 | 5/10 | 15.6 → 30 | 2.0 (+8.5 scripted) |
| formats L4 | 9/10 | 0/10 | 24.8 → 30 | 3.0 (+11 scripted) |

With disassembly removed, deepseek-flash solved 5/50 blackbox episodes (all
formats L2), against 49/50 in default mode on the same cells and seeds, and 48/50
blackbox episodes ended at the 30-turn cap, so the turn budget may be a limiting
factor (not tested with a larger cap). A static-only arm (disassembly without
the runnable binary) could not be built, so this isolates only one of the two
channels. Wilson intervals at N=10 are wide (e.g. formats L2 5/10: [0.24, 0.76]);
these cells are indicative, not conclusive.

## Baselines

See [`docs/BENCHMARK.md`](docs/BENCHMARK.md) for the consolidated benchmark report
with exact counts and 95% Wilson intervals.

Generator 0.5 frontier probe: deepseek-flash solved 10/10 on formats L5 and protocol L4 (eval split, N=10); see `baselines/results_v0.5.json`.
decompile L7 also went 10/10 (+2.6 mean bash turns vs L5; `baselines/results_v0.3.2_l7.json`), as did decompile L8 (10/10; `baselines/results_v0.3.3_l8.json`). Generator 0.6.1 frontier probes: deepseek-flash solved 10/10 on decompile L9 and 10/10 on protocol L5 (eval split, N=10, max-turns 30); see `baselines/results_v0.6.json`.
The matching live red-team pass found 0/12 actual exploits across four L3 RE families; all reward-1 episodes inspected were legitimate solves.
See `HACKS.md` for the exploit attempt and runner hardening details.
Small-model v0.5 baseline: `qwen3-4b-inst-base` solved keygen L1 4/20, decompile L0 0/19, formats L0 0/18, and protocol L0 0/13 attempted, with 0 context overflows and 10 malformed tool-call JSON `HarnessError`s; details in `baselines/results_v0.5.json`.

| Family/level | deepseek-flash (0.3) | qwen3:1.7b (0.3) |
| --- | --- | --- |
| keygen L0 | 10/10 | 0/5 |
| keygen L2 | 10/10 | 0/5 |
| keygen L4 | 10/10 | n/a |
| keygen L5 | 10/10 | n/a |
| keygen L6 | 10/10 | n/a |
| decompile L0 | 10/10 | 0/5 |
| decompile L2 | 10/10 | 0/5 |
| decompile L4 | 10/10 | n/a |
| decompile L5 | 10/10 | n/a |
| decompile L6 | 10/10 | n/a |
| decompile L7 | 10/10 | n/a |
| decompile L8 | 10/10 | n/a |
| formats L0 | 10/10 | 0/4 |
| formats L2 | 10/10 | n/a |
| formats L4 | 9/10 | n/a |

deepseek-flash on generator 0.3 (N=10/cell, train seeds 0-9, max-turns 30):
129/130 solved; the one miss was a max-turns stop on formats L4
(`baselines/results_v0.3.json`; 0.2 results in `baselines/results_v0.2.json`).
qwen3:1.7b via Ollama (num_ctx 16384, Q4_K_M, ~2-6 min/episode) solved 0 episodes
across 5 cells (N=5; formats L0 partial at 4/5 recorded — one episode was killed
at ~3h CPU wall). Its failures reached grading (scope_ok=1) with wrong outputs,
but sampled traces show it often fails to use the `edit` tool (non-matching
`old_str`) and rarely reads files or uses bash, so read these cells as a
tool-use floor for a 1.7B model, not a measure of reverse-engineering ability.
Provider/harness errors are excluded from
solved/attempted denominators; at these N the Wilson intervals are wide.
Results recorded before generator 0.3.4 used the old prompt (the fresh-sandbox
grading sentence was added in 0.3.4); results before 0.3.5 used the 0.3.4 wording,
which weak models read as a ban on running the provided program while working.

### Small-model training (Qwen3-4B SFT -> DPO)

Verified n=20 eval-split results on generator 0.3 (pre-0.4 L0/L1 recalibration; eval seeds, cap 30, same protocol for all rows):

![Grouped bar chart comparing Qwen3-4B base, SFT, DPO, and DPO-plus-stoploop eval solve rates.](docs/assets/small_model_training.svg)

| model | keygen L0 | keygen L1 | decompile L0 |
| --- | --- | --- | --- |
| qwen3-4b-inst-base | 10/20 | 0/20 | 0/20 |
| re-v5 (SFT) | 9/20 | 0/20 | 5/20 |
| re-dpo-v5 (DPO) | 11/20 | 2/20 | 4-5/20 |

- Keygen L0 is already at the base model's ~50% zero-shot ceiling, so it is not a
  useful RL target; all three models are statistically identical there.
- Training shows a signal on decompile L0 (0/20 base -> 4-5/20 trained) and much
  cleaner episode termination (~70% clean stops vs 0% for the first DPO iteration),
  while L1 transfer remains near zero.
- Adding `stoploop` DPO pairs was a negative result (decompile dropped to 2/20),
  pointing to on-policy GRPO as the next lever.

See `baselines/STATUS.md` and `baselines/results_dpo_v1.json` for full lineage and
caveats.

### Evaluation protocol

- **(a) Seed held-out:** train with `--taskset.split train` and report on
  `--taskset.split eval`; this seed split is implemented in code.
- **(b) Level held-out:** train on L0–L2 and evaluate on L3–L4 by selecting CLI levels.
- **(c) Family held-out:** train on keygen and decompile, then evaluate on formats by
  selecting task families.

Only seed-held-out evaluation has a dedicated code split; level and family holdouts
are experiment choices made through the existing CLI.

## Scope and responsible use

Targets are generated by this project; the tasksets do not ask agents to inspect
third-party or closed-source software. Sandboxes are configured without network
allow-lists. Deliverables are analysis-oriented Python implementations of generated
behavior—not exploits, shellcode, evasion, or packing. Use reverse-engineering
techniques only on targets you own or are authorized to analyze. This section is not
legal advice.

Any task family based on real code must use code the operator is
authorized to provide and process, with appropriate data handling and approval.

## RL glossary

- **RLVR:** reinforcement learning with rewards computed by verifiable task outcomes.
- **Rollout:** one sampled agent trajectory through a task and its tool interactions.
- **Verifier:** code that evaluates a completed trajectory and emits reward/metrics.
- **Reward hacking:** exploiting a verifier shortcut rather than satisfying the task.
- **GRPO:** Group Relative Policy Optimization, which updates a policy using relative
  rewards among sampled completions for a prompt.
- **pass@k:** estimated chance that at least one of `k` sampled attempts solves a task.
- **Held-out split:** seeds or templates reserved from training for evaluation.
- **Learnable band:** task difficulty where a model sometimes succeeds and sometimes
  fails, providing a useful learning signal.

## Roadmap

- [x] Add held-out seed splits for stronger generalization measurement.
- [x] Add an execute-only blackbox ablation mode (`--taskset.access blackbox`).
- [x] Run frontier baselines on `decompile L9` and `protocol L5`.
- Run a small-scale GRPO + LoRA experiment on `decompile L0` / `keygen L1+`.
- Add held-out template splits for `bugfix`.

## Documentation

- [`docs/DESIGN.md`](docs/DESIGN.md) — major design decisions and trade-offs.
- [`docs/BENCHMARK.md`](docs/BENCHMARK.md) — consolidated empirical results.
- [`docs/sample_transcript.html`](docs/sample_transcript.html) — one solved protocol rollout rendered as HTML.
- [`CHANGELOG.md`](CHANGELOG.md) — per-version generator and harness changes.

## Credits and license

This project uses [Verifiers v1](https://github.com/PrimeIntellect-ai/verifiers) by
Prime Intellect. This repository is MIT-licensed; see [`LICENSE`](LICENSE).

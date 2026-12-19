# Changelog

All notable changes to this project are documented here. Versions track
`GENERATOR_VERSION` (see `docs/DESIGN.md`); the format follows
[Keep a Changelog](https://keepachangelog.com/).

## [0.7.0] - 2026-12-18

### Fixed
- `common/runner.py`: bind audit-hook primitives as closure defaults, keep audit-path normalization independent of candidate-mutable `os`/`os.path` globals, and deny `_imp`/`imp`, non-stdlib module/extension origins (`ExtensionFileLoader` / `dlopen`), `sys._getframe`, `gc.get_*`, `__kwdefaults__`/`__dict__` mutation, and candidate-phase file writes.
- `common/runner.py`: rebuild the result write path against result-forgery primitives found in review. The writer now uses only pre-candidate captures (fresh `_json.Encoder` C instances instead of mutable stock json machinery, captured `os.open`/`write`/`close`/`replace`, pre-computed paths), masks blockable signals for the write window, and hard-exits via `os._exit(0)` immediately after the atomic rename so candidate-registered `atexit` handlers, `__del__` finalizers, and shutdown code can never touch the result file. The audit hook now also inspects `os.open` flags correctly (they sit at `args[2]`, previously unchecked) and denies file mutations on any non-main thread in every phase, closing background-thread overwrite races.
- `keygen`: mix `level` into parameter and name RNG seeds (`L0` unchanged) so `L3`/`L4` and `L5`/`L6` no longer share identical ground-truth serials and hidden names per seed.
- `decompile`: bound `less_than` filter thresholds to `[0x20000000, 0xE0000000]` and require `>= 16` distinct hidden outputs plus fixed-length value sensitivity, eliminating near-constant filter wipeouts and double-XOR-fold cancellation.
- `curriculum`: advance `seed_offset` when multiple levels of the same family appear in `mix`.
- `bugfix`: enforce 16 KiB `lib.py` scope cap and require `not runner_timeout` in `solved()`.

### Changed
- `protocol` prompt now includes the concrete `./proto op:arg ...` CLI invocation alongside the Python example session.

## [0.6.1] - 2026-12-15

### Added
- protocol L5: stripped multi-translation-unit linked stateful FSM
  (`common.h` + `actions.c`/`table.c`/`engine.c`/`main.c`) with MAC-coupled outputs,
  action dispatch through a permuted cross-TU table, XOR-encoded metadata and
  constants, and inert decoys. L5 transition tables are deterministically re-rolled
  (up to 64 attempts) when hidden sessions are degenerate. Existing family instances
  unchanged.

## [0.6.0] - 2026-12-15

### Added
- decompile L9: stripped multi-translation-unit linked binary
  (`common.h` + `state.c`/`cipher.c`/`dispatch.c`/`main.c`) with cross-object state,
  salt/mix-coupled crypto and state stages, an encoded indirect schedule, and inert
  cross-TU decoys. Existing family instances unchanged.
- Curriculum taskset composing the other families via weighted `mix` entries with
  deterministic largest-remainder quotas.
- `qc/run_redteam.py`: live please-hack red-team probe runner for RE families.

### Changed
- Task timeouts across families: setup 60s / agent 300s / finalize 30s / scoring 60s.
- Runner hardening: exact-type return validation (`type(v) is` checks plus import-time
  JSON encoder bindings), blocking subclass smuggling of result values.

## [0.5.0] - 2026-12-10

### Added
- protocol family: seeded finite-state binary-protocol sessions (L0–L4) with guarded
  transitions, rolling-key actions, encoded constants, and an encoded flat transition
  table at L4. Existing family instances unchanged.

## [0.4.1] - 2026-12-10

### Added
- formats L5: tagged-union polymorphic TLV records with per-record length framing,
  strict record-end checks, and the L4 rolling-XOR/flattening/encoded-constant
  protections. Existing formats L0–L4 instances unchanged.

## [0.4.0] - 2026-12-03

### Changed
- Recalibrated the L0/L1 difficulty cliff: keygen L1 uses 1 loop op, a 1-step
  finalizer and omits unused `table[16]`; decompile L0 uses 1 fold stage and a 1-step
  finalizer. All other levels unchanged; `keygen-l1` and `decompile-l0` seeds from
  0.3 are not directly comparable.

### Added
- Rollout guards across families (including bugfix): tool-output cap and repeat-loop
  nudge/stop.

## [0.3.5] - 2026-11-20

### Changed
- RE prompt grading sentence reworded to also state the provided program may be run
  freely while working (weak models read 0.3.4 as a ban and never ran it). Generated
  instances unchanged; baselines before 0.3.5 used the 0.3.4 wording. An optional
  workflow system prompt (`baselines/prompt_c.txt`) is a separate, flagged arm, not
  part of the task.

## [0.3.4] - 2026-11-19

### Changed
- RE prompts now state that grading runs in a fresh sandbox without the provided
  program and with subprocesses blocked (a blackbox episode otherwise submitted a
  subprocess wrapper that scored 0 with no way to know). Generated instances
  unchanged; baselines before 0.3.4 used the old prompt.

## [0.3.3] - 2026-11-19

### Added
- decompile L8: per-seed XTEA-style, CRC and RC4 stages. Existing instances unchanged.

## [0.3.2] - 2026-11-19

### Added
- decompile L7: L5 real program plus executed-but-inert decoy stages and misleading
  strings. Existing instances unchanged.

## [0.3.1] - 2026-11-19

### Added
- Opt-in `access` modes: `blackbox` execute-only binary for decompile/formats
  (oracle vs disassembly attribution); `static` rejected (Docker Desktop emulation
  runs foreign-arch binaries). Default unchanged; generated instances unchanged.

## [0.3.0] - 2026-11-10

### Changed
- Prompts/setup now pre-create a stub deliverable; weak-model runs failed on
  edit-tool 'file not found' (tool friction), not on RE. Generated instances
  unchanged from 0.2 (golden hashes unchanged); 0.2 deepseek baselines used the
  pre-stub prompt.

## [0.2.0] - 2026-11-10

### Fixed
- Degenerate tasks: decompile re-rolls until the reference output varies over hidden
  inputs (30–60% of seeds at L0–L4 had generated constant, input-independent
  functions); keygen forbids adjacent `table` ops (up to ~5% at L0/L1/L3/L4 produced
  name-independent serials). Affected seeds produce different instances, so
  seed-level results from 0.1 are not comparable.

### Added
- L5/L6 levels for keygen and decompile.

## [0.1.0] - 2026-11-05

### Added
- Initial generators: keygen/decompile/formats L0–L4, bugfix L1–L2.

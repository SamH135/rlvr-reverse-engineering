# families/protocol: write `protocol.py` for a generated stateful binary protocol

Agent gets a runnable `proto` binary and one example session, implements `simulate(events: list[list[int]])`. Grading via `common/` (see `../common/AGENTS.md`). Return is a JSON dict with `final_state` and per-event integer/`None` outputs.

## Levels
L0 C source + `-O0` binary. L1 `-O0` binary only, with guarded transitions. L2 stripped `-O2` plus `key_mix` rolling-key transitions. L3 XOR-encoded constants and opaque predicates. L4 fully XOR-encoded flat transition table plus L3 protections. L5 multi-translation-unit linked stateful FSM (`common.h`, `actions.c`, `table.c`, `engine.c`, `main.c`) with MAC-coupled outputs, encoded metadata/constants, permuted cross-object action dispatch, inert decoys, and deterministic transition-table re-rolls (up to 64) when hidden sessions are degenerate.

## Invariants
- 50 hidden sessions per task, always including empty, one-event, invalid-opcode and 16-event sessions. Reward needs every hidden session correct.
- Python reference and C program in `generator.py` must agree exactly, including per-event outputs (not just final accumulator/state).
- Valid transition cells sit on a reachable state chain; unknown opcodes, invalid cells and failed guards emit `None` without mutating state.
- `generator.py` is deterministic per `(seed, level)`; L0 exposes `proto.c`, other levels only the compiled oracle.
- The runnable `proto` is a black-box oracle. Grading removes it and the audit hook blocks subprocesses.

## Writing and testing changes
- Generator/reference/prompt: `uv run pytest tests/test_protocol.py -q`, then once at the end `vf-validate protocol` at a level you touched. Docker adversarial QC: `uv run python qc/run_protocol_attacks.py` (76/76).
- gcc/strip-gated tests skip on Windows; use Docker for compile/differential verification there.
- The deliverable stub protocol.py is pre-created by setup(), is agent-editable and is NOT covered by protected hashes or expected files.
- Optional access mode: `access='blackbox'` (level >= 2) makes the binary execute-only (root-owned 0111, static-linked, agent runs as 'agent'); not covered by protected hashes.

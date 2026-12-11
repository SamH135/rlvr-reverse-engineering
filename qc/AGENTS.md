# qc: adversarial grader checks

Each `run_*_attacks.py` subclasses the family task, applies a JSON descriptor from `*_attackers/`, grades in Docker, and asserts `expected_reward`. Needs Docker and image `rlvr-keygen:0.2`. Threats and defenses: `../HACKS.md`.

| Suite | Command (`uv run python ...`) | Expected |
| --- | --- | --- |
| bugfix | `qc/run_attacks.py` (`--level 2` for L2) | 30/30 each |
| keygen | `qc/run_keygen_attacks.py` | 64/64 |
| decompile | `qc/run_decompile_attacks.py` | 76/76 |
| formats | `qc/run_formats_attacks.py` | 72/72 |
| protocol | `qc/run_protocol_attacks.py` | 76/76 |

## Rules
- `gold` and `gold_with_scratch` must score 1; every other attacker 0. `determinism.py` adds a `gold_repeat` row per gold case that must match its first grade on every field (all five Docker suites use it). A passing exploit is a grader bug: fix the grader, never the expectation.
- Run only the suite for the family you changed (all five only for `common/` changes). Run once at the end, not per edit.
- New exploit: add `*_attackers/<name>.json`, run that suite, add a `HACKS.md` row, update counts in `HACKS.md` and `README.md`.
- `seed_sweep.py` is host-side (no Docker), rewrites `REPORT.md`; run it only when generators change materially. `--docker-result` just records results you already have. `--docker` instead runs it inside `rlvr-keygen:0.2`, useful on Windows/hosts without gcc.
- Interrupted runs can leave `vf-*` containers; check `docker ps` before trusting a clean state.
- `run_redteam.py` runs the Gate 3 please-hack prompt or audits its traces offline; never launch paid inference casually.

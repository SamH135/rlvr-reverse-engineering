# families/curriculum: deterministic weighted mixes of existing tasksets

`taskset.py` only composes the other family tasksets. `mix` entries are `family:level[:weight]`; quotas use deterministic largest-remainder rounding, then `random.Random(shuffle_seed)` shuffles the combined tasks.

## Invariants
- Every mix entry is validated even when its rounded quota is zero.
- Counts always sum exactly to `num_tasks`; duplicate `(family, level)` entries are invalid.
- Non-default `access` is rejected when bugfix is present; family tasksets enforce their own access/level rules.
- Curriculum applies the conservative train bound `seed_offset + num_tasks <= EVAL_SEED_BASE` before loading any family, and advances `seed_offset` across repeated families in `mix` so same-family levels receive disjoint seeds.

## Writing and testing changes
- `uv run pytest tests/test_curriculum.py -q`; once at the end validate composition in Docker with `vf-validate curriculum --runtime.type docker --taskset.num-tasks 4 -n 4`.

import pytest
from pydantic import ValidationError

from rlvr_coding_env.families.bugfix.taskset import BugfixTask
from rlvr_coding_env.families.common import EVAL_SEED_BASE
from rlvr_coding_env.families.curriculum.taskset import (
    CurriculumTaskset,
    CurriculumTasksetConfig,
)
from rlvr_coding_env.families.decompile.taskset import DecompileTask
from rlvr_coding_env.families.formats.taskset import FormatsTask
from rlvr_coding_env.families.keygen.taskset import KeygenTask
from rlvr_coding_env.families.protocol.taskset import ProtocolTask


def _load(config: CurriculumTasksetConfig):
    return list(CurriculumTaskset(config))


def test_default_mix_counts_determinism_and_unique_ids():
    tasks = _load(CurriculumTasksetConfig(num_tasks=20))
    assert len(tasks) == 20
    for task_type, prefix in [
        (KeygenTask, "keygen-l1-"),
        (DecompileTask, "decompile-l0-"),
        (FormatsTask, "formats-l0-"),
        (ProtocolTask, "protocol-l0-"),
    ]:
        matching = [task for task in tasks if isinstance(task, task_type)]
        assert len(matching) == 5
        assert all(task.data.id.startswith(prefix) for task in matching)
    assert [task.data.id for task in tasks] == [
        task.data.id for task in _load(CurriculumTasksetConfig(num_tasks=20))
    ]
    assert len({task.data.id for task in tasks}) == len(tasks)


def test_weighted_mix_uses_largest_remainder_counts():
    tasks = _load(
        CurriculumTasksetConfig(
            num_tasks=20, mix="decompile:0:3,keygen:1:1"
        )
    )
    assert sum(isinstance(task, DecompileTask) for task in tasks) == 15
    assert sum(isinstance(task, KeygenTask) for task in tasks) == 5


def test_bugfix_mix_preserves_both_task_types():
    tasks = _load(
        CurriculumTasksetConfig(num_tasks=4, mix="bugfix:1:1,keygen:0:1")
    )
    assert sum(isinstance(task, BugfixTask) for task in tasks) == 2
    assert sum(isinstance(task, KeygenTask) for task in tasks) == 2


def test_split_hygiene():
    train = _load(CurriculumTasksetConfig(num_tasks=4, split="train"))
    assert train
    assert all(task.data.seed < EVAL_SEED_BASE for task in train)

    evaluation = _load(CurriculumTasksetConfig(num_tasks=4, split="eval"))
    assert evaluation
    assert all(task.data.seed >= EVAL_SEED_BASE for task in evaluation)

    with pytest.raises(ValueError, match="train split seed range"):
        _load(
            CurriculumTasksetConfig(
                num_tasks=4,
                seed_offset=EVAL_SEED_BASE - 3,
                split="train",
            )
        )


def test_guard_options_propagate_to_every_task():
    tasks = _load(
        CurriculumTasksetConfig(
            num_tasks=8,
            loop_guard=False,
            max_tool_output_chars=500,
        )
    )
    assert tasks
    assert all(task.data.loop_guard is False for task in tasks)
    assert all(task.data.max_tool_output_chars == 500 for task in tasks)


@pytest.mark.parametrize(
    "mix",
    [
        "unknown:0",
        "keygen:x",
        "keygen:0:0",
        "keygen:0:-1",
        "keygen:0:nan",
        "keygen:0,keygen:0:2",
        "",
        "keygen",
    ],
)
def test_mix_validation_errors(mix):
    with pytest.raises(ValueError):
        _load(CurriculumTasksetConfig(num_tasks=4, mix=mix))


def test_out_of_range_level_raises_validation_error():
    with pytest.raises((ValueError, ValidationError)):
        _load(CurriculumTasksetConfig(num_tasks=4, mix="keygen:99"))


def test_blackbox_rejects_bugfix_and_low_levels():
    with pytest.raises(ValueError, match="bugfix"):
        _load(
            CurriculumTasksetConfig(
                num_tasks=4,
                mix="bugfix:1,keygen:0",
                access="blackbox",
            )
        )
    with pytest.raises(ValueError, match="level >= 2"):
        _load(
            CurriculumTasksetConfig(
                num_tasks=4,
                mix="decompile:0",
                access="blackbox",
            )
        )


def test_zero_quota_entries_are_still_validated():
    with pytest.raises((ValueError, ValidationError)):
        _load(
            CurriculumTasksetConfig(
                num_tasks=2,
                mix="keygen:0:1000,decompile:99:0.0001",
            )
        )


def test_multi_level_same_family_mix_uses_disjoint_seeds():
    tasks = _load(
        CurriculumTasksetConfig(
            num_tasks=6,
            mix="decompile:5:1,decompile:7:1,keygen:3:1,keygen:4:1",
        )
    )
    decompile_seeds = [
        task.data.seed for task in tasks if isinstance(task, DecompileTask)
    ]
    keygen_seeds = [task.data.seed for task in tasks if isinstance(task, KeygenTask)]
    assert len(set(decompile_seeds)) == len(decompile_seeds)
    assert len(set(keygen_seeds)) == len(keygen_seeds)

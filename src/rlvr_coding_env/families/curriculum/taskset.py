"""Mixed-family curriculum taskset."""

from __future__ import annotations

import math
import random
from typing import Any, Literal

import verifiers.v1 as vf
from pydantic import Field

from rlvr_coding_env.families.bugfix.taskset import BugfixTaskset, BugfixTasksetConfig
from rlvr_coding_env.families.common import EVAL_SEED_BASE
from rlvr_coding_env.families.decompile.taskset import (
    DecompileTaskset,
    DecompileTasksetConfig,
)
from rlvr_coding_env.families.formats.taskset import (
    FormatsTaskset,
    FormatsTasksetConfig,
)
from rlvr_coding_env.families.keygen.taskset import KeygenTaskset, KeygenTasksetConfig
from rlvr_coding_env.families.protocol.taskset import (
    ProtocolTaskset,
    ProtocolTasksetConfig,
)

FAMILIES: dict[str, tuple[Any, Any]] = {
    "bugfix": (BugfixTaskset, BugfixTasksetConfig),
    "keygen": (KeygenTaskset, KeygenTasksetConfig),
    "decompile": (DecompileTaskset, DecompileTasksetConfig),
    "formats": (FormatsTaskset, FormatsTasksetConfig),
    "protocol": (ProtocolTaskset, ProtocolTasksetConfig),
}


def parse_mix(mix: str) -> list[tuple[str, int, float]]:
    if not mix.strip():
        raise ValueError("curriculum mix must not be empty")
    entries = []
    seen = set()
    for raw_entry in mix.split(","):
        parts = [part.strip() for part in raw_entry.split(":")]
        if len(parts) not in (2, 3) or any(part == "" for part in parts):
            raise ValueError(f"malformed curriculum mix entry: {raw_entry!r}")
        family, raw_level = parts[:2]
        if family not in FAMILIES:
            raise ValueError(f"unknown curriculum family: {family!r}")
        try:
            level = int(raw_level)
        except ValueError:
            raise ValueError(f"curriculum level is not an integer: {raw_level!r}") from None
        try:
            weight = float(parts[2]) if len(parts) == 3 else 1.0
        except ValueError:
            raise ValueError(f"curriculum weight is not a number: {parts[2]!r}") from None
        if not math.isfinite(weight) or weight <= 0:
            raise ValueError(f"curriculum weight must be positive and finite: {weight!r}")
        key = (family, level)
        if key in seen:
            raise ValueError(f"duplicate curriculum mix entry: {family}:{level}")
        seen.add(key)
        entries.append((family, level, weight))
    return entries


class CurriculumTasksetConfig(vf.TasksetConfig):
    num_tasks: int = Field(20, ge=1)
    seed_offset: int = 0
    split: Literal["train", "eval"] = "train"
    mix: str = "keygen:1:1,decompile:0:1,formats:0:1,protocol:0:1"
    shuffle_seed: int = 0
    access: Literal["default", "blackbox", "static"] = "default"
    loop_guard: bool = True
    max_tool_output_chars: int | None = Field(None, ge=200)


class CurriculumTaskset(vf.Taskset[vf.Task, CurriculumTasksetConfig]):
    def load(self) -> list[vf.Task]:
        entries = parse_mix(self.config.mix)
        if (
            self.config.split == "train"
            and self.config.seed_offset + self.config.num_tasks > EVAL_SEED_BASE
        ):
            raise ValueError("train split seed range reaches the eval range")
        if self.config.access != "default" and any(
            family == "bugfix" for family, _, _ in entries
        ):
            raise ValueError("access modes other than 'default' do not support bugfix")

        total_weight = sum(weight for _, _, weight in entries)
        exact = [
            self.config.num_tasks * weight / total_weight for _, _, weight in entries
        ]
        counts = [math.floor(value) for value in exact]
        remaining = self.config.num_tasks - sum(counts)
        order = sorted(
            range(len(entries)),
            key=lambda index: (-(exact[index] - counts[index]), index),
        )
        for index in order[:remaining]:
            counts[index] += 1

        next_offset: dict[str, int] = {}
        tasks: list[vf.Task] = []
        for (family, level, _), count in zip(entries, counts, strict=True):
            taskset_type, config_type = FAMILIES[family]
            offset = next_offset.get(family, self.config.seed_offset)
            span = count or 1
            if self.config.split == "train" and offset + span > EVAL_SEED_BASE:
                raise ValueError("train split seed range reaches the eval range")
            next_offset[family] = offset + count
            options = {
                "num_tasks": span,
                "seed_offset": offset,
                "split": self.config.split,
                "level": level,
                "loop_guard": self.config.loop_guard,
                "max_tool_output_chars": self.config.max_tool_output_chars,
                "task": self.config.task,
            }
            if family != "bugfix":
                options["access"] = self.config.access
            family_tasks = list(taskset_type(config_type(**options)).load())
            tasks.extend(family_tasks[:count])
        random.Random(self.config.shuffle_seed).shuffle(tasks)
        return tasks

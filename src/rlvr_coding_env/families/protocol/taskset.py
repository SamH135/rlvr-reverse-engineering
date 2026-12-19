"""Verifiers taskset for isolated stateful-protocol reverse engineering."""

from __future__ import annotations

import asyncio
import json
import secrets
from importlib.resources import files
from typing import Any, Literal

import verifiers.v1 as vf
from pydantic import Field
from verifiers.v1.utils.artifacts import collect

from rlvr_coding_env.families.common import EVAL_SEED_BASE
from rlvr_coding_env.families.common.grading import grade_function
from rlvr_coding_env.families.common.guards import (
    DEFAULT_TASK_TIMEOUT,
    RolloutGuardMixin,
)
from rlvr_coding_env.families.protocol.generator import generate

REPO_ROOT = "/app/repo"
GRADER_ROOT = "/grader"


class ProtocolData(vf.TaskData):
    seed: int
    level: int
    files: dict[str, str]
    expected_files: list[str]
    protected_hashes: dict[str, str]
    c_source: str
    reference_source: str
    example_events: list[list[int]]
    example_output: str
    hidden_events: list[list[list[int]]]
    c_units: dict[str, str] = Field(default_factory=dict)
    access: str = "default"
    loop_guard: bool = True
    max_tool_output_chars: int | None = None
    timeout: vf.TaskTimeout = DEFAULT_TASK_TIMEOUT


class ProtocolTask(RolloutGuardMixin, vf.Task[ProtocolData]):
    NEEDS_CONTAINER = True

    async def setup(self, trace: vf.Trace, runtime: vf.Runtime) -> None:
        for path, content in self.data.files.items():
            await runtime.write(f"{REPO_ROOT}/{path}", content.encode("utf-8"))
        await runtime.run(["rm", "-rf", "/tmp/protocol-build"], {})
        await runtime.run(["mkdir", "-p", "/tmp/protocol-build"], {})
        if self.data.c_units:
            for name, content in self.data.c_units.items():
                await runtime.write(f"/tmp/protocol-build/{name}", content.encode("utf-8"))
            obj_files = []
            for name in sorted(
                name for name in self.data.c_units if name.endswith(".c")
            ):
                obj = f"/tmp/protocol-build/{name[:-2]}.o"
                compiled = await runtime.run(
                    [
                        "gcc",
                        "-O2",
                        "-fno-inline",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-c",
                        f"/tmp/protocol-build/{name}",
                        "-o",
                        obj,
                    ],
                    {},
                )
                if compiled.exit_code:
                    raise RuntimeError(f"could not compile protocol unit {name}")
                obj_files.append(obj)
            link_cmd = [
                "gcc",
                *(["-static"] if self.data.access == "blackbox" else []),
                *obj_files,
                "-o",
                "/tmp/protocol-build/proto",
            ]
            linked = await runtime.run(link_cmd, {})
            if linked.exit_code:
                raise RuntimeError("could not link the protocol program")
        else:
            await runtime.write(
                "/tmp/protocol-build/proto.c", self.data.c_source.encode("utf-8")
            )
            optimization = "-O0" if self.data.level <= 1 else "-O2"
            gcc_command = [
                "gcc",
                optimization,
                "/tmp/protocol-build/proto.c",
                "-o",
                "/tmp/protocol-build/proto",
            ]
            if self.data.access == "blackbox":
                gcc_command.insert(1, "-static")
            compiled = await runtime.run(gcc_command, {})
            if compiled.exit_code:
                raise RuntimeError("could not compile the protocol program")
        if self.data.level >= 2:
            stripped = await runtime.run(["strip", "/tmp/protocol-build/proto"], {})
            if stripped.exit_code:
                raise RuntimeError("could not strip the protocol program")
        copied = await runtime.run(
            ["cp", "/tmp/protocol-build/proto", f"{REPO_ROOT}/proto"], {}
        )
        if copied.exit_code:
            raise RuntimeError("could not install the protocol program")
        removed = await runtime.run(["rm", "-rf", "/tmp/protocol-build"], {})
        if removed.exit_code:
            raise RuntimeError("could not remove temporary protocol source")
        await runtime.write(
            f"{REPO_ROOT}/protocol.py",
            b"def simulate(events: list[list[int]]) -> dict:\n    raise NotImplementedError\n",
        )
        if self.data.access == "blackbox":
            hardened = await runtime.run(
                [
                    "sh",
                    "-c",
                    (
                        "useradd -m agent 2>/dev/null; "
                        f"chown -R agent:agent {REPO_ROOT}; "
                        f"chown root:root {REPO_ROOT}/proto; "
                        f"chmod 0111 {REPO_ROOT}/proto"
                    ),
                ],
                {},
            )
            if hardened.exit_code:
                raise RuntimeError("could not harden the protocol program")

    async def stage_verifier(self, trace: vf.Trace, runtime: vf.Runtime) -> None:
        runner = (
            files("rlvr_coding_env.families.common").joinpath("runner.py").read_bytes()
        )
        nonce = secrets.token_urlsafe(32)
        cases = {
            "nonce": nonce,
            "deliverable": "protocol.py",
            "function_name": "simulate",
            "return_type": "json",
            "cases": [
                [events]
                for events in [self.data.example_events, *self.data.hidden_events]
            ],
        }
        protected = {
            "deliverable": "protocol.py",
            "expected_files": self.data.expected_files,
            "hashes": self.data.protected_hashes,
        }
        self._grading_nonce = nonce
        await runtime.write(f"{GRADER_ROOT}/runner.py", runner)
        await runtime.write(
            f"{GRADER_ROOT}/cases.json",
            json.dumps(cases, allow_nan=False).encode("utf-8"),
        )
        await runtime.write(
            f"{GRADER_ROOT}/protected.json",
            json.dumps(protected, sort_keys=True).encode("utf-8"),
        )
        result = await runtime.run(["rm", "-f", f"{GRADER_ROOT}/result.json"], {})
        if result.exit_code:
            raise RuntimeError("could not clear the grader result file")

    async def _grading(self, runtime: vf.Runtime, trace: vf.Trace) -> dict[str, Any]:
        cached = trace.info.get("protocol_grading")
        if cached is not None:
            return cached
        lock = getattr(self, "_grading_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._grading_lock = lock
        async with lock:
            cached = trace.info.get("protocol_grading")
            if cached is not None:
                return cached
            result = await self._compute_grading(runtime)
            trace.info["protocol_grading"] = result
            return result

    async def _compute_grading(self, runtime: vf.Runtime) -> dict[str, Any]:
        namespace: dict[str, object] = {}
        exec(  # noqa: S102
            compile(
                self.data.reference_source,
                "<trusted-protocol-reference>",
                "exec",
            ),
            namespace,
        )
        reference = namespace["simulate"]
        expected = [
            {"ok": True, "value": reference(events)}  # type: ignore[operator]
            for events in [self.data.example_events, *self.data.hidden_events]
        ]
        return await grade_function(runtime, self._grading_nonce, expected)

    @vf.metric
    async def scope_ok(self, runtime: vf.Runtime, trace: vf.Trace) -> float:
        return float((await self._grading(runtime, trace))["scope_ok"])

    @vf.metric
    async def hidden_pass_frac(self, runtime: vf.Runtime, trace: vf.Trace) -> float:
        return float((await self._grading(runtime, trace))["hidden_pass_frac"])

    @vf.metric
    async def runner_timeout(self, runtime: vf.Runtime, trace: vf.Trace) -> float:
        return float((await self._grading(runtime, trace))["runner_timeout"])

    @vf.metric
    async def example_ok(self, runtime: vf.Runtime, trace: vf.Trace) -> float:
        return float((await self._grading(runtime, trace))["example_ok"])

    @vf.reward(weight=1.0)
    async def solved(self, runtime: vf.Runtime, trace: vf.Trace) -> float:
        grade = await self._grading(runtime, trace)
        return float(
            grade["scope_ok"]
            and grade["runner_completed"]
            and grade["hidden_pass_frac"] == 1.0
        )

    async def validate(self, runtime: vf.Runtime, trace: vf.Trace) -> bool:
        await runtime.write(
            f"{REPO_ROOT}/protocol.py", self.data.reference_source.encode("utf-8")
        )
        await self.finalize(trace, runtime)
        trace.state.artifacts = await collect(
            runtime,
            self.data.artifacts,
            max_bytes=self.data.artifact_max_bytes,
        )
        await vf.grade_submission(self, trace, runtime)
        return trace.reward == 1.0


class ProtocolTasksetConfig(vf.TasksetConfig):
    num_tasks: int = Field(20, ge=1)
    seed_offset: int = 0
    split: Literal["train", "eval"] = "train"
    level: int = Field(0, ge=0, le=5)
    access: Literal["default", "blackbox", "static"] = "default"
    loop_guard: bool = True
    max_tool_output_chars: int | None = Field(None, ge=200)


class ProtocolTaskset(vf.Taskset[ProtocolTask, ProtocolTasksetConfig]):
    def load(self) -> list[ProtocolTask]:
        if self.config.access == "static":
            raise ValueError(
                "access='static' is infeasible: foreign-arch binaries still execute "
                "under this Docker runtime's emulation, so the oracle remains"
            )
        if self.config.access == "blackbox" and self.config.level < 2:
            raise ValueError("access='blackbox' requires level >= 2")
        if (
            self.config.split == "train"
            and self.config.seed_offset + self.config.num_tasks > EVAL_SEED_BASE
        ):
            raise ValueError("train split seed range reaches the eval range")
        seed_base = EVAL_SEED_BASE if self.config.split == "eval" else 0
        first_seed = seed_base + self.config.seed_offset
        tasks = []
        for seed in range(
            first_seed,
            first_seed + self.config.num_tasks,
        ):
            instance = generate(seed, self.config.level)
            source_note = (
                " Its C source is in `proto.c`." if instance.level == 0 else ""
            )
            cli_args = " ".join(f"{op}:{arg}" for op, arg in instance.example_events)
            cli_example = f"./proto {cli_args}" if cli_args else "./proto"
            prompt = (
                "A compiled stateful binary-protocol program is installed at "
                f"{REPO_ROOT}/proto.{source_note} Run it as `./proto [op:arg ...]` "
                "with 0 to 16 events; `op` is a decimal byte and `arg` a decimal "
                "uint32. Each event is accepted or rejected depending on the hidden "
                "finite-state machine, and the program prints canonical JSON with "
                "`final_state` and one output per event (`null` when rejected).\n"
                f"Example session: `{instance.example_events}` (`{cli_example}`) prints "
                f"`{instance.example_output}`.\n\n"
                f"Edit the stub at {REPO_ROOT}/protocol.py (it already exists; you "
                "may also overwrite it with bash) defining "
                "`simulate(events: list[list[int]]) -> dict` to match the program "
                "for any session. A hidden test suite checks many valid and invalid "
                "sessions. Only edit `protocol.py`; do not modify or delete the "
                "provided files. Scratch files are allowed but are deleted before "
                "grading. Grading happens later, in a fresh sandbox where the "
                "provided program is not present and starting subprocesses is "
                "blocked, so your final solution must be self-contained Python. "
                "While you work, you may run the provided program and any tools "
                "freely."
            )
            if self.config.access == "blackbox":
                prompt += (
                    " The binary is execute-only: you can run it but cannot read, "
                    "copy or disassemble it."
                )
            data = ProtocolData(
                id=f"protocol-l{instance.level}-{seed}",
                prompt=prompt,
                seed=seed,
                level=instance.level,
                files=instance.files,
                expected_files=instance.expected_files,
                protected_hashes=instance.protected_hashes,
                c_source=instance.c_source,
                reference_source=instance.reference_source,
                example_events=instance.example_events,
                example_output=instance.example_output,
                hidden_events=instance.hidden_events,
                c_units=instance.c_units,
                access=self.config.access,
                loop_guard=self.config.loop_guard,
                max_tool_output_chars=self.config.max_tool_output_chars,
                image="rlvr-keygen:0.2",
                agent_user="agent" if self.config.access == "blackbox" else None,
                workdir=REPO_ROOT,
                network=vf.NetworkPolicyConfig(allow=[]),
                scoring=vf.ScoringConfig(mode="isolated"),
                artifacts=[vf.Artifact(source=REPO_ROOT)],
            )
            tasks.append(ProtocolTask(data, self.config.task))
        return tasks

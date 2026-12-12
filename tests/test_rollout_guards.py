import asyncio

import pytest
import verifiers.v1 as vf
from pydantic import ValidationError
from verifiers.v1.clients import ModelContext
from verifiers.v1.configs.agent import AgentConfig
from verifiers.v1.configs.client import EvalClientConfig
from verifiers.v1.session import RolloutSession
from verifiers.v1.trace import AgentInfo, TraceTask
from verifiers.v1.utils.decorators import discover_decorated

from rlvr_coding_env.families.bugfix.taskset import BugfixTaskset, BugfixTasksetConfig
from rlvr_coding_env.families.common.guards import (
    DEFAULT_TASK_TIMEOUT,
    LOOP_NUDGE,
    _clip_text,
)
from rlvr_coding_env.families.curriculum.taskset import (
    CurriculumTaskset,
    CurriculumTasksetConfig,
)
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

TASKSETS = [
    (KeygenTaskset, KeygenTasksetConfig, 0),
    (DecompileTaskset, DecompileTasksetConfig, 0),
    (FormatsTaskset, FormatsTasksetConfig, 0),
    (ProtocolTaskset, ProtocolTasksetConfig, 0),
    (BugfixTaskset, BugfixTasksetConfig, 1),
]


def _assistant(index: int, name: str = "bash", arguments: str = "{}") -> vf.AssistantMessage:
    return vf.AssistantMessage(
        tool_calls=[vf.ToolCall(id=f"call-{index}", name=name, arguments=arguments)]
    )


def _tool(index: int, content: str = "ok") -> vf.ToolMessage:
    return vf.ToolMessage(tool_call_id=f"call-{index}", name="bash", content=content)


def _messages(
    calls: list[tuple[str, str]], output: str = "ok"
) -> list[vf.Message]:
    messages = [vf.UserMessage(content="solve the task")]
    for index, (name, arguments) in enumerate(calls):
        messages.extend([_assistant(index, name, arguments), _tool(index, output)])
    return messages


def _same_calls(count: int) -> list[tuple[str, str]]:
    return [("bash", '{"cmd":"./check"}')] * count


def _distinct_calls(count: int) -> list[tuple[str, str]]:
    return [("bash", f'{{"cmd":"command-{index}"}}') for index in range(count)]


def _keygen_task(**config):
    return KeygenTaskset(KeygenTasksetConfig(num_tasks=1, level=0, **config)).load()[0]


def _guard(task, messages):
    return asyncio.run(task.guard_tool_output(vf.Request(messages=messages)))


def _stopped(task, messages) -> bool:
    return asyncio.run(task.repeated_tool_loop(vf.Request(messages=messages)))


def test_clip_text_leaves_short_output_and_bounds_long_output():
    assert _clip_text("short", 200) == "short"
    text = "".join(str(index % 10) for index in range(1000))
    clipped = _clip_text(text, 200)
    assert len(clipped) == 200
    assert clipped.startswith(text[:20])
    assert clipped.endswith(text[-20:])
    assert "truncated from 1000 to 200 chars" in clipped


def test_guard_without_cap_leaves_large_distinct_output_unchanged():
    task = _keygen_task()
    rewritten = _guard(task, _messages(_distinct_calls(2), "x" * 5000))
    assert rewritten is None


def test_guard_clips_only_tail_tool_message():
    task = _keygen_task(max_tool_output_chars=200)
    messages = _messages(_distinct_calls(2), "x" * 1000)
    messages[2] = messages[2].model_copy(update={"content": "small"})
    rewritten = _guard(task, messages)
    assert rewritten is not None
    assert len(rewritten.messages) == len(messages)
    assert rewritten.messages[:-1] == messages[:-1]
    tail = rewritten.messages[-1]
    assert isinstance(tail, vf.ToolMessage)
    assert len(tail.content) == 200
    assert "truncated from 1000 to 200 chars" in tail.content


@pytest.mark.parametrize(
    "calls",
    [
        _same_calls(2),
        [("bash", "A"), ("bash", "B"), ("bash", "A"), ("bash", "B")],
    ],
)
def test_guard_nudges_repeated_command_patterns(calls):
    task = _keygen_task()
    rewritten = _guard(task, _messages(calls))
    assert rewritten is not None
    assert rewritten.messages[-1].content.endswith(LOOP_NUDGE)


def test_guard_does_not_nudge_distinct_calls():
    task = _keygen_task()
    assert _guard(task, _messages(_distinct_calls(4))) is None


def test_loop_guard_false_disables_nudge():
    task = _keygen_task(loop_guard=False)
    assert _guard(task, _messages(_same_calls(4))) is None


def test_repeated_tool_loop_thresholds():
    task = _keygen_task()
    assert not _stopped(task, _messages(_distinct_calls(6)))
    assert not _stopped(task, _messages(_same_calls(3)))
    assert _stopped(task, _messages(_same_calls(4)))
    cycle = [("bash", "A"), ("bash", "B")] * 3
    assert _stopped(task, _messages(cycle))
    disabled = _keygen_task(loop_guard=False)
    assert not _stopped(disabled, _messages(_same_calls(6)))


@pytest.mark.parametrize(("taskset_type", "config_type", "level"), TASKSETS)
def test_taskset_guard_config_defaults_propagation_and_validation(
    taskset_type, config_type, level
):
    config = config_type(num_tasks=1, level=level)
    assert config.loop_guard is True
    assert config.max_tool_output_chars is None
    task = taskset_type(config).load()[0]
    assert task.data.loop_guard is True
    assert task.data.max_tool_output_chars is None

    configured = taskset_type(
        config_type(num_tasks=1, level=level, loop_guard=False, max_tool_output_chars=400)
    ).load()[0]
    assert configured.data.loop_guard is False
    assert configured.data.max_tool_output_chars == 400

    with pytest.raises(ValidationError):
        config_type(max_tool_output_chars=199)


@pytest.mark.parametrize(("taskset_type", "config_type", "level"), TASKSETS)
def test_family_tasks_default_timeout(taskset_type, config_type, level):
    task = taskset_type(config_type(num_tasks=1, level=level)).load()[0]
    assert task.data.timeout == DEFAULT_TASK_TIMEOUT
    assert task.data.timeout.setup == 60.0
    assert task.data.timeout.agent == 300.0
    assert task.data.timeout.finalize == 30.0
    assert task.data.timeout.scoring == 60.0


def test_curriculum_tasks_default_timeout():
    tasks = CurriculumTaskset(CurriculumTasksetConfig(num_tasks=4)).load()
    assert tasks
    assert all(task.data.timeout == DEFAULT_TASK_TIMEOUT for task in tasks)


@pytest.mark.parametrize(("taskset_type", "config_type", "level"), TASKSETS)
def test_rollout_guard_hooks_are_discovered_on_all_families(
    taskset_type, config_type, level
):
    task = taskset_type(config_type(num_tasks=1, level=level)).load()[0]
    intercepts = discover_decorated(task, "intercept")
    stops = task.hooks("stop")
    assert [hook.__name__ for hook in intercepts] == ["guard_tool_output"]
    assert [hook.__name__ for hook in stops] == ["repeated_tool_loop"]
    assert getattr(stops[0], "stop_skip_scoring", False) is False


def test_rollout_session_rewrites_pins_and_stops_repeated_loop():
    task = _keygen_task(max_tool_output_chars=200)
    trace = vf.Trace(
        task=TraceTask(
            type=type(task).__name__, data=task.data, key=task.key, hash=task.hash
        ),
        agent=AgentInfo(config=AgentConfig()),
    )
    session = RolloutSession(
        ctx=ModelContext(model="test-model", client=EvalClientConfig()),
        trace=trace,
        request_interceptors=discover_decorated(task, "intercept"),
        request_stops=task.hooks("stop"),
    )
    messages = [vf.UserMessage(content="solve the task")]
    for index in range(1, 4):
        output = "x" * 1000 if index == 3 else "ok"
        messages.extend(
            [
                _assistant(index, "bash", '{"cmd":"./check"}'),
                _tool(index, output),
            ]
        )

    rewritten, records, stop_name = asyncio.run(
        session.rewrite_request(vf.Request(messages=messages))
    )
    assert stop_name is None
    assert len(rewritten.messages) == len(messages)
    assert isinstance(rewritten.messages[-1], vf.ToolMessage)
    assert rewritten.messages[-1].tool_call_id == "call-3"
    assert "truncated from 1000 to 200 chars" in rewritten.messages[-1].content
    assert rewritten.messages[-1].content.endswith(LOOP_NUDGE)
    assert any(record.handler == "guard_tool_output" for record in records)
    assert session.pinned_tool_results

    continued = [
        *messages,
        _assistant(4, "bash", '{"cmd":"./check"}'),
        _tool(4, "done"),
    ]
    stopped, stop_records, stop_name = asyncio.run(
        session.rewrite_request(vf.Request(messages=continued))
    )
    assert stop_name == "repeated_tool_loop"
    assert stopped.messages[6].content == rewritten.messages[-1].content
    assert stopped.messages[-1].content.endswith(LOOP_NUDGE)
    assert any(record.handler == "guard_tool_output" for record in stop_records)

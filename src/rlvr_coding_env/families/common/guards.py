"""Shared rollout guards for repeated tool loops and oversized tool output."""

from typing import Any

import verifiers.v1 as vf

DEFAULT_TASK_TIMEOUT = vf.TaskTimeout(
    setup=60.0,
    agent=300.0,
    finalize=30.0,
    scoring=60.0,
)

LOOP_NUDGE = "\n[note: you are repeating the same command. If your deliverable is written and verified, reply in plain text to finish; otherwise try a different command.]"


def _tool_calls(messages) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    for msg in messages:
        if isinstance(msg, vf.AssistantMessage):
            calls.extend((tc.name, tc.arguments) for tc in msg.tool_calls or ())
    return calls


def _clip_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    notice = f"\n[... truncated from {len(text)} to {max_chars} chars; pipe output through head/tail or print summaries ...]\n"
    budget = max_chars - len(notice)
    if budget <= 0:
        return text[:max_chars]
    head = budget // 2
    tail = budget - head
    return f"{text[:head]}{notice}{text[-tail:]}" if tail else f"{text[:head]}{notice}"


def _is_nudging(calls: list[tuple[str, str]]) -> bool:
    return (len(calls) >= 2 and calls[-1] == calls[-2]) or (
        len(calls) >= 4 and len(set(calls[-4:])) <= 2
    )


def _is_stuck_loop(calls: list[tuple[str, str]]) -> bool:
    return (len(calls) >= 4 and len(set(calls[-4:])) == 1) or (
        len(calls) >= 6 and len(set(calls[-6:])) <= 2
    )


class RolloutGuardMixin:
    data: Any

    @vf.intercept
    async def guard_tool_output(self, request: vf.Request) -> vf.Request | None:
        if (
            not request.messages
            or not isinstance(request.messages[-1], vf.ToolMessage)
            or not isinstance(request.messages[-1].content, str)
        ):
            return None
        max_chars = getattr(self.data, "max_tool_output_chars", None)
        loop_guard = getattr(self.data, "loop_guard", True)
        content = request.messages[-1].content
        new_content = _clip_text(content, max_chars) if max_chars is not None else content
        if loop_guard and _is_nudging(_tool_calls(request.messages)):
            new_content = new_content + LOOP_NUDGE
        if new_content == content:
            return None
        return request.model_copy(
            update={
                "messages": [
                    *request.messages[:-1],
                    request.messages[-1].model_copy(update={"content": new_content}),
                ]
            }
        )

    @vf.stop
    async def repeated_tool_loop(self, request: vf.Request) -> bool:
        if not getattr(self.data, "loop_guard", True):
            return False
        return _is_stuck_loop(_tool_calls(request.messages))

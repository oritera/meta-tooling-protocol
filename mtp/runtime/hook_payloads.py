"""Typed hook payload contracts for MTP runtime events.

TypedDicts are dicts at runtime — backward-compatible with code that
treats payloads as plain dict[str, object].
"""

from __future__ import annotations

from typing import TypedDict


class MtpToolCallPayload(TypedDict):
    """Payload for BEFORE_MTP_TOOL_CALL hook events."""

    call_id: str
    parent_call_id: str | None
    call_depth: int
    namespace: str
    toolset: str
    tool_name: str
    qualified_name: str
    infra_type: str
    cwd: str
    args: list[object]
    kwargs: dict[str, object]


class MtpToolCallAfterPayload(MtpToolCallPayload):
    """Payload for AFTER_MTP_TOOL_CALL hook events (extends before payload)."""

    result: object | None
    error: str
    duration_ms: int


class ToolUsePayload(TypedDict):
    """Payload for BEFORE_TOOL_USE hook events."""

    code: str


class ToolUseAfterPayload(TypedDict):
    """Payload for AFTER_TOOL_USE hook events."""

    code: str
    stdout: str
    error: str

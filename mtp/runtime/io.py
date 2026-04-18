"""
I/O models for MTP runtime.
"""

from __future__ import annotations

from typing import Any, Optional, List
import traceback

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = [
    "BlockingInput",
    "BlockingOutput",
    "InstanceStatus",
    "ToolCallTrace",
    "Traceback",
    "TracebackFrame",
]


class BlockingInput(BaseModel):
    """Tool input."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "code": "result = {'ok': True}",
                    "timeout": 30,
                    "notebook_path": None,
                    "instance_id": "inst_123",
                }
            ]
        }
    )

    code: str = Field(..., description="Python code to execute")
    timeout: int = Field(30, description="Execution timeout (seconds)")
    notebook_path: Optional[str] = Field(
        None,
        description="Path to persist outputs as an .ipynb notebook",
    )
    instance_id: Optional[str] = Field(
        None,
        description="Explicit runtime instance id returned by new_instance()",
    )

    def __repr__(self) -> str:
        note = f", notebook={self.notebook_path}" if self.notebook_path else ""
        instance = f", instance={self.instance_id}" if self.instance_id else ""
        return f"Tool: MTP (timeout={self.timeout}s{note}{instance})\n\n{self.code}"


class TracebackFrame(BaseModel):
    """代表调用栈中的一层"""

    filename: str
    lineno: Optional[int]
    name: str
    line: Optional[str] = ""


class Traceback(BaseModel):
    """结构化的异常对象"""

    exc_type: str = Field(..., description="Exception type name, e.g. 'ValueError'")
    exc_value: str = Field(..., description="Exception message")
    frames: List[TracebackFrame] = Field(default_factory=list)

    @classmethod
    def from_exception(cls, exc: BaseException) -> "Traceback":
        tb = exc.__traceback__
        frames: List[TracebackFrame] = []
        if tb is not None:
            extracted = traceback.extract_tb(tb)
            frames = [
                TracebackFrame(
                    filename=frame.filename,
                    lineno=frame.lineno,
                    name=frame.name,
                    line=frame.line or "",
                )
                for frame in extracted
            ]
        return cls(
            exc_type=type(exc).__name__,
            exc_value=str(exc),
            frames=frames,
        )

    def to_string(self) -> str:
        """还原为标准的 Python traceback 字符串，用于打印"""
        lines = ["Traceback (most recent call last):"]
        for frame in self.frames:
            lines.append(f'  File "{frame.filename}", line {frame.lineno}, in {frame.name}')
            if frame.line:
                lines.append(f"    {frame.line.strip()}")
        lines.append(f"{self.exc_type}: {self.exc_value}")
        return "\n".join(lines)


class ToolCallTrace(BaseModel):
    """Structured trace for an inner MTP tool invocation."""

    call_id: str = Field(..., description="Unique tool call id")
    parent_call_id: str | None = Field(default=None, description="Parent tool call id")
    depth: int = Field(default=0, description="Nested call depth")
    namespace: str = Field(default="", description="Namespace name")
    toolset: str = Field(default="", description="Toolset name")
    tool_name: str = Field(default="", description="Tool name")
    qualified_name: str = Field(default="", description="Qualified tool name")
    infra_type: str = Field(default="", description="Infra type")
    args: list[Any] = Field(default_factory=list, description="Positional arguments snapshot")
    kwargs: dict[str, Any] = Field(default_factory=dict, description="Keyword arguments snapshot")
    result: Any | None = Field(default=None, description="Result snapshot")
    error: str = Field(default="", description="Error summary")
    duration_ms: int = Field(default=0, description="Execution duration in milliseconds")


class BlockingOutput(BaseModel):
    """Tool output."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "stdout": "",
                    "stderr": "",
                    "result": {"ok": True},
                    "tool_calls": [],
                    "traceback": None,
                }
            ]
        },
    )

    stdout: str = Field(default="", description="Captured stdout")
    stderr: str = Field(default="", description="Captured stderr")
    instance_id: Optional[str] = Field(
        default=None,
        description=(
            "Runtime instance this call executed against. Always populated on "
            "return — echo it back as the `instance_id` argument to subsequent "
            "python_exec calls to reuse variables and in-memory state."
        ),
    )
    result: Optional[Any] = Field(
        default=None,
        description="Value of last expression (auto-sanitized to JSON-safe types)",
    )

    @field_validator("result", mode="before")
    @classmethod
    def _ensure_json_safe(cls, v: object) -> object:
        """Coerce non-serializable result values to their repr string."""
        if v is None:
            return None
        if isinstance(v, (str, int, float, bool)):
            return v
        if isinstance(v, (list, tuple)):
            return [cls._ensure_json_safe(item) for item in v]
        if isinstance(v, dict):
            return {str(k): cls._ensure_json_safe(val) for k, val in v.items()}
        try:
            import json
            json.dumps(v)
            return v
        except (TypeError, ValueError):
            return repr(v)
    tool_calls: list[ToolCallTrace] = Field(
        default_factory=list,
        description="Inner MTP tool call traces collected during execution",
    )
    traceback: Optional[Traceback] = Field(None, description="Error traceback")

    def __repr__(self) -> str:
        if self.traceback:
            lines = []
            if self.stderr.strip():
                lines.append(f"[stderr]\n{self.stderr.strip()}")
            lines.append(f"\n[Traceback]\n{self.traceback.to_string()}")
            return "\n".join(lines)

        lines = []
        if self.stdout.strip():
            lines.append(f"[stdout]\n{self.stdout.strip()}")
        if self.stderr.strip():
            lines.append(f"[stderr]\n{self.stderr.strip()}")
        if self.result is not None:
            lines.append(f"[result]\n{self.result}")
        return "\n\n".join(lines) if lines else "(no output)"


class InstanceStatus(BaseModel):
    """Instance lifecycle status."""

    active: bool = Field(..., description="Whether an instance is active")
    message: str = Field(..., description="Status message")
    instance_id: Optional[str] = Field(None, description="Instance id")


class InstanceInfo(BaseModel):
    """Descriptive snapshot of a registered runtime instance."""

    id: str = Field(..., description="Instance id (as returned by new_instance)")
    description: str = Field(
        default="",
        description="Free-form description set at creation time, for humans/LLMs to tell instances apart",
    )
    busy: bool = Field(
        default=False,
        description="True while a python_exec cell is actively running on this instance",
    )
    job_count: int = Field(
        default=0,
        description="Number of live background jobs started via job_start()",
    )
    notebook_path: Optional[str] = Field(
        default=None,
        description="Optional .ipynb path this instance persists to",
    )

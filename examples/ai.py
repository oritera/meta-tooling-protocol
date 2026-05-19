import argparse
import asyncio
import json

from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent, FunctionToolset, ToolOutput, messages as ai_messages
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.run import AgentRunResultEvent

from mtp.runtime import Instance
from mtp.adapters import PydanticAdapter
from mtp.runtime import BlockingOutput


class InfraResult(BaseModel):
    value: object | None = None


def _coerce_blocking_output(content: object) -> BlockingOutput | None:
    if isinstance(content, BlockingOutput):
        return content
    if isinstance(content, dict):
        try:
            return BlockingOutput.model_validate(content)
        except Exception:
            return None
    if isinstance(content, str):
        raw = content.strip()
        if raw.startswith("{") or raw.startswith("["):
            try:
                return BlockingOutput.model_validate_json(raw)
            except Exception:
                return None
    return None


def _render_tool_result(content: object) -> str:
    if isinstance(content, str):
        raw = content.strip()
        if _coerce_blocking_output(raw) is None:
            return raw
    blocking = _coerce_blocking_output(content)
    returncode = None
    if isinstance(content, dict):
        returncode = content.get("returncode")

    if blocking is not None:
        stdout = blocking.stdout
        stderr = blocking.stderr
        result_val = blocking.result
        tb = blocking.traceback
    else:
        if isinstance(content, dict):
            stdout = content.get("stdout")
            stderr = content.get("stderr")
            result_val = content.get("result")
            tb = content.get("traceback")
        else:
            stdout = getattr(content, "stdout", None)
            stderr = getattr(content, "stderr", None)
            result_val = getattr(content, "result", None)
            tb = getattr(content, "traceback", None)

    if tb:
        if isinstance(tb, dict):
            exc_type = tb.get("exc_type") or tb.get("type")
            exc_value = tb.get("exc_value") or tb.get("value")
        else:
            exc_type = getattr(tb, "exc_type", None) or getattr(tb, "type", None)
            exc_value = getattr(tb, "exc_value", None) or getattr(tb, "value", None)
        if exc_type or exc_value:
            return f"error: {exc_type}: {exc_value}".strip(": ")
        return "error"

    if stdout:
        return str(stdout).rstrip()
    if stderr:
        return str(stderr).rstrip()
    if result_val is not None:
        return str(result_val).rstrip()
    if returncode is not None:
        return f"returncode: {returncode}"
    return ""


def _normalize_tool_args(raw: object) -> object:
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                return json.loads(text)
            except Exception:
                return raw
    return raw


def _format_tool_arg_value(key: str, value: object) -> object:
    if key == "args" and isinstance(value, list):
        return " ".join(str(item) for item in value)
    return value


async def main() -> None:
    parser = argparse.ArgumentParser(description="Pydantic AI + mtp example")
    parser.add_argument("prompt", nargs="*", help="User prompt")
    parser.add_argument("--api-key", required=True, help="OpenAI API key")
    parser.add_argument("--base-url", required=True, help="OpenAI base URL")
    parser.add_argument("--model", required=True, help="OpenAI model")
    parser.add_argument("--debug", action="store_true", help="Stream ReAct dialogue")
    args = parser.parse_args()

    user_prompt = " ".join(args.prompt).strip() or "返回一个最小示例结果"

    model = OpenAIChatModel(
        model_name=args.model,
        provider=OpenAIProvider(openai_client=AsyncOpenAI(api_key=args.api_key, base_url=args.base_url)),
    )

    tool = PydanticAdapter(Instance()).tool()
    system_prompt = (
        "Use mtp to run Python code. "
        "Always set the final output to a variable named result. "
        "Example:\n"
        "result = {'echo': 'ok'}"
    )

    agent = Agent(
        model=model,
        output_type=ToolOutput(InfraResult),
        system_prompt=system_prompt,
        toolsets=[FunctionToolset(tools=[tool])],
    )

    @agent.output_validator
    def _require_value(data: InfraResult) -> InfraResult:
        if data.value is None:
            raise ModelRetry("value is empty; call mtp and retry.")
        return data

    try:
        if args.debug:
            print(f"[user] {user_prompt}")
            run_result = None
            in_text = False
            async for event in agent.run_stream_events(user_prompt):
                if isinstance(event, AgentRunResultEvent):
                    run_result = event.result
                    continue
                if isinstance(event, ai_messages.PartStartEvent):
                    if getattr(event.part, "part_kind", "") == "text" and not in_text:
                        print("[assistant] ", end="", flush=True)
                        in_text = True
                elif isinstance(event, ai_messages.PartDeltaEvent):
                    if getattr(event.delta, "part_delta_kind", "") == "text":
                        print(event.delta.content_delta, end="", flush=True)
                elif isinstance(event, ai_messages.PartEndEvent):
                    if getattr(event.part, "part_kind", "") == "text" and in_text:
                        print("", flush=True)
                        in_text = False
                elif isinstance(event, (ai_messages.FunctionToolCallEvent, ai_messages.BuiltinToolCallEvent)):
                    part = event.part
                    args_obj = _normalize_tool_args(part.args)
                    if part.tool_name == "python_exec":
                        if isinstance(args_obj, dict):
                            code = args_obj.get("code", "")
                            extras = [
                                f"{key}: {_format_tool_arg_value(key, value)}"
                                for key, value in args_obj.items()
                                if key != "code" and value is not None
                            ]
                            if extras:
                                print(f"[tool call] {part.tool_name}\n{code}\n" + "\n".join(extras))
                            else:
                                print(f"[tool call] {part.tool_name}\n{code}")
                        elif args_obj is None:
                            print(f"[tool call] {part.tool_name}")
                        else:
                            print(f"[tool call] {part.tool_name}\n{args_obj}")
                    else:
                        if isinstance(args_obj, dict):
                            if args_obj:
                                lines = [
                                    f"{key}: {_format_tool_arg_value(key, value)}"
                                    for key, value in args_obj.items()
                                ]
                                print(f"[tool call] {part.tool_name}\n" + "\n".join(lines))
                            else:
                                print(f"[tool call] {part.tool_name}")
                        elif isinstance(args_obj, list):
                            if args_obj:
                                print(f"[tool call] {part.tool_name}\n" + "\n".join(str(item) for item in args_obj))
                            else:
                                print(f"[tool call] {part.tool_name}")
                        elif args_obj is None:
                            print(f"[tool call] {part.tool_name}")
                        else:
                            print(f"[tool call] {part.tool_name} {args_obj}".rstrip())
                elif isinstance(event, (ai_messages.FunctionToolResultEvent, ai_messages.BuiltinToolResultEvent)):
                    payload = event.content if hasattr(event, "content") else None
                    if payload is None:
                        result_payload = getattr(event, "result", None)
                        payload = getattr(result_payload, "content", result_payload)
                    message = _render_tool_result(payload)
                    if message:
                        if "\n" in message:
                            print("[tool result]")
                            print(message)
                        else:
                            print(f"[tool result] {message}")
            if run_result is None:
                raise RuntimeError("No final result received from stream.")
            output = run_result.output
        else:
            output = (await agent.run(user_prompt)).output
    except Exception as exc:
        print(json.dumps({"error": str(exc), "type": exc.__class__.__name__}, ensure_ascii=False))
        return

    value = output.value
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False))
    else:
        print("" if value is None else value)


if __name__ == "__main__":
    asyncio.run(main())

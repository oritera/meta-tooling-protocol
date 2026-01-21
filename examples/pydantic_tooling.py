import argparse
import asyncio
import sys
from pathlib import Path

import yaml
from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent as PydanticAIAgent, FunctionToolset, ToolOutput
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.models.openai import OpenAIChatModel

from tooling import PydanticTooling, Instance


REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config.yaml"


class InfraResult(BaseModel):
    value: object | None = None


async def main() -> None:
    parser = argparse.ArgumentParser(description="Pydantic tooling example")
    parser.add_argument("prompt", nargs="*", help="User prompt")
    args = parser.parse_args()

    user_prompt = " ".join(args.prompt).strip() or "返回一个最小示例结果"

    if not CONFIG_PATH.exists():
        raise RuntimeError(f"Config not found: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    provider = config.get("provider", {})
    if provider.get("provider") not in (None, "", "openai"):
        raise RuntimeError("Only openai provider is supported in this example.")
    api_key = provider.get("api_key", "")
    model_name = provider.get("model", "gpt-4o-mini")
    base_url = provider.get("base_url") or None
    if not api_key:
        raise RuntimeError("Missing provider.api_key in config.yaml")

    model = OpenAIChatModel(
        model_name=model_name,
        provider=OpenAIProvider(
            openai_client=AsyncOpenAI(api_key=api_key, base_url=base_url)
        ),
    )

    instance = Instance()
    tool = PydanticTooling(instance).tool()

    system_prompt = (
        "Use meta_tooling to run Python code. "
        "Always set the final output to a variable named result. "
        "Example:\n"
        "result = {'echo': 'ok'}"
    )

    agent = PydanticAIAgent(
        model=model,
        output_type=ToolOutput(InfraResult),
        system_prompt=system_prompt,
        toolsets=[FunctionToolset(tools=[tool])],
    )

    @agent.output_validator
    def _require_value(data: InfraResult) -> InfraResult:
        if data.value is None:
            raise ModelRetry("value is empty; call meta_tooling and retry.")
        return data

    result = await agent.run(user_prompt)
    print(result.output.model_dump())


if __name__ == "__main__":
    asyncio.run(main())

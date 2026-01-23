import argparse
import asyncio
from openai import AsyncOpenAI
from pydantic import BaseModel
from pydantic_ai import Agent as PydanticAIAgent, FunctionToolset, ToolOutput
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.models.openai import OpenAIChatModel

from mtp import PydanticAdapter, Instance


class InfraResult(BaseModel):
    value: object | None = None


async def main() -> None:
    parser = argparse.ArgumentParser(description="Pydantic mtp example")
    parser.add_argument("prompt", nargs="*", help="User prompt")
    parser.add_argument("--api-key", required=True, help="OpenAI API key")
    parser.add_argument("--base-url", required=True, help="OpenAI base URL")
    parser.add_argument("--model", required=True, help="OpenAI model")
    args = parser.parse_args()

    user_prompt = " ".join(args.prompt).strip() or "返回一个最小示例结果"

    api_key = args.api_key
    base_url = args.base_url
    model_name = args.model

    model = OpenAIChatModel(
        model_name=model_name,
        provider=OpenAIProvider(
            openai_client=AsyncOpenAI(api_key=api_key, base_url=base_url)
        ),
    )

    instance = Instance()
    tool = PydanticAdapter(instance).tool()

    system_prompt = (
        "Use mtp to run Python code. "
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
            raise ModelRetry("value is empty; call mtp and retry.")
        return data

    result = await agent.run(user_prompt)
    print(result.output.model_dump())


if __name__ == "__main__":
    asyncio.run(main())

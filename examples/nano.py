import os
import sys

from pydantic_ai import Agent, FunctionToolset
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider
from mtp import PydanticAdapter

provider = OpenAIProvider(base_url=os.getenv("OPENAI_BASE_URL"), api_key=os.getenv("OPENAI_API_KEY"))
profile = OpenAIModelProfile(
    openai_supports_strict_tool_definition=False,
    openai_supports_tool_choice_required=False,
)
model = OpenAIChatModel(os.getenv("OPENAI_MODEL", "gemini-3-flash"), provider=provider, profile=profile)

adapter = PydanticAdapter()
agent = Agent(model, toolsets=[FunctionToolset(tools=[adapter.tool()])])

result = agent.run_sync(" ".join(sys.argv[1:]))
print(result.output)

import sys
from pydantic_ai import Agent, FunctionToolset
from mtp.adapters import PydanticAdapter

agent = Agent(toolsets=[FunctionToolset(tools=[PydanticAdapter().tool()])])
print(agent.run_sync(" ".join(sys.argv[1:])).output)

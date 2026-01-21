from tooling import LangchainTooling

tool = LangchainTooling().tool()
result = tool.invoke({"code": "result = 10 * 2", "timeout": 5})
print(result)

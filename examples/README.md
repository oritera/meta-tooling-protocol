# mtp examples

Minimal usage examples for python_exec-only adapters.

Install optional dependencies before running:

- API: `pip install "mtp[api]"`
- LangChain: `pip install "mtp[langchain]"`
- MCP: `pip install "mtp[mcp]"`

Examples:

- `nano.py`
- `ai.py`
- `langchain_adapter.py`

`ai.py` supports `--debug` to stream ReAct dialogue and prints only
the final value or tool output text (no raw JSON dumps).
- `gogo_cmd.py`

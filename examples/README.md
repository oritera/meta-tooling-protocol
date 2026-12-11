# MTP Examples

Minimal usage examples for MTP (`meta-tooling-protocol`).

Install optional dependencies before running:

- API: `pip install "meta-tooling-protocol[api] @ git+https://github.com/oritera/meta-tooling-protocol.git"`
- MCP: `pip install "meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git"`

Examples:

- `nano.py` — 6-line Pydantic AI agent backed by `python_exec`
- `ai.py` — streaming ReAct agent example (`--debug` prints tool calls and outputs)
- `mcp_http_server/` — expose custom `@namespace`/`@toolset`/`@tool` tools over MCP HTTP
- `python_infra_package/` — register a local Python tool package via `infra.yaml`
- `registry_roundtrip/` — push and pull a tool namespace via a Git-backed MTP registry

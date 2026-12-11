# MTP Claude Code Plugin

A Claude Code plugin that integrates [MTP](https://github.com/oritera/meta-tooling-protocol) (Meta Tooling Protocol) as an MCP server, providing a persistent Python runtime with access to all your registered infrastructure tools.

## Prerequisites

- **Python 3.11+**
- **uv** (includes uvx) — [install guide](https://docs.astral.sh/uv/getting-started/installation/)

| Platform | Install command |
|----------|----------------|
| Linux/macOS | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Windows | `powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

No separate `pip install` step is needed — the plugin uses `uvx` to auto-download MTP on first launch.

## Installation

### Recommended: plugin directory

```bash
claude --plugin-dir ./claude-code-plugin
```

### Development: from source

```bash
git clone https://github.com/oritera/meta-tooling-protocol.git && cd meta-tooling-protocol
claude --plugin-dir ./claude-code-plugin
```

## What This Plugin Provides

### MCP Server (auto-started)

The plugin launches `mtp mcp` via `uvx`, exposing the `python_exec` tool. This gives Claude a **persistent Python runtime** where variables, imports, and state survive across calls.

On first start, `uvx` downloads and caches `meta-tooling-protocol[mcp]` automatically (~10-20s). Subsequent starts are instant.

### Slash Commands

- `/mtp:setup` — Install and configure MTP for your project
- `/mtp:doc` — View documentation for registered tools
- `/mtp:tools` — List all available tools
- `/mtp:add` — Add new tools (MCP, OpenAPI, Python, CLI)

### Skills

- **mtp-usage** — How to use `python_exec`, import tools, discover APIs, and share state
- **mtp-developer** — How to create custom tools with `@namespace`, `@toolset`, and `@tool` decorators

## Quick Start

1. Install the plugin (see above)
2. Run `/mtp:setup` to initialize your project
3. Add tools with `/mtp:add` or `mtp add <name>` in the terminal
4. Use `python_exec` to run code with access to all registered tools:

```python
from mtp.tools import github
github.list_repos(owner="anthropics")
```

5. Explore with `docs()`, `dir()`, and `help()` inside `python_exec`

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `uvx: command not found` | Install uv (see Prerequisites table above) |
| MCP server fails to start | Run `uvx --from 'meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git' mtp mcp` manually to see errors |
| `python_exec` not available | Check `/mcp` in Claude Code to verify the mtp server is connected |

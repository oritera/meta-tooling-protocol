# MTP Claude Code Plugin

A Claude Code plugin that integrates [MTP](https://github.com/anthropics/mtp) (Meta Tooling Protocol) as an MCP server, providing a persistent Python runtime with access to all your registered infrastructure tools.

## Prerequisites

- Python 3.10+
- MTP installed: `pip install mtp`
- Claude Code CLI

## Installation

```bash
claude --plugin-dir ./claude-code-plugin
```

## What This Plugin Provides

### MCP Server

Automatically starts `mtp mcp` as a stdio MCP server, exposing the `python_exec` tool. This gives Claude a persistent Python runtime where variables and state survive across calls.

### Slash Commands

- `/mtp:setup` - Install and configure MTP for your project
- `/mtp:doc` - View documentation for registered tools
- `/mtp:tools` - List all available tools
- `/mtp:add` - Add new tools (MCP, OpenAPI, Python, CLI)

### Skills

- **mtp-usage** - How to use `python_exec`, import tools, discover APIs, and share state
- **mtp-developer** - How to create custom tools with `@namespace`, `@toolset`, and `@tool` decorators

## Quick Start

1. Install the plugin and run `/mtp:setup`
2. Add tools with `/mtp:add` or `mtp add <name>` in the terminal
3. Use `python_exec` to run code with access to all registered tools:

```python
from mtp.tools import github
result = github.list_repos(owner="anthropics")
```

4. Explore with `doc()`, `dir()`, and `help()` inside `python_exec`

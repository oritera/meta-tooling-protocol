# MCP HTTP Server (Pure Code)

This example shows how to expose MCP over HTTP **without using the CLI**.

## Prerequisites

Install MCP dependencies:

```
pip install "meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git"
```

## Run

```
python server.py
```

The server starts at:

```
http://127.0.0.1:8765/mcp
```

## What it exposes

- Built-in `python_exec`
- `demo.math.add(a, b)`
- `demo.echo(value)`

## Notes

- The server uses `MCPAdapter(aggregate=True)` so all `@tool` functions are exposed.
- For only `python_exec`, set `aggregate=False`.
- You can change host/port/path inside `server.py`.

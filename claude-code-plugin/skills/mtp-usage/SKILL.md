# MTP Usage

## Overview

MTP (Meta Tooling Protocol) provides `python_exec` - a persistent Python runtime that gives you access to all registered infrastructure tools. Code executes in a long-lived process where variables and state persist across calls.

## python_exec Basics

The `python_exec` MCP tool executes Python code and returns structured output. Assign your final value to `result` to return it.

```python
# Simple computation
x = 42
result = x * 2
# Returns: result=84

# Multi-line with imports
import json
data = {"key": "value"}
result = json.dumps(data, indent=2)
```

### Persistent State

Variables survive across `python_exec` calls. The runtime stays in memory:

```python
# Call 1: Initialize
counter = 0
data = []

# Call 2: State persists
counter += 1
data.append("item")
result = {"counter": counter, "data": data}
# result={"counter": 1, "data": ["item"]}
```

### Output Format

`python_exec` returns `BlockingOutput` with fields:
- `result` - The value assigned to `result` (structured data)
- `stdout` - Captured print output
- `stderr` - Captured stderr
- `traceback` - Error traceback if execution failed

## Importing Infra Tools

All registered tools are available via `from mtp.tools import <name>`:

```python
from mtp.tools import github
result = github.list_repos(owner="anthropics")
```

There are four tool types:

### MCP Tools
```python
from mtp.tools import github
result = github.list_repos(owner="anthropics")
```

### OpenAPI SDKs
```python
from mtp.tools import myapi
help(myapi)  # Explore the generated SDK
```

### Python Tools
```python
from mtp.tools import mytools
result = mytools.math.add(a=1, b=2)
```

### CLI Tools
```python
from mtp.tools import gogo
result = gogo(args=["--version"])
```

## Progressive Discovery

Use these three levels to explore available tools:

### Level 1: `doc()` - MTP Documentation
```python
from mtp.core.docgen import doc

doc()                    # All tools overview
doc('github')            # Specific namespace
doc('mytools', 'math')   # Specific toolset
doc(tool='python_exec')  # Specific tool
```

### Level 2: `dir()` - List Attributes
```python
from mtp.tools import github
dir(github)  # ['list_repos', 'create_issue', ...]
```

### Level 3: `help()` - Detailed Python Help
```python
from mtp.tools import github
help(github.list_repos)  # Full signature, docstring, parameters
```

**Pattern**: Start with `doc()` to see what's available, `dir()` to list methods, `help()` for details.

## Shared Heap

The global heap enables data sharing across different runtime instances:

```python
from mtp.runtime import heap_set, heap_get

# Store data (accessible from any instance)
heap_set("config", {"debug": True, "version": "1.0"})

# Retrieve from any instance
config = heap_get("config")
```

Use the heap for:
- Sharing state between independent `python_exec` calls
- Coordinating work across multiple agents or sessions
- Maintaining global application state

## Best Practices

1. **Always assign to `result`** - This is how you return data from `python_exec`
2. **Leverage persistence** - Initialize expensive resources once, reuse across calls
3. **Use `from mtp.tools import`** - Standard pattern for accessing all infra tools
4. **Discover before using** - Run `doc()` first, then `dir()` and `help()` on specific tools
5. **Use heap for cross-instance data** - `heap_set`/`heap_get` for sharing between sessions

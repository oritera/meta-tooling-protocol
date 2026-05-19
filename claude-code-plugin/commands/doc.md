# /mtp:doc - View Tool Documentation

Generate and display documentation for MTP tools.

## Steps

1. Use the `python_exec` MCP tool to call `docs()`:

```python
from mtp.core.docgen import docs
docs()
```

2. To view docs for a specific namespace, toolset, or tool, pass arguments:

```python
# Specific namespace
docs('github')

# Specific toolset
docs('mytools', 'math')

# Specific tool
docs(tool='python_exec')
```

3. For full documentation including the runtime prompt:

```python
from mtp.core.docgen import combined_docs
combined_docs()
```

Present the documentation to the user in a readable format. If the output is large, summarize the available namespaces and tools, then offer to show details for specific ones.

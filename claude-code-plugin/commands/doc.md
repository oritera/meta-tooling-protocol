# /mtp:doc - View Tool Documentation

Generate and display documentation for MTP tools.

## Steps

1. Use the `python_exec` MCP tool to call `doc()`:

```python
from mtp.core.docgen import doc
result = doc()
```

2. To view docs for a specific namespace, toolset, or tool, pass arguments:

```python
# Specific namespace
result = doc('github')

# Specific toolset
result = doc('mytools', 'math')

# Specific tool
result = doc(tool='python_exec')
```

3. For full documentation including the runtime prompt:

```python
result = doc(full=True)
```

Present the documentation to the user in a readable format. If the output is large, summarize the available namespaces and tools, then offer to show details for specific ones.

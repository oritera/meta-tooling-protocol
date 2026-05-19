# /mtp:tools - List Available Tools

List all registered MTP tools and explore their capabilities.

## Steps

1. Run `mtp list` to show all registered infra tools:
   ```bash
   mtp list
   ```

2. For deeper exploration, use `python_exec` to inspect tools interactively:

```python
from mtp.core.docgen import docs
docs()
```

3. To explore a specific tool's API:

```python
from mtp.tools import <name>
help(<name>)
dir(<name>)
```

Present the tool list to the user grouped by type (MCP, OpenAPI, Python, CLI). For each tool, show its name and a brief description.

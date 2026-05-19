# /mtp:add - Add a New Tool

Add a new tool to the MTP infra registry.

## Steps

1. Ask the user what type of tool they want to add:
   - **MCP server** - An existing MCP server (e.g., from npm or PyPI)
   - **OpenAPI spec** - An OpenAPI/Swagger specification URL or file
   - **Python module** - A Python file with `@tool` decorated functions
   - **CLI command** - A command-line tool to wrap

2. Based on the type, run the appropriate `mtp add` command:

### MCP Server
```bash
mtp add <name>
```
This uses the MTP registry to find and configure the MCP server.

### OpenAPI Spec
```bash
mtp add openapi <name> --source <url-or-path>
```

### Python Module
```bash
mtp add python <name> --path <path-to-file>
```

### CLI Command
```bash
mtp add cmd <name> -- <command> [args...]
```

3. Verify the tool was added:
```bash
mtp list
```

4. Test the tool via `python_exec`:
```python
from mtp.tools import <name>
help(<name>)
```

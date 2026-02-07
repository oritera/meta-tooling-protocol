# /mtp:setup - Install and Configure MTP

Ensure MTP is installed and configured for this project.

## Steps

1. Check if `mtp` is available on PATH:
   ```bash
   mtp --version
   ```
   If not installed, tell the user to run `pip install mtp` (or `uv pip install mtp`).

2. Check if `infra.yaml` exists in the project root. If not, create one:
   ```bash
   mtp init
   ```

3. List currently registered tools:
   ```bash
   mtp list
   ```

4. Ask the user if they want to add any tools (MCP servers, OpenAPI specs, Python modules, or CLI commands). Use `/mtp:add` for each.

5. Verify the MCP server starts correctly:
   ```bash
   mtp mcp --transport stdio
   ```
   (Ctrl+C to stop after confirming it starts without errors.)

Report the results to the user and suggest next steps.

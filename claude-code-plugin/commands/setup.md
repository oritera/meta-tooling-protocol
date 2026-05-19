# /mtp:setup - Install and Configure MTP

Ensure MTP is installed and configured for this project.

## Steps

1. Check if `uvx` is available:
   ```bash
   uvx --version
   ```
   If not installed, guide the user to install `uv`:
   - **Linux/macOS**: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - **Windows**: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`

2. Verify MTP works via uvx:
   ```bash
   uvx --from 'meta-tooling-protocol' mtp --version
   ```

3. Initialize infra.yaml if it doesn't exist:
   ```bash
   uvx --from 'meta-tooling-protocol' mtp init
   ```

4. List currently registered tools:
   ```bash
   uvx --from 'meta-tooling-protocol' mtp list
   ```

5. Ask the user if they want to add any tools (MCP servers, OpenAPI specs, Python modules, or CLI commands). Use `/mtp:add` for each.

6. Verify the MCP server starts correctly:
   ```bash
   uvx --from 'meta-tooling-protocol[mcp]' mtp mcp --transport stdio
   ```
   (Ctrl+C to stop after confirming it starts without errors.)

Report the results to the user and suggest next steps.

## Notes

- If `mtp` is already on PATH (e.g. via `pip install`), you can use `mtp` directly instead of `uvx --from ...`.
- The MCP server requires the `[mcp]` extra for `fastmcp`. The `.mcp.json` already includes this.

"""
Example: start an MCP HTTP server with custom tools, pure Python.
"""

from mtp.core.docgen import namespace, toolset, tool
from mtp.adapters import MCPAdapter


namespace("demo")


@toolset("math")
class MathTools:
    @tool
    def add(self, a: int, b: int) -> int:
        """Add two integers."""
        return a + b


@tool
def echo(value: str) -> str:
    """Echo a string."""
    return value


if __name__ == "__main__":
    MCPAdapter(aggregate=True).serve_http(host="127.0.0.1", port=8765, path="/mcp")

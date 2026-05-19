"""Text toolset example."""

from mtp.core.docgen import toolset, tool


@toolset("text")
class TextTools:
    """String manipulation tools."""

    @tool
    def upper(self, value: str) -> str:
        """Uppercase a string."""
        return value.upper()

    @tool
    def join(self, left: str, right: str, sep: str = " ") -> str:
        """Join two strings with a separator."""
        return f"{left}{sep}{right}"

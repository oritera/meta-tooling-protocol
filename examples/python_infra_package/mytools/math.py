"""Math toolset example."""

from mtp.core.docgen import toolset, tool


@toolset("math")
class MathTools:
    """Simple arithmetic tools."""

    @tool
    def add(self, a: int, b: int) -> int:
        """Add two integers.

        Args:
            a: First value.
            b: Second value.
        """
        return a + b

    @tool
    def multiply(self, a: int, b: int) -> int:
        """Multiply two integers."""
        return a * b

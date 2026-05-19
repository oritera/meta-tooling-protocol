---
name: mtp-developer
description: Guide for creating custom MTP tools using Python decorators (@namespace, @toolset, @tool). Covers how to define, register, and organize tools into namespaces and toolsets. TRIGGER when the user wants to create, extend, or register custom tools for MTP, write Python tool modules, or add new capabilities to their MTP infra.
---

# MTP Developer - Creating Custom Tools

## Overview

Create custom MTP tools using Python decorators. Tools are organized into namespaces and toolsets, registered via `infra.yaml`, and automatically available through `python_exec`.

## Decorators

MTP provides three decorators from `mtp.core.docgen`:

### `@namespace` - Define a Tool Namespace

Call at module level to register the module as a namespace:

```python
from mtp.core.docgen import namespace

namespace("mytools")
```

The namespace groups related toolsets. If omitted, MTP infers it from the module name.

### `@toolset` - Group Related Tools

Apply to a class to create a toolset within a namespace:

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("mytools")

@toolset("math")
class MathTools:
    """Mathematical utility functions."""

    @tool
    def add(self, a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    @tool
    def multiply(self, a: int, b: int) -> int:
        """Multiply two numbers."""
        return a * b
```

### `@tool` - Mark a Function as a Tool

Apply to methods inside a `@toolset` class, or to standalone functions:

```python
@tool
def greet(name: str) -> str:
    """Greet someone by name."""
    return f"Hello, {name}!"
```

With a custom name:

```python
@tool("say_hello")
def greet(name: str) -> str:
    """Greet someone by name."""
    return f"Hello, {name}!"
```

## Registration

After creating your tool file, register it with MTP:

```bash
mtp add python mytools --path ./my_tools.py
```

This adds an entry to `infra.yaml`. The tools become available via:

```python
from mtp.tools import mytools
mytools.math.add(a=1, b=2)
```

## Complete Example

File: `analytics.py`

```python
from mtp.core.docgen import namespace, toolset, tool

namespace("analytics")

@toolset("stats")
class StatsTools:
    """Statistical analysis tools."""

    @tool
    def mean(self, values: list[float]) -> float:
        """Calculate the arithmetic mean."""
        return sum(values) / len(values)

    @tool
    def median(self, values: list[float]) -> float:
        """Calculate the median value."""
        sorted_vals = sorted(values)
        n = len(sorted_vals)
        mid = n // 2
        if n % 2 == 0:
            return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2
        return sorted_vals[mid]
```

Register and use:

```bash
mtp add python analytics --path ./analytics.py
```

```python
from mtp.tools import analytics
analytics.stats.mean(values=[1.0, 2.0, 3.0, 4.0])
# 2.5
```

## Best Practices

1. **Write clear docstrings** - They become the tool's description in `docs()` output
2. **Use type hints** - Parameters and return types are used for schema generation
3. **Keep tools focused** - Each tool should do one thing well
4. **Group logically** - Use toolsets to organize related tools within a namespace
5. **Test standalone first** - Verify your functions work before registering with MTP

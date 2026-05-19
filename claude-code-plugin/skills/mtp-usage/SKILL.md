---
name: mtp-usage
description: Guide for using MTP (Meta Tooling Protocol) to solve problems via python_exec. Covers when to use MTP vs native tools, how to import and chain infra tools, persistent state, progressive discovery, and common patterns. TRIGGER when the user wants to use MTP tools, asks about python_exec, needs to chain multiple tool calls, do data processing, browser automation, file generation, or any multi-step workflow that benefits from a persistent Python runtime. Also trigger when the user is new to MTP and needs guidance on how to approach a task.
---

# MTP Usage Guide

MTP provides `python_exec` — a persistent Python runtime with access to all registered infrastructure tools. One `python_exec` call can replace 5+ separate tool calls. **Batch first, ask later.**

> This skill covers **when** and **how** to use MTP. For custom tool creation, see `mtp-developer`. The auto-generated tool doc (in the MTP system prompt) covers tool signatures and parameters.

## When to Use MTP

| Scenario | Why MTP Wins |
|----------|-------------|
| **Multi-step data pipeline** — read, transform, aggregate, export | One call replaces 5+ tool calls; intermediate data stays in memory |
| **Chaining tool calls** — fetch API → process → act | Sequential logic in one snippet; no round-trip overhead |
| **Stateful workflows** — crawl pages, accumulate, summarize | Variables persist; use `heap_set`/`heap_get` for cross-session state |
| **Complex computation** — math, stats, regex, data wrangling | Full Python stdlib + pip packages |
| **Browser automation** — navigate, fill, extract, screenshot | Playwright via `from mtp.tools import playwright` |
| **File generation** — Excel, CSV, images, PDFs | Python libraries (openpyxl, matplotlib, etc.) |
| **Orchestrating multiple services** — GitHub + DB + API | Import multiple tools, compose in Python |

### Don't Use MTP When

| Scenario | Better Alternative |
|----------|-------------------|
| Reading/editing a single local file | Native Read/Edit tools |
| Simple git operations | Bash `git` commands |
| One-shot API call with no processing | Direct MCP tool call |
| User just wants a text answer | Respond directly |

> **Rule of thumb**: 2+ sequential steps, data transformation, or state across calls → MTP. Single atomic action → native tool.

## python_exec Basics

### Instance Lifecycle (do this first)

Every `python_exec` call requires an `instance_id` — there is no implicit/default instance. Standard pattern: create one instance per session, reuse its id.

```python
iid = new_instance()                                    # → "abc123..."
python_exec(code="x = 42", instance_id=iid)
python_exec(code="x * 2", instance_id=iid)              # → result=84
```

Companion tools: `list_instances()` to inspect, `close_instance(iid)` to dispose.

### Returning Data

Two ways to return data:

- **Last expression** → returned as `result` field (like Jupyter/IPython)
- **`print()`** → captured as `stdout` field

```python
# Last expression → result
x = 42
x * 2  # result=84

# print() → stdout
print("hello")  # stdout="hello\n"

# Both work together
print("step 1 done")
{"answer": 42}  # stdout="step 1 done\n", result={"answer": 42}
```

Output fields: `result` (last expression value), `stdout` (print output), `stderr`, `traceback` (on error).

### Persistent State

Variables survive across calls:

```python
# Call 1
df = pd.read_csv("data.csv")

# Call 2 — df is still in memory
df.describe().to_string()
```

### Shared Heap

Cross-session data sharing:

```python
from mtp.runtime import heap_set, heap_get

heap_set("page", {"url": url, "html": html})  # Store
page = heap_get("page")                        # Retrieve anywhere
```

## Importing Tools

All registered tools: `from mtp.tools import <name>`

```python
# MCP tools
from mtp.tools import github
github.list_repos(owner="anthropics")

# OpenAPI SDKs
from mtp.tools import myapi
help(myapi)

# Python tools
from mtp.tools import mytools
mytools.math.add(a=1, b=2)

# CLI tools
from mtp.tools import gogo
gogo(args=["--version"])
```

## Progressive Discovery

When you don't know what's available, discover in three levels:

```python
# Level 1: Overview
from mtp.core.docgen import docs
docs()                    # All tools
docs('github')            # Specific namespace

# Level 2: List methods
from mtp.tools import github
dir(github)              # ['list_repos', 'create_issue', ...]

# Level 3: Full details
help(github.list_repos)  # Signature, docstring, parameters
```

## Patterns

### Batch and Return

```python
# GOOD: 1 call instead of 3
from mtp.tools import github

repos = github.list_repos(owner="anthropics")
popular = [r["name"] for r in repos if r["stargazers_count"] > 100]
f"Found {len(popular)} popular repos: {', '.join(popular)}"
```

### Stateful Pipeline

```python
# Call 1: Load
import pandas as pd
df = pd.read_csv("data.csv")
f"Loaded {len(df)} rows"

# Call 2: Analyze (df persists)
df.describe().to_string()

# Call 3: Export (df still here)
df.to_excel("output.xlsx", index=False)
"Exported"
```

## Scenario Playbook

- **"Analyze this CSV and make a chart"** → MTP. pandas + matplotlib in 1-2 calls.
- **"Crawl this website"** → MTP. Playwright navigate + extract, store in heap.
- **"Run 3 API calls and combine results"** → MTP. Import tools, call sequentially, merge in Python.
- **"Generate a PDF report"** → MTP. reportlab/fpdf in Python.
- **"Fix the typo on line 42"** → Don't use MTP. Native Edit tool.
- **"Create a GitHub issue"** → MTP if enriching first; direct tool call if simple create.

## vs Auto-Generated Doc

| | Auto-Generated Doc | This Skill |
|-|-------------------|------------|
| **Purpose** | Tool signatures, parameters, return types | When and how to use MTP |
| **Content** | API reference | Patterns, scenarios, decision rules |
| **Updates** | Changes when tools change | Stable strategy guide |

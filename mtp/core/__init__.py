"""
MTP core runtime and doc helpers.

Call python_exec(code=...) to execute Python; if you don't pass `instance_id`
a fresh instance is auto-created and echoed back in `BlockingOutput.instance_id`.
Reuse that id on subsequent calls to keep state. Your session has MEMORY:
- Variables, objects, and imports persist across python_exec calls for the same instance_id.
- The heap (heap["key"]) is shared working memory accessible everywhere.
- The last expression value is automatically returned to the caller.
- Use notebook_path to persist outputs to an .ipynb file.
- Build solutions incrementally: define in one call, use in the next.

How to read this doc (for AI):
- The document has two top-level sections: `mtp` and `infra`.
- `mtp` contains optional runtime tools (toolsets + builtin tools) when enabled.
- `infra` lists registered external tools (cmd/python/mcp/sdk) by infra name.
- Use the tool names exactly as listed in each section.
- For python execution, just call python_exec(code=...) — instance is auto-created. Or create a named one with new_instance(id=..., description=...) and pass instance_id. Use list_instances() to inspect; close_instance(id) to release.
- For infra tools, import from `mtp.tools` and pass arguments via keyword args.
- By default, imports resolve from ~/.mtp/infra.yaml; set MTP_INFRA to use a local infra.yaml.
- Use Instance.use("mtp", toolsets=["builtin"]) to register builtin tools (read, write, edit, job_start, shell, job_emit, etc.).
- Use Instance.use("mtp", toolsets=["runtime"]) to register runtime tools (python_exec, heap_*, etc.).
- Progressive discovery: use `help(tool_name)` to see detailed docs, `dir(tool_name)` to list methods.

new_instance, list_instances, close_instance, and python_exec are the primary external runtime tools exposed by MTP.
All infra tools are executed by running Python code through python_exec.

### new_instance
Create a new runtime instance and return its instance_id. Takes optional `id` (unique; raises on conflict) and `description`.

### list_instances
List currently registered runtime instances with rich info: `[{id, description, busy, job_count, notebook_path}]`.

### close_instance
Close a runtime instance and release any held locks.

### python_exec
Execute Python code and return `{stdout, stderr, instance_id, result, tool_calls, traceback}`.

#### Example

# Zero-ceremony
out = python_exec(code="x = 1\\nx + 1")
# out.instance_id auto-created; reuse it:
python_exec(code="x * 2", instance_id=out.instance_id)
```python
def exec(self, code: 'str', instance_id: 'str | None' = None, notebook_path: 'str | None' = None, timeout: 'float | None' = 120.0) -> 'BlockingOutput'
```

Infra examples (all executed via python_exec; code runs inside python_exec):

Cmd tool (infra type: cmd):
```python
from mtp.tools import gogo

gogo(args=["--version"])
```

MCP tool (infra type: mcp):
```python
from mtp.tools import github

github.list_repos(owner="anthropics")
```

OpenAPI SDK (infra type: openapi):
```python
from mtp.tools import myapi

# Use help() / dir() to explore generated SDK modules and functions.
help(myapi)
```

Python tools (infra type: python):
```python
from mtp.tools import mytools

mytools.math.add(a=1, b=2)
```

Progressive discovery (explore tools dynamically):
```python
from mtp.tools import github

# Discover available methods
help(github)              # View tool documentation
dir(github)               # List available methods

# Use discovered method
github.list_repos(owner="anthropics")
```

Examples:
    from mtp.runtime import Instance

    inst = Instance()
    out = inst.exec(code="x = 1\nx + 1")
    print(out.result)  # 2

    # Explicit runtime ids for remote execution
    instance_id = new_instance()

    # Shared heap helpers
    from mtp.runtime import heap_set, heap_get
    heap_set("job", {"status": "ok"})
    heap_get("job")
"""

from __future__ import annotations

import os
from pathlib import Path

from mtp.infra.registry import (
    DocModel,
    iter_infra_namespaces,
    Registry,
)
from mtp.infra import registry as _doc_registry
from mtp.infra.models import MTP_ROOT, load_infra
from .docgen import (
    DocGenerator,
    combined_docs,
    doc,
    gendoc,
    render_sections,
    register_generator,
    get_generator,
    list_generators,
    list_namespaces,
    list_toolsets,
    list_tools,
    docs,
    namespace,
    tool,
    toolset,
)

__all__ = [
    "Registry",
    "doc",
    "gendoc",
    "render_sections",
    "list_namespaces",
    "list_toolsets",
    "list_tools",
    "docs",
    "DocGenerator",
    "register_generator",
    "get_generator",
    "list_generators",
    "namespace",
    "tool",
    "toolset",
    "mcp_api_doc",
    "mtp_doc",
    "runtime_doc",
    "infra_doc",
    "exec_doc",
    "register_runtime_tools",
    "register_builtin_tools",
]


def mcp_api_doc() -> str:
    return (
        "Lifecycle: `python_exec(code, instance_id=None)` auto-creates an instance "
        "when `instance_id` is omitted; its id is echoed back on "
        "`BlockingOutput.instance_id` — reuse that id on subsequent calls to keep "
        "in-memory state. For named/parallel lanes call `new_instance(id=..., "
        "description=...)` explicitly; inspect via `list_instances()` (returns "
        "rich info), dispose via `close_instance(id)`. Variables and imports "
        "survive across calls for the same instance."
    )


def mtp_doc() -> str:
    return (__doc__ or "").strip()


_ns = _doc_registry.get_namespace("mtp")
if _ns:
    _ns.docmodel = DocModel.from_docstring(__doc__ or "", "mtp")


def runtime_doc() -> str:
    ns = _doc_registry.get_namespace("mtp")
    if not ns or "runtime" not in ns.toolsets:
        return ""
    raw = docs(namespace="mtp", toolset="runtime", generator="manual").strip()
    lines = raw.splitlines()
    if lines and lines[0].startswith("# "):
        return "\n".join(lines[1:]).lstrip()
    return raw


def infra_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra_path: Path | None = None,
    registry: Registry | None = None,
) -> str:
    # When an explicit registry is provided, the caller owns the tool set —
    # do NOT load the global ~/.mtp/infra.yaml which would pollute it.
    if registry is not None:
        infra_mgr = load_infra(infra_path) if infra_path else None
    else:
        infra_mgr = load_infra(infra_path if infra_path else None)
    resolved = registry or _doc_registry

    if namespace is not None:
        return doc(
            namespace=namespace,
            toolset=toolset,
            tool=tool,
            infra=infra_mgr,
            registry_override=resolved,
        )

    content = combined_docs(
        infra=infra_mgr,
        tool=tool or toolset,
        registry_override=resolved,
    )
    marker = content.find("# infra")
    if marker == -1:
        if any([toolset, tool]):
            return "No matching infra tools found."
        return "No infra tools registered. Run `mtp add <name>` to register tools."
    return content[marker:].strip()


def exec_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    registry: Registry | None = None,
) -> str:
    sections: list[tuple[str, str]] = [
        ("MCP/API", mcp_api_doc()),
        ("Tools", infra_doc(namespace, toolset, tool, registry=registry)),
        ("MTP", mtp_doc()),
        ("Runtime", runtime_doc()),
    ]
    return render_sections(sections)


def register_runtime_tools() -> None:
    from mtp.runtime import register_runtime_tools as _register

    _register()


def register_builtin_tools() -> None:
    from mtp.tools.builtins import register_builtin_tools as _register

    _register()

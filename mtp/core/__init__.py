"""
MTP core runtime and doc helpers.

Create a runtime with new_instance(), then use python_exec(instance_id=...) against that explicit instance. Your session has MEMORY:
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
- For python execution, first call new_instance(), then call mtp.runtime.python_exec (MCP) or POST /mtp/python_exec (API) with that instance_id.
- For infra tools, import from `mtp.tools` and pass arguments via keyword args.
- By default, imports resolve from ~/.mtp/infra.yaml; set MTP_INFRA to use a local infra.yaml.
- Use Instance.use("mtp", toolsets=["builtin"]) to register builtin tools (read, write, edit, shell, etc.).
- Use Instance.use("mtp", toolsets=["runtime"]) to register runtime tools (python_exec, heap_*, etc.).
- Progressive discovery: use `help(tool_name)` to see detailed docs, `dir(tool_name)` to list methods.

new_instance and python_exec are the primary external runtime tools exposed by MTP.
All infra tools are executed by running Python code through python_exec.

### new_instance
Create a new runtime instance and return its instance_id.

### python_exec
Execute Python code and return stdout/stderr/result.

#### Example

instance_id = new_instance()
code = "x = 1\nx + 1"
```python
def exec(self, code: 'str', instance_id: 'str', notebook_path: 'Optional[str]' = None) -> 'BlockingOutput'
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
    registry as _doc_registry,
    Registry,
)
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
    return "Create a runtime with `new_instance`, then execute Python in that persistent stateful runtime via `python_exec(instance_id=...)`. Variables and imports survive across calls for the same instance."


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

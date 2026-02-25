"""
MTP core runtime and doc helpers.

Use Instance.exec to run Python in a persistent context. Assign the final value
to `result` to return structured data. The context persists per instance.
Use notebook_path to persist outputs to an .ipynb file.

How to read this doc (for AI):
- The document has two top-level sections: `mtp` and `infra`.
- `mtp` contains optional runtime tools (toolsets + builtin tools) when enabled.
- `infra` lists registered external tools (cmd/python/mcp/sdk) by infra name.
- Use the tool names exactly as listed in each section.
- For python execution, call mtp.runtime.python_exec (MCP) or POST /mtp/python_exec (API).
- For infra tools, import from `mtp.tools` and pass arguments via keyword args.
- By default, imports resolve from ~/.mtp/infra.yaml; set MTP_INFRA to use a local infra.yaml.
- Set MTP_REGISTER_RUNTIME_TOOLS=1 to register mtp.runtime tools.
- Progressive discovery: use `help(tool_name)` to see detailed docs, `dir(tool_name)` to list methods.

python_exec is the only external tool exposed by MTP.
All infra tools are executed by running Python code through python_exec.

### python_exec
Execute Python code and return stdout/stderr/result.

#### Example

code = "x = 1\nresult = x + 1"
```python
def exec(self, code: 'str', notebook_path: 'Optional[str]' = None) -> 'BlockingOutput'
```

Infra examples (all executed via python_exec; code runs inside python_exec):

Cmd tool (infra type: cmd):
```python
from mtp.tools import gogo

result = gogo(args=["--version"])
```

MCP tool (infra type: mcp):
```python
from mtp.tools import github

result = github.list_repos(owner="anthropics")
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

result = mytools.math.add(a=1, b=2)
```

Progressive discovery (explore tools dynamically):
```python
from mtp.tools import github

# Discover available methods
help(github)              # View tool documentation
dir(github)               # List available methods

# Use discovered method
result = github.list_repos(owner="anthropics")
```

Examples:
    from mtp.runtime import Instance

    inst = Instance()
    out = inst.exec(code="x = 1\nresult = x + 1")
    print(out.result)

    # Persistent context across calls
    inst.exec(code="counter = 1")
    out = inst.exec(code="counter += 1\nresult = counter")
    print(out.result)

    # Shared heap helpers
    from mtp.runtime import heap_set, heap_get
    heap_set("job", {"status": "ok"})
    result = heap_get("job")
"""

from __future__ import annotations

import os
from pathlib import Path

from .docgen import DocModel as _DocModel, registry as _doc_registry
from .docgen import (
    DocModel,
    NamespaceModel,
    Registry,
    ToolModel,
    ToolsetModel,
    DocGenerator,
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
from mtp.infra.registry import MTP_ROOT, load_infra

__all__ = [
    "DocModel",
    "NamespaceModel",
    "Registry",
    "ToolModel",
    "ToolsetModel",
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
    return "Execute Python code in a persistent runtime. Use `from mtp.tools import <tool>` to access registered tools."


def mtp_doc() -> str:
    return (__doc__ or "").strip()


_ns = _doc_registry.get_namespace("mtp")
if _ns:
    _ns.docmodel = _DocModel.from_docstring(__doc__ or "", "mtp")


def _strip_first_heading(doc: str) -> str:
    lines = doc.splitlines()
    if lines and lines[0].startswith("# "):
        return "\n".join(lines[1:]).lstrip()
    return doc


def runtime_doc() -> str:
    ns = _doc_registry.get_namespace("mtp")
    if not ns or "runtime" not in ns.toolsets:
        return ""
    return _strip_first_heading(docs(namespace="mtp", toolset="runtime", generator="manual").strip())


def infra_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra_path: Path | None = None,
    registry: Registry | None = None,
) -> str:
    from mtp.infra.registry import load_infra as _load_infra_yaml

    infra_mgr = _load_infra_yaml(infra_path if infra_path else None)
    sections: list[str] = []

    def _match(ns: str, ts: str | None, t: str) -> bool:
        if namespace and ns != namespace:
            return False
        if toolset is not None and ts != toolset:
            return False
        if tool is not None and t != tool:
            return False
        return True

    resolved = registry or _doc_registry

    # Generate SDK documentation (with filtering)
    sdk_list = list(infra_mgr.sdks) + [e for e in resolved.sdk_entries() if e.name not in {s.name for s in infra_mgr.sdks}]
    if sdk_list and not any([namespace, toolset, tool]):
        import sys as _sys
        _sys.path.insert(0, str(MTP_ROOT / "sdks"))
        sdk_doc = gendoc(infra_mgr).strip()
        if sdk_doc:
            sections.append(sdk_doc)

    # Generate cmd tool documentation
    if infra_mgr.cmd:
        cmd_docs = []
        for entry in infra_mgr.cmd:
            for tool_entry in entry.tools:
                if not any([namespace, toolset, tool]) or _match(entry.name, None, tool_entry.name):
                    desc = tool_entry.description or f"Command-line tool: {tool_entry.command}"

                    call = (
                        f"result = {entry.name}(args=[...])"
                        if tool_entry.name == entry.name
                        else f"result = {entry.name}.{tool_entry.name}(args=[...])"
                    )
                    cmd_docs.append(
                        "\n".join(
                            [
                                f"## {entry.name}",
                                f"### {tool_entry.name}",
                                desc,
                                "```python",
                                f"from mtp.tools import {entry.name}",
                                call,
                                "```",
                            ]
                        )
                    )
        if cmd_docs:
            sections.append("# Cmd Tools\n\n" + "\n\n".join(cmd_docs))

    # Generate MCP tool documentation
    mcp_list = list(infra_mgr.mcps) + [e for e in resolved.mcp_entries() if e.name not in {m.name for m in infra_mgr.mcps}]
    if mcp_list:
        mcp_docs = []
        for entry in mcp_list:
            if not any([namespace, toolset, tool]) or _match(entry.name, None, entry.name):
                desc = entry.description or f"MCP server: {entry.name}"
                mcp_docs.append(
                    f"## {entry.name}\n{desc}\n```python\nfrom mtp.tools import {entry.name}\nresult = {entry.name}.tool_name(arg=value)\n```"
                )
        if mcp_docs:
            sections.append("# MCP Tools\n\n" + "\n\n".join(mcp_docs))

    # Generate manual/registry tool documentation
    manual_docs_str = docs(
        namespace=namespace,
        toolset=toolset,
        tool=tool,
        generator="manual",
        registry_override=resolved,
    ).strip()
    if manual_docs_str:
        sections.append(manual_docs_str)

    if not sections:
        if any([namespace, toolset, tool]):
            return "No matching infra tools found."
        return "No infra tools registered. Run `mtp add <name>` to register tools."

    return "\n\n".join(sections)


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


def _runtime_tools_enabled() -> bool:
    value = os.getenv("MTP_REGISTER_RUNTIME_TOOLS", "0").strip().lower()
    return value not in {"0", "false", "no", "off"}


def register_builtin_tools() -> None:
    from mtp.tools.builtins import register_builtin_tools as _register

    _register()


def _builtin_tools_enabled() -> bool:
    value = os.getenv("MTP_REGISTER_BUILTIN_TOOLS", "0").strip().lower()
    return value not in {"0", "false", "no", "off"}


if _runtime_tools_enabled():
    register_runtime_tools()

if _builtin_tools_enabled():
    register_builtin_tools()

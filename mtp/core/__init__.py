"""
MTP core runtime and doc helpers.

Use Instance.exec to run Python in a persistent context. Assign the final value
to `result` to return structured data. The context persists per instance.
When using API/MCP exec, reuse the same instance_id to share state across calls.
Use notebook_path to persist outputs to an .ipynb file.

Examples:
    from mtp.core import Instance

    inst = Instance()
    out = inst.exec(code="x = 1\\nresult = x + 1")
    print(out.result)

    # Persistent context across calls
    inst.exec(code="counter = 1")
    out = inst.exec(code="counter += 1\\nresult = counter")
    print(out.result)

    # Shared heap helpers
    from mtp.core import heap_set, heap_get
    heap_set("job", {"status": "ok"})
    result = heap_get("job")
"""

from .io import (
    BlockingInput,
    BlockingOutput,
    InstanceStatus,
    Traceback,
    TracebackFrame,
)
from .runtime import (
    Instance,
    get_instance,
    set_instance,
    clear_instance,
    ensure_instance,
    new_instance,
    close_instance,
    get_global_heap,
    heap_get,
    heap_set,
    heap_delete,
    heap_keys,
    heap_clear,
    heap_release,
    heap_lock,
    heap_try_lock,
)
from .registry import (
    InfraConfig,
    SdkEntry,
    McpEntry,
    PythonEntry,
    CmdEntry,
    InfraRegistry,
    mtp_root,
    load_registry,
    save_registry,
    registry_path_default,
)
from .docgen import (
    DocModel,
    NamespaceModel,
    Registry,
    ToolModel,
    ToolsetModel,
    DocGenerator,
    help_doc,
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
from .python_tools import load_tools
from . import infra as infra
from .venv import (
    venv_root,
    venv_python,
    ensure_venv,
    install_packages,
)

__all__ = [
    "BlockingInput",
    "BlockingOutput",
    "InstanceStatus",
    "Traceback",
    "TracebackFrame",
    "Instance",
    "get_instance",
    "set_instance",
    "clear_instance",
    "ensure_instance",
    "new_instance",
    "close_instance",
    "get_global_heap",
    "heap_get",
    "heap_set",
    "heap_delete",
    "heap_keys",
    "heap_clear",
    "heap_release",
    "heap_lock",
    "heap_try_lock",
    "InfraRegistry",
    "InfraConfig",
    "SdkEntry",
    "McpEntry",
    "PythonEntry",
    "CmdEntry",
    "mtp_root",
    "load_registry",
    "save_registry",
    "registry_path_default",
    "DocModel",
    "NamespaceModel",
    "Registry",
    "ToolModel",
    "ToolsetModel",
    "help_doc",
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
    "load_tools",
    "infra",
    "venv_root",
    "venv_python",
    "ensure_venv",
    "install_packages",
    "mcp_api_doc",
    "mtp_doc",
    "runtime_doc",
    "infra_doc",
    "exec_doc",
]


def mcp_api_doc() -> str:
    return "\n".join(
        [
            "Run Python in the shared runtime and return stdout/stderr/result.",
            "",
            "- `code`: Python source to execute.",
            "- `notebook_path` (optional): persist outputs to an .ipynb file.",
            "- `instance_id` (optional): select a runtime instance (default: `default`).",
            "",
            "Example:",
            "",
            "```json",
            "{\"code\": \"x = 1\\nresult = x + 1\", \"instance_id\": \"default\"}",
            "```",
        ]
    )


def mtp_doc() -> str:
    return (__doc__ or "").strip()


def _strip_first_heading(doc: str) -> str:
    lines = doc.splitlines()
    if lines and lines[0].startswith("# "):
        return "\n".join(lines[1:]).lstrip()
    return doc


def runtime_doc() -> str:
    return _strip_first_heading(docs(namespace="mtp", toolset="runtime", generator="manual").strip())


def infra_doc() -> str:
    registry = load_registry()
    if not registry.sdks:
        if registry.mcps:
            return "No OpenAPI SDKs registered. Run `mtp add --openapi` or use `mtp doc mcp` for MCP docs."
        return "No infra namespaces registered. Run `mtp add --openapi` or `mtp add <name>` first."
    import sys as _sys
    _sys.path.insert(0, str(mtp_root() / "sdks"))
    return gendoc(registry).strip() or "No infra namespaces registered. Run `mtp add --openapi` first."


def exec_doc() -> str:
    return render_sections(
        [
            ("MCP/API", mcp_api_doc()),
            ("MTP", mtp_doc()),
            ("Runtime", runtime_doc()),
            ("Infra", infra_doc()),
        ]
    )

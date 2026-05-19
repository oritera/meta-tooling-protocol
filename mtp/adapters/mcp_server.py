"""MCP server adapter for MTP."""

from __future__ import annotations

import inspect
from functools import wraps
from pathlib import Path
from typing import TypeAlias

from mtp.infra.registry import DocModel, ToolModel, iter_infra_namespaces
from mtp.core.docgen import RegisteredTool, iter_registered_tools
from mtp.core.mcp_client import call_tool, list_tools_sync
from mtp.core.session_manager import SessionManager
from mtp.infra import get_registry
from mtp.infra.models import InfraManager, McpInfra, load_infra
from mtp.infra.registry import Registry
from mtp.runtime import (
    BlockingInput,
    BlockingOutput,
    Instance,
    InstanceInfo,
    close_instance as close_runtime_instance,
    get_registered_instance,
    get_instance,
    list_registered_instances,
    list_registered_instance_info,
    register_instance,
    reset_instance,
    set_instance,
)
from mtp.runtime.runtime import ToolCallSpec, run_async_tool_call
from mtp.core.utils import exec_blocking_with_instance
from mtp.core.loader import load_all
from .help import tool_descriptions

__all__ = ["MCPAdapter"]

JsonObject: TypeAlias = dict[str, object]


class MCPAdapter:
    """Expose MTP as MCP stdio or HTTP servers."""

    def __init__(
        self,
        instance: Instance | None = None,
        *,
        name: str = "mtp",
        aggregate: bool = False,
        namespace: str | None = None,
        toolset: str | None = None,
        tool: str | None = None,
        infra_path: Path | None = None,
        registry: Registry | None = None,
    ) -> None:
        self._context_instance = instance or Instance()
        self._seed_instance = instance
        self._name = name
        self._aggregate = aggregate
        self._namespace = namespace
        self._toolset = toolset
        self._tool = tool
        self._infra_path = infra_path
        if registry is not None:
            resolved_infra = InfraManager()
            self._registry = registry
        elif infra_path is not None:
            resolved_infra = load_infra(infra_path)
            built_registry = Registry()
            load_all(resolved_infra, registry=built_registry, base=infra_path.parent)
            self._registry = built_registry
        else:
            resolved_infra = InfraManager()
            self._registry = get_registry()
        self._session_manager = SessionManager(
            infra_path=infra_path or (Path.cwd() / "infra.yaml"),
            infra=resolved_infra,
            registry=self._registry,
        )

    def server_http(self, *, path: str = ""):
        fastmcp = self._resolve_fastmcp()
        try:
            server = fastmcp(self._name)
        except TypeError:
            server = fastmcp()
        self._register_tools(server)
        return server

    def server_stdio(self, *, path: str = ""):
        fastmcp = self._resolve_fastmcp()
        try:
            server = fastmcp(self._name)
        except TypeError:
            server = fastmcp()
        self._register_tools(server)
        return server

    def serve(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8000,
        path: str = "",
    ) -> None:
        self.serve_http(host=host, port=port, path=path)

    def serve_http(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8000,
        path: str = "",
    ) -> None:
        server = self.server_http(path=path)
        try:
            server.run(transport="http", host=host, port=port, path=path)
        except TypeError:
            server.run(host=host, port=port)
        except AttributeError as exc:
            raise RuntimeError("MCP server does not support run()") from exc

    def serve_stdio(self) -> None:
        server = self.server_stdio()
        try:
            server.run()
        except TypeError:
            server.run(transport="stdio")
        except AttributeError as exc:
            raise RuntimeError("MCP server does not support run()") from exc

    def _create_instance(
        self,
        *,
        notebook_path: str | None = None,
        use_active_context: bool = True,
    ) -> Instance:
        active_instance = get_instance() if use_active_context else None
        if active_instance is not None:
            if notebook_path:
                active_instance.set_notebook_path(notebook_path)
            return active_instance

        instance = self._seed_instance
        self._seed_instance = None
        if instance is None:
            instance = Instance(notebook_path=notebook_path)
        elif notebook_path:
            instance.set_notebook_path(notebook_path)
        for ns_name in self._registry.list_namespaces():
            try:
                instance.use(ns_name)
            except Exception:
                pass
        return instance

    @staticmethod
    def _apply_context_tool_surface(instance: Instance, context_instance: Instance) -> Instance:
        stale_names = set(instance.builtins) | set(context_instance.builtins)
        for name in stale_names:
            instance._user_ns.pop(name, None)
        instance.builtins = dict(context_instance.builtins)
        instance.exec_hook = context_instance.exec_hook
        instance.set_exec_cwd_override(context_instance._exec_cwd_override)
        return instance

    def _register_tools(self, server) -> None:
        try:
            tool = server.tool
        except AttributeError as exc:
            raise RuntimeError("FastMCP server does not support tool registration") from exc
        descriptions = tool_descriptions(registry=self._registry)
        registered: set[str] = set()

        async def new_instance(
            id: str | None = None,
            description: str = "",
            notebook_path: str | None = None,
        ) -> str:
            instance = self._create_instance(
                notebook_path=notebook_path,
                use_active_context=False,
            )
            return register_instance(
                instance, instance_id=id, description=description,
            )

        async def close_instance(instance_id: str) -> bool:
            return close_runtime_instance(instance_id)

        async def list_instances() -> list[InstanceInfo]:
            return list_registered_instance_info()

        async def python_exec(
            code: str,
            instance_id: str | None = None,
            notebook_path: str | None = None,
            timeout: float | None = 120.0,
        ) -> BlockingOutput:
            if instance_id is None:
                instance = self._create_instance(notebook_path=notebook_path)
                instance_id = register_instance(instance)
            else:
                try:
                    instance = get_registered_instance(instance_id)
                except KeyError:
                    known = list_registered_instances()
                    raise RuntimeError(
                        f"Runtime instance '{instance_id}' not found. "
                        f"Omit instance_id to auto-create one, or inspect existing "
                        f"ones with list_instances(). "
                        f"Currently registered: {known or '(none)'}"
                    ) from None
                context_instance = get_instance()
                if context_instance is not None and context_instance is not instance:
                    instance = self._apply_context_tool_surface(instance, context_instance)
            request = BlockingInput(code=code, notebook_path=notebook_path, instance_id=instance_id)
            return await exec_blocking_with_instance(
                request, instance, set_notebook=True, timeout=timeout,
            )

        tool(name="new_instance", description=descriptions["new_instance"])(new_instance)
        registered.add("new_instance")
        tool(name="close_instance", description=descriptions["close_instance"])(close_instance)
        registered.add("close_instance")
        tool(name="list_instances", description=descriptions["list_instances"])(list_instances)
        registered.add("list_instances")
        tool(name="python_exec", description=descriptions["python_exec"])(python_exec)
        registered.add("python_exec")
        if self._aggregate:
            self._register_aggregate_tools(server, registered)

    @staticmethod
    def _qualified_tool_name(namespace: str, toolset: str | None, name: str) -> str:
        if toolset:
            return f"{namespace}.{toolset}.{name}"
        return f"{namespace}.{name}"

    def _bind_instance_context(self, func):
        if inspect.iscoroutinefunction(func):
            @wraps(func)
            async def _async(*args: object, **kwargs: object) -> object:
                token = set_instance(self._context_instance)
                try:
                    return await func(*args, **kwargs)
                finally:
                    reset_instance(token)

            return _async

        @wraps(func)
        def _sync(*args: object, **kwargs: object) -> object:
            token = set_instance(self._context_instance)
            try:
                return func(*args, **kwargs)
            finally:
                reset_instance(token)

        return _sync

    def _registry_tool_model(
        self,
        namespace: str,
        toolset: str | None,
        name: str,
    ) -> ToolModel:
        namespace_model = self._registry.get_namespace(namespace)
        if namespace_model is None:
            raise RuntimeError(f"Namespace '{namespace}' not found in registry")
        if toolset is None:
            tool_model = namespace_model.tools.get(name)
        else:
            toolset_model = namespace_model.toolsets.get(toolset)
            tool_model = toolset_model.tools.get(name) if toolset_model is not None else None
        if tool_model is None:
            qualified_name = self._qualified_tool_name(namespace, toolset, name)
            raise RuntimeError(f"Tool '{qualified_name}' not found in registry")
        return tool_model

    def _namespace_infra_type(self, namespace: str) -> str:
        namespace_model = self._registry.get_namespace(namespace)
        if namespace_model is None or namespace_model.infra_type is None:
            return ""
        return namespace_model.infra_type

    def _register_aggregate_tools(self, server, registered: set[str]) -> None:
        tool = server.tool
        toolset_instances: dict[type, object] = {}

        # First pass: collect all entries and detect bare-name collisions.
        entries: list[RegisteredTool] = []
        bare_name_count: dict[str, int] = {}
        for entry in iter_registered_tools(registry_override=self._registry):
            if not self._match(entry.namespace, entry.toolset, entry.name):
                continue
            entries.append(entry)
            bare_name_count[entry.name] = bare_name_count.get(entry.name, 0) + 1

        for entry in entries:
            tool_name = self._qualified_tool_name(entry.namespace, entry.toolset, entry.name)
            if tool_name in registered:
                continue
            func = entry.func
            if entry.toolset and entry.toolset_obj is not None:
                instance = toolset_instances.get(entry.toolset_obj)
                if instance is None:
                    try:
                        instance = entry.toolset_obj()
                    except Exception as exc:
                        raise RuntimeError(
                            f"Failed to instantiate toolset {entry.namespace}.{entry.toolset}: {exc}"
                        ) from exc
                    toolset_instances[entry.toolset_obj] = instance
                func = entry.func.__get__(instance, entry.toolset_obj)
            tool_model = self._registry_tool_model(entry.namespace, entry.toolset, entry.name)
            wrapped = tool_model.wrap_callable(
                func,
                infra_type=self._namespace_infra_type(entry.namespace),
            )
            description = entry.docmodel.description
            bound = self._bind_instance_context(wrapped)
            tool(name=tool_name, description=description)(bound)
            registered.add(tool_name)

            # Also register bare tool name when it is unique across namespaces.
            bare = entry.name
            if bare != tool_name and bare not in registered and bare_name_count.get(bare, 0) <= 1:
                tool(name=bare, description=description)(bound)
                registered.add(bare)

        self._register_mcp_tools(server, registered)

    def _match(self, namespace: str, toolset: str | None, name: str) -> bool:
        if self._namespace and namespace != self._namespace:
            return False
        if self._toolset is not None and toolset != self._toolset:
            return False
        if self._tool is not None and name != self._tool:
            return False
        return True

    def _register_mcp_tools(self, server, registered: set[str]) -> None:
        tool = server.tool
        try:
            from fastmcp import Context as FastMCPContext
        except ImportError:
            FastMCPContext = object

        mcp_entries: list[McpInfra] = []
        for namespace_model in iter_infra_namespaces(self._registry, infra_types={"mcp"}):
            entry = namespace_model.infra_entry
            if not isinstance(entry, McpInfra):
                continue
            mcp_entries.append(entry)

        for entry in mcp_entries:
            try:
                tools = list_tools_sync(entry)
            except Exception as exc:
                raise RuntimeError(f"Failed to load MCP tools for {entry.name}: {exc}") from exc
            for tool_info in tools:
                if not tool_info.name:
                    continue
                if not self._match(entry.name, None, tool_info.name):
                    continue
                tool_name = self._qualified_tool_name(entry.name, None, tool_info.name)
                if tool_name in registered:
                    continue

                async def run(
                    _entry=entry,
                    _tool=tool_info.name,
                    ctx: FastMCPContext | None = None,
                    **kwargs: object,
                ) -> object:
                    async def _invoke(**inner_kwargs: object) -> object:
                        if ctx is not None:
                            session_context = self._session_manager.get_or_create(ctx.session_id)
                            await session_context.bind_server_session(ctx.session)
                            return await session_context.call_mcp_tool(
                                _entry.name,
                                _entry,
                                _tool,
                                inner_kwargs,
                            )
                        return await call_tool(_entry, _tool, inner_kwargs)

                    return await run_async_tool_call(
                        ToolCallSpec.from_parts(
                            namespace=_entry.name,
                            tool_name=_tool,
                            infra_type="mcp",
                        ),
                        _invoke,
                        (),
                        kwargs,
                        is_async=True,
                    )

                desc = tool_info.description or f"MCP proxy: {entry.name}.{tool_info.name}"
                sig, annotations = self._proxy_signature(tool_info.input_schema)
                wrapped_run = self._bind_instance_context(run)
                wrapped_run.__signature__ = sig
                wrapped_run.__annotations__ = annotations
                docmodel = DocModel(description=desc, signature=f"def {tool_info.name}{sig}")
                wrapped_run.__docmodel__ = docmodel

                tool(name=tool_name, description=desc)(wrapped_run)
                registered.add(tool_name)

    @staticmethod
    def _proxy_signature(schema: JsonObject | None) -> tuple[inspect.Signature, dict[str, object]]:
        if not schema or schema.get("type") != "object":
            return inspect.Signature(), {}
        props = schema.get("properties") or {}
        if not isinstance(props, dict):
            return inspect.Signature(), {}
        required = set(schema.get("required") or [])
        params: list[inspect.Parameter] = []
        annotations: dict[str, object] = {}
        for name in props.keys():
            default = inspect.Parameter.empty if name in required else None
            params.append(
                inspect.Parameter(
                    name,
                    kind=inspect.Parameter.KEYWORD_ONLY,
                    default=default,
                    annotation=object,
                )
            )
            annotations[name] = object
        return inspect.Signature(params), annotations

    @staticmethod
    def _resolve_fastmcp():
        try:
            from fastmcp import FastMCP  # type: ignore
            return FastMCP
        except ImportError:
            try:
                from mcp.server.fastapi import FastMCP  # type: ignore
                return FastMCP
            except ImportError as exc:
                raise ImportError("fastmcp is required for MCPAdapter") from exc

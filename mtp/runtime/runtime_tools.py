"""
Runtime toolset registration for MTP.

Import this module to register mtp.runtime tools for docs and in-process use.
"""

from __future__ import annotations

from mtp.core.docgen import namespace, tool, toolset
from mtp.infra import get_registry
from .io import BlockingOutput, InstanceInfo
from .runtime import (
    ensure_instance,
    heap_get,
    heap_set,
    heap_delete,
    heap_keys,
    heap_clear,
    heap_release,
    heap_lock,
    heap_try_lock,
    get_registered_instance,
    list_registered_instances,
    list_registered_instance_info,
    register_instance,
    close_instance,
    get_global_heap,
    Instance,
)
from mtp.core.utils import exec_code


namespace("mtp")


@toolset("runtime")
class RuntimeTools:
    """Runtime helpers exposed for docs and in-process use."""

    @tool(name="python_exec")
    async def exec(
        self,
        code: str,
        timeout: float | None = 120.0,
        notebook_path: str | None = None,
        instance_id: str | None = None,
    ) -> BlockingOutput:
        """Execute Python code in a persistent IPython session and return stdout/stderr/result.

        Variables persist across calls — define helpers in one call, use them later.
        Use print() for debug output. Assign to ``result`` to return data.
        Background work uses job_start(...) — see the Job subsystem.

        `timeout` is a wall-clock budget in seconds (default 120). If the cell
        exceeds it, this call returns with a TimeoutError traceback; the cell
        thread is abandoned. For long-running commands use shell_start() +
        shell_read() instead.

        Built-in functions available inside python_exec:
        - reasoning(prompt: str) — invoke a sub-reasoning LLM call, returns result string.
        - recall() — retrieve past execution records from previous runs as reference.
          recall(node_id="x") to filter, recall(limit=5) to limit count.
          Recalled records are reference only — re-verify before treating as current facts.

        Examples:
            code = "x = 1\\nresult = x + 1"
        """
        active_instance = get_registered_instance(instance_id) if instance_id else ensure_instance()
        return await exec_code(
            code=code,
            instance=active_instance,
            notebook_path=notebook_path,
            use_context=False,
            set_notebook=True,
            timeout=timeout,
        )

    @tool()
    def heap_get(self, key: str, default: object = None, lock: bool = False) -> object:
        """Get a value from the shared heap. The heap is persistent state shared across all nodes.

        Small data (< 2 KB) can be stored directly. For large results, persist via
        tools and store only a reference key in the heap.
        Use lock=True to acquire a per-key lock for concurrent access.

        Examples:
            result = heap_get("counter", 0)
        """
        return heap_get(key, default=default, lock=lock)

    @tool()
    def heap_set(self, key: str, value: object, description: str = "") -> object:
        """Set a value in the shared heap. The heap is persistent state shared across all nodes.

        Provide a short description so other nodes understand the value's purpose.
        Small data (< 2 KB) can be stored directly. For large results, persist via
        tools and store only a reference key in the heap.

        Examples:
            result = heap_set("target_url", "https://example.com", "Target URL for scanning")
        """
        return heap_set(key, value, description=description)

    @tool()
    def heap_delete(self, key: str) -> bool:
        """Delete a heap value by key. Returns True if deleted.

        Examples:
            result = heap_delete("counter")
        """
        return heap_delete(key)

    @tool()
    def heap_keys(self) -> list[str]:
        """List heap keys.

        Examples:
            result = heap_keys()
        """
        return heap_keys()

    @tool()
    def heap_clear(self) -> None:
        """Clear all heap keys.

        Examples:
            heap_clear()
        """
        return heap_clear()

    @tool()
    def heap_lock(self, key: str) -> None:
        """Acquire a per-key heap lock (blocking).

        Examples:
            heap_lock("job")
        """
        return heap_lock(key)

    @tool()
    def heap_try_lock(self, key: str) -> bool:
        """Try to acquire a per-key heap lock without blocking. Returns True on success.

        Examples:
            result = heap_try_lock("job")
        """
        return heap_try_lock(key)

    @tool()
    def heap_release(self, key: str) -> bool:
        """Release a per-key heap lock. Returns True on success.

        Examples:
            result = heap_release("job")
        """
        return heap_release(key)

    @tool()
    def new_instance(
        self,
        id: str | None = None,
        description: str = "",
        notebook_path: str | None = None,
    ) -> str:
        """Create a new runtime instance and return its instance id.

        Args:
            id: Optional explicit id (e.g. "alpha", "build-runner"). Must be
                unique; raises InstanceIdConflictError if the id is already
                in use. When omitted, a uuid4 hex is generated.
            description: Free-form note about the instance's purpose; shown
                by list_instances() to help tell parallel instances apart.
            notebook_path: Optional .ipynb file to persist cell outputs.

        Examples:
            iid = new_instance()
            iid = new_instance(id="alpha", description="exploration lane")
        """
        registry = get_registry()
        instance = Instance(notebook_path=notebook_path)
        for ns_name in registry.list_namespaces():
            try:
                instance.use(ns_name)
            except Exception:
                pass
        return register_instance(
            instance, instance_id=id, description=description, bind=True,
        )

    @tool()
    def close_instance(self, instance_id: str | None = None) -> bool:
        """Close a runtime instance and release any held locks.

        Examples:
            close_instance()
        """
        return close_instance(instance_id)

    @tool()
    def list_instances(self) -> list[InstanceInfo]:
        """List currently registered runtime instances with descriptive metadata.

        Each entry has ``id``, ``description``, ``busy`` (True while a cell is
        running), ``job_count`` (live background jobs), and ``notebook_path``.

        Examples:
            for info in list_instances():
                print(info.id, info.description, info.busy)
        """
        return list_registered_instance_info()

    @tool()
    def get_global_heap(self) -> dict[str, object]:
        """Get the global heap object.

        Examples:
            result = get_global_heap()
        """
        return get_global_heap()

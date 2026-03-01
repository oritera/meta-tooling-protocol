"""
Runtime toolset registration for MTP.

Import this module to register mtp.runtime tools for docs and in-process use.
"""

from __future__ import annotations

from typing import Any, Optional

from mtp.core.docgen import namespace, tool, toolset
from .io import BlockingOutput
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
    get_instance,
    new_instance,
    close_instance,
    get_global_heap,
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
        timeout: int = 30,
        notebook_path: Optional[str] = None,
        instance_id: Optional[str] = None,
    ) -> BlockingOutput:
        """Execute Python code and return stdout/stderr/result.

        Examples:
            code = "x = 1\\nresult = x + 1"
        """
        return await exec_code(
            code=code,
            instance=None,
            notebook_path=notebook_path,
            use_context=True,
            set_notebook=True,
        )

    @tool()
    def heap_get(self, key: str, default: Any = None, lock: bool = False) -> Any:
        """Get a heap value by key. Use lock=True to acquire a per-key lock.

        Examples:
            result = heap_get("counter", 0)
        """
        return heap_get(key, default=default, lock=lock)

    @tool()
    def heap_set(self, key: str, value: Any) -> Any:
        """Set a heap value by key and return the value.

        Examples:
            result = heap_set("counter", 1)
        """
        return heap_set(key, value)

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
    def get_instance(self):
        """Get the current runtime instance for this context.

        Examples:
            result = get_instance()
        """
        return get_instance()

    @tool()
    def ensure_instance(self):
        """Ensure and return a runtime instance for this context.

        Examples:
            result = ensure_instance()
        """
        return ensure_instance()

    @tool()
    def new_instance(self):
        """Create and return a new runtime instance.

        Examples:
            result = new_instance()
        """
        return new_instance()

    @tool()
    def close_instance(self) -> None:
        """Close the current runtime instance and release locks.

        Examples:
            close_instance()
        """
        return close_instance()

    @tool()
    def get_global_heap(self) -> dict[str, Any]:
        """Get the global heap object.

        Examples:
            result = get_global_heap()
        """
        return get_global_heap()

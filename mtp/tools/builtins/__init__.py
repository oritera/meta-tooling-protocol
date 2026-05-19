"""
MTP builtin tools.

Importing submodules triggers decorator-based auto-registration into the
MTP registry.  Individual tools are re-exported here for convenience::

    from mtp.tools.builtins import read, write, job_start, shell

All subprocess execution — both blocking and background — goes through the
``job_*`` family in :mod:`mtp.tools.builtins.job`.
"""

from __future__ import annotations


def register_builtin_tools() -> None:
    """Import submodules to trigger decorator-based auto-registration."""
    from . import fs, job, web, tool  # noqa: F401


# Re-export individual tool functions for backwards compatibility.
from .fs import read, write, delete, edit, glob, ripgrep  # noqa: F401
from .job import (  # noqa: F401
    job_start,
    job_get,
    job_wait,
    job_cancel,
    job_list,
    job_emit,
    shell,
)
from .web import web_fetch, web_search  # noqa: F401
from .tool import tool_register, tool_unregister, tool_search  # noqa: F401

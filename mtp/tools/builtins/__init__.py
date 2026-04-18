"""
MTP builtin tools.

Importing submodules triggers decorator-based auto-registration into the
MTP registry.  Individual tools are re-exported here for convenience::

    from mtp.tools.builtins import read, write, job_run, job_start

All subprocess execution — both blocking and background — goes through the
``job_*`` family in :mod:`mtp.tools.builtins.job`.
"""

from __future__ import annotations


def register_builtin_tools() -> None:
    """Import submodules to trigger decorator-based auto-registration."""
    from . import fs, job, web, tool  # noqa: F401


# Re-export individual tool functions for backwards compatibility.
from .fs import read, write, delete, edit, glob, ripgrep  # noqa: F401
from .job import job_run, job_start, job_read, job_wait, job_kill  # noqa: F401
from .web import web_fetch, web_search  # noqa: F401
from .tool import tool_register, tool_unregister, tool_search  # noqa: F401

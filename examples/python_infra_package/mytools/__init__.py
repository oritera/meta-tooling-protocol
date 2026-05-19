"""
Example multi-file python infra package.
"""

from mtp.core.docgen import namespace

namespace("mytools_example")

# Import submodules to register their toolsets.
from . import math  # noqa: F401
from . import text  # noqa: F401

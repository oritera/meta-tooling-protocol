"""Force tests to import the repository-local mtp package."""

from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
repo_root_str = str(REPO_ROOT)
if repo_root_str not in sys.path:
    sys.path.insert(0, repo_root_str)

for module_name in list(sys.modules):
    if module_name == "mtp" or module_name.startswith("mtp."):
        sys.modules.pop(module_name, None)

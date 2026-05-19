"""Force mtp submodule tests to import the repository-local package."""

from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SRC_ROOT = PROJECT_ROOT / "src"
MTP_SRC_ROOT = SRC_ROOT / "mtp"

for path in (MTP_SRC_ROOT, SRC_ROOT, PROJECT_ROOT):
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)

for module_name in list(sys.modules):
    if module_name == "mtp" or module_name.startswith("mtp."):
        sys.modules.pop(module_name, None)

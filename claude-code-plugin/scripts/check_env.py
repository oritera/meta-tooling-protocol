#!/usr/bin/env python3
"""MTP environment check — runs on SessionStart to validate prerequisites.

Pure stdlib, no external dependencies. Always exits 0 (informational only).
Output is injected into the Claude session as context.
"""

import shutil
import subprocess
import sys
from pathlib import Path


def check_python_version() -> tuple[bool, str]:
    v = sys.version_info
    version_str = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 11):
        return True, f"Python {version_str}"
    return False, f"Python {version_str} (requires >= 3.11)"


def check_command(name: str) -> tuple[bool, str]:
    path = shutil.which(name)
    if not path:
        return False, f"{name}: not found"
    try:
        result = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        version = (result.stdout.strip() or result.stderr.strip()).splitlines()[0]
        return True, f"{name}: {version}"
    except Exception:
        return True, f"{name}: found at {path}"


def check_infra_yaml() -> tuple[bool, str]:
    candidates = [
        Path.cwd() / "infra.yaml",
        Path.home() / ".mtp" / "infra.yaml",
    ]
    for p in candidates:
        if p.exists():
            return True, f"infra.yaml: {p}"
    return False, "infra.yaml: not found (run `mtp init` to create one)"


def main() -> None:
    checks = [
        ("Python", check_python_version()),
        ("uvx", check_command("uvx")),
        ("uv", check_command("uv")),
        ("mtp", check_command("mtp")),
        ("Infra", check_infra_yaml()),
    ]

    print("[MTP Environment Check]")
    all_ok = True
    for label, (ok, detail) in checks:
        status = "OK" if ok else "MISSING"
        if not ok:
            all_ok = False
        print(f"  [{status:>7}] {detail}")

    if not all_ok:
        has_uvx = checks[1][1][0]
        has_uv = checks[2][1][0]
        has_mtp = checks[3][1][0]
        if not has_uvx and not has_uv:
            print()
            print("To install uv (includes uvx):")
            print("  Linux/macOS: curl -LsSf https://astral.sh/uv/install.sh | sh")
            print("  Windows:     powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\"")
        if not has_mtp and has_uvx:
            print()
            print("MTP will be auto-installed via uvx on first MCP server start.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[MTP Environment Check] Error: {e}")
    sys.exit(0)

import os
import shutil
import subprocess
import sys
from pathlib import Path

_DEFAULT_REMOTE = "https://github.com/intent-engineering/registry"
_DEFAULT_NAMESPACE = "remote_demo"


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


def main() -> int:
    repo = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MTP_REGISTRY_REMOTE", _DEFAULT_REMOTE)
    namespace = sys.argv[2] if len(sys.argv) > 2 else _DEFAULT_NAMESPACE

    mtp_home = Path(os.environ.get("MTP_HOME", str(Path.home() / ".mtp")))
    infra_dir = mtp_home / "infra" / namespace

    run(["mtp", "registry", "add", repo])

    if infra_dir.exists():
        shutil.rmtree(infra_dir)
    infra_dir.mkdir(parents=True, exist_ok=True)

    (infra_dir / "tools.py").write_text("def ping():\n    return 'ok'\n", encoding="utf-8")
    (infra_dir / "mtp.yaml").write_text(
        "\n".join(
            [
                "type: python",
                f"name: {namespace}",
                "path: ./tools.py",
                f"module: mtp_dynamic.{namespace}",
                "description: Remote registry roundtrip example",
                "",
            ]
        ),
        encoding="utf-8",
    )

    run(["mtp", "push", namespace, "--message", f"add {namespace}"])

    shutil.rmtree(infra_dir)

    run(["mtp", "add", namespace])

    if not (infra_dir / "mtp.yaml").exists():
        print("mtk.yaml not found after add")
        return 1

    print("OK: roundtrip complete ->", namespace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

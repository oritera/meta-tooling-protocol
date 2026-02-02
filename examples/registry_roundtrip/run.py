import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


def main() -> int:
    repo = os.environ.get("MTP_REGISTRY_REMOTE", "https://github.com/intent-engineering/registry")
    namespace = os.environ.get("MTP_REGISTRY_NAMESPACE")
    if not namespace:
        namespace = f"remote_{uuid.uuid4().hex[:8]}"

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

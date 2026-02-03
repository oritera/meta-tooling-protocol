import os
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from mtp.cli import app as cli_app
from mtp.infra.registry import InfraManager, PythonInfra, load_infra, save_infra
from mtp.core.mtp_registry import add_registry, local_infra_dir, read_mtp_yaml, write_mtp_yaml


def _run_git(args: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(detail or "git command failed")
    return result.stdout.strip()


def _init_bare_registry(tmp_path: Path, namespace: str) -> Path:
    bare = tmp_path / "registry.git"
    _run_git(["init", "--bare", str(bare)])

    work = tmp_path / "registry_work"
    work.mkdir(parents=True, exist_ok=True)
    _run_git(["init", "-b", "main"], cwd=work)
    _run_git(["config", "user.email", "test@example.com"], cwd=work)
    _run_git(["config", "user.name", "Test User"], cwd=work)

    ns_dir = work / "infra" / namespace
    ns_dir.mkdir(parents=True, exist_ok=True)
    (ns_dir / "tools.py").write_text("def ping():\n    return 'ok'\n", encoding="utf-8")
    entry = PythonInfra(
        type="python",
        name=namespace,
        path="./tools.py",
        module=f"mtp_dynamic.{namespace}",
    )
    write_mtp_yaml(ns_dir / "mtp.yaml", entry)

    _run_git(["add", "."], cwd=work)
    _run_git(["commit", "-m", "init"], cwd=work)
    _run_git(["remote", "add", "origin", str(bare)], cwd=work)
    _run_git(["push", "-u", "origin", "main"], cwd=work)
    _run_git(["symbolic-ref", "HEAD", "refs/heads/main"], cwd=bare)
    return bare


@contextmanager
def _chdir(path: Path):
    prev = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev)


@contextmanager
def _mtp_root(root: Path):
    import mtp.infra.registry as registry
    import mtp.core.mtp_registry as mtp_registry
    import mtp.cli.app as app

    with (
        patch.object(registry, "MTP_ROOT", root),
        patch.object(registry, "REGISTRY_PATH_DEFAULT", root / "infra.yaml"),
        patch.object(mtp_registry, "MTP_ROOT", root),
        patch.object(mtp_registry, "MTP_REGISTRY_ROOT", root / "registry"),
        patch.object(mtp_registry, "MTP_REGISTRIES_PATH", root / "registries.yaml"),
        patch.object(mtp_registry, "MTP_INFRA_ROOT", root / "infra"),
        patch.object(app, "MTP_ROOT", root),
    ):
        yield


class RegistryFlowTests(TestCase):
    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git not available")

    def test_install_from_registry_updates_infra(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            namespace = "demo_tools"
            bare_repo = _init_bare_registry(tmp_path, namespace)

            mtp_root = tmp_path / "mtp_home"
            project = tmp_path / "project"
            project.mkdir(parents=True, exist_ok=True)
            infra_path = project / "infra.yaml"
            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name=namespace,
                        path="placeholder.py",
                        module=f"mtp_dynamic.{namespace}",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _mtp_root(mtp_root):
                add_registry(str(bare_repo))
                with _chdir(project):
                    cli_app.install(
                        infra_arg=None,
                        infra=None,
                        skip_openapi=True,
                        skip_mcp=True,
                        skip_deps=True,
                    )

                updated = load_infra(infra_path)
                entry = updated.get(namespace)
                self.assertIsNotNone(entry)
                self.assertEqual(entry.type, "python")
                path_obj = Path(entry.path)
                self.assertTrue(path_obj.is_absolute())
                self.assertTrue(path_obj.exists())
                self.assertTrue(path_obj.name == "tools.py")

                local_dir = local_infra_dir(namespace)
                self.assertTrue((local_dir / "mtp.yaml").exists())

    def test_add_prefers_mtp_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            namespace = "registry_add"
            bare_repo = _init_bare_registry(tmp_path, namespace)

            mtp_root = tmp_path / "mtp_home"
            project = tmp_path / "project"
            project.mkdir(parents=True, exist_ok=True)
            infra_path = project / "infra.yaml"

            with _mtp_root(mtp_root):
                add_registry(str(bare_repo))
                with _chdir(project):
                    with patch.object(cli_app, "_add_mcp", side_effect=AssertionError("mcp called")):
                        cli_app.add(
                            target=namespace,
                            python_path=None,
                            openapi_source=None,
                            cmd_value=None,
                            api_type=None,
                            client_config=None,
                            auth_header_name=None,
                            auth_prefix=None,
                            name=None,
                            server=None,
                            version="latest",
                            transport=None,
                            registry_type=None,
                            command=None,
                            arg=None,
                            env=None,
                            header=None,
                            registry_base="https://registry.modelcontextprotocol.io/v0.1",
                            module=None,
                            cwd=None,
                            shell=False,
                            description=None,
                            infra=infra_path,
                            force=False,
                        )

                updated = load_infra(infra_path)
                entry = updated.get(namespace)
                self.assertIsNotNone(entry)
                self.assertEqual(entry.type, "python")
                self.assertTrue((local_infra_dir(namespace) / "mtp.yaml").exists())

    def test_push_updates_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            namespace = "registry_push"
            bare_repo = _init_bare_registry(tmp_path, namespace)

            mtp_root = tmp_path / "mtp_home"
            project = tmp_path / "project"
            project.mkdir(parents=True, exist_ok=True)
            infra_path = project / "infra.yaml"

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name=namespace,
                        path="placeholder.py",
                        module=f"mtp_dynamic.{namespace}",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _mtp_root(mtp_root):
                add_registry(str(bare_repo))
                with _chdir(project):
                    cli_app.install(
                        infra_arg=None,
                        infra=None,
                        skip_openapi=True,
                        skip_mcp=True,
                        skip_deps=True,
                    )

                    local_dir = local_infra_dir(namespace)
                    entry = read_mtp_yaml(local_dir / "mtp.yaml")
                    entry = entry.model_copy(update={"description": "Updated from test"})
                    write_mtp_yaml(local_dir / "mtp.yaml", entry)

                    with patch.dict(
                        os.environ,
                        {
                            "GIT_AUTHOR_NAME": "Test User",
                            "GIT_AUTHOR_EMAIL": "test@example.com",
                            "GIT_COMMITTER_NAME": "Test User",
                            "GIT_COMMITTER_EMAIL": "test@example.com",
                        },
                    ):
                        cli_app.push(
                            namespace=namespace,
                            registry_name=None,
                            message="update registry_push",
                            update=False,
                        )

            content = _run_git([
                "-C",
                str(bare_repo),
                "show",
                f"HEAD:infra/{namespace}/mtp.yaml",
            ])
            self.assertIn("Updated from test", content)

    def test_remote_registry_roundtrip(self) -> None:
        repo = os.environ.get("MTP_REGISTRY_REMOTE")
        if not repo:
            self.skipTest("Set MTP_REGISTRY_REMOTE to run the remote registry test.")
        namespace = f"remote_{uuid.uuid4().hex[:8]}"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mtp_root = tmp_path / "mtp_home"
            project = tmp_path / "project"
            project.mkdir(parents=True, exist_ok=True)
            infra_path = project / "infra.yaml"

            with _mtp_root(mtp_root):
                add_registry(repo)
                local_dir = local_infra_dir(namespace)
                local_dir.mkdir(parents=True, exist_ok=True)
                (local_dir / "tools.py").write_text("def ping():\n    return 'ok'\n", encoding="utf-8")
                entry = PythonInfra(
                    type="python",
                    name=namespace,
                    path="./tools.py",
                    module=f"mtp_dynamic.{namespace}",
                    description="Remote registry test entry",
                )
                write_mtp_yaml(local_dir / "mtp.yaml", entry)

                with patch.dict(
                    os.environ,
                    {
                        "GIT_AUTHOR_NAME": "Test User",
                        "GIT_AUTHOR_EMAIL": "test@example.com",
                        "GIT_COMMITTER_NAME": "Test User",
                        "GIT_COMMITTER_EMAIL": "test@example.com",
                    },
                ):
                    cli_app.push(
                        namespace=namespace,
                        registry_name=None,
                        message=f"add {namespace}",
                        update=True,
                    )

                shutil.rmtree(local_dir)
                with _chdir(project):
                    cli_app.add(
                        target=namespace,
                        python_path=None,
                        openapi_source=None,
                        cmd_value=None,
                        api_type=None,
                        client_config=None,
                        auth_header_name=None,
                        auth_prefix=None,
                        name=None,
                        server=None,
                        version="latest",
                        transport=None,
                        registry_type=None,
                        command=None,
                        arg=None,
                        env=None,
                        header=None,
                        registry_base="https://registry.modelcontextprotocol.io/v0.1",
                        module=None,
                        cwd=None,
                        shell=False,
                        description=None,
                        infra=infra_path,
                        force=False,
                    )

                updated = load_infra(infra_path)
                entry = updated.get(namespace)
                self.assertIsNotNone(entry)
                self.assertEqual(entry.type, "python")

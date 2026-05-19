"""
MTP CLI entrypoint.
"""

from __future__ import annotations

import typer

from .commands import add as add_commands
from .commands import api as api_command
from .commands import call as call_command
from .commands import doc as doc_command
from .commands import install as install_command
from .commands import list_cmd as list_command
from .commands import mcp_server as mcp_command
from .commands import pip_cmd as pip_command
from .commands import push as push_command
from .commands import registry as registry_commands
from .commands import remove as remove_command


app = typer.Typer(name="mtp", help="MTP CLI", add_completion=False)

app.add_typer(add_commands.add_app, name="add")
app.add_typer(registry_commands.registry_app, name="registry")

install_command.register(app)
call_command.register(app)
doc_command.register(app)
list_command.register(app)
remove_command.register(app)
pip_command.register(app)
api_command.register(app)
mcp_command.register(app)
push_command.register(app)


def main() -> None:
    app()


# Re-exports for programmatic usage/tests.
install = install_command.install
list_infra = list_command.list_infra
remove_infra = remove_command.remove_infra
add_python = add_commands.add_python
add_openapi = add_commands.add_openapi
add_cmd = add_commands.add_cmd
add_mcp = add_commands.add_mcp
add_mcp_entry = add_commands.add_mcp_entry
call = call_command.call
push = push_command.push


if __name__ == "__main__":
    main()

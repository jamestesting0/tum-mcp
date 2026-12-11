import logging

import anyio
import typer

from tum_mcp.moodle.auth import SessionStore
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.login import login

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.command("login")
def login_command() -> None:
    """Open a regular browser window with the remembered or a temporary profile."""
    typer.echo("Complete TUM sign-in in the opened browser. Do not send credentials in chat.")
    typer.echo("If the window stays open after sign-in, finish saving your password and close it.")
    anyio.run(login, Paths.default())
    typer.echo("Moodle session encrypted using your system's native credential store.")


@app.command()
def status() -> None:
    """Report saved-session status without exposing account data."""
    typer.echo(SessionStore(Paths.default()).status())


@app.command()
def serve() -> None:
    """Start the MCP stdio server."""
    from tum_mcp.moodle.server import server

    logging.getLogger("httpx2").setLevel(logging.WARNING)
    server.run()

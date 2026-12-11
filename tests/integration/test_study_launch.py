"""The short launcher serves the current project without changing agent commands."""

import errno
import os
import select
import shlex
import socket
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import httpx2
import pytest
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app import preview_launch as study_preview
from tum_mcp.errors import CampusError, Code

type LaunchStudy = Callable[[Path, Callable[[], None] | None], str]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    # Launcher tests need a built entry point, not a full teaching-content rebuild.
    root = tmp_path / "Course space Ω"
    site = root / "app"
    site.mkdir(parents=True)
    (site / "index.html").write_bytes(b"<!doctype html><title>Course</title>")
    return root


@pytest.fixture
def launch_study(monkeypatch: pytest.MonkeyPatch) -> LaunchStudy:
    opened: list[str] = []
    monkeypatch.setattr(study_preview, "is_wsl", lambda: False)

    def open_browser(url: str) -> int:
        opened.append(url)
        return 0

    monkeypatch.setattr(study_preview.typer, "launch", open_browser)

    def launch(project: Path, while_serving: Callable[[], None] | None) -> str:
        index = len(opened)
        with monkeypatch.context() as session:
            session.chdir(project)

            def serve(server: ThreadingHTTPServer) -> None:
                assert opened[index] == f"http://127.0.0.1:{server.server_port}/"
                if while_serving is not None:
                    while_serving()
                raise KeyboardInterrupt

            session.setattr(ThreadingHTTPServer, "serve_forever", serve)
            result = CliRunner().invoke(app, ["study"])
            assert result.exit_code == 0, result.output
        assert opened[index] in result.output
        return opened[index]

    return launch


def test_projects_keep_their_addresses_when_reopened_in_reverse_order(
    project: Path, launch_study: LaunchStudy
) -> None:
    other = project.with_name("Second course")
    site = other / "app"
    site.mkdir(parents=True)
    (site / "index.html").write_bytes(b"<!doctype html><title>Second course</title>")
    other_addresses: list[str] = []

    first = launch_study(project, lambda: other_addresses.append(launch_study(other, None)))
    (second,) = other_addresses

    assert first != second
    assert launch_study(other, None) == second
    assert launch_study(project, None) == first


def test_occupied_preferred_port_uses_a_temporary_address_until_preview_stops(
    project: Path, launch_study: LaunchStudy
) -> None:
    preferred = launch_study(project, None)
    port = urlsplit(preferred).port
    assert port is not None
    reopened: list[str] = []

    with study_preview.PreviewServer(("127.0.0.1", port), study_preview.Handler):
        temporary = launch_study(project, lambda: reopened.append(launch_study(project, None)))
        assert temporary != preferred
        assert reopened == [temporary]

    assert launch_study(project, None) == preferred


@pytest.mark.parametrize("automatic", [True, False])
def test_launch_serves_current_project_on_a_free_port(
    project: Path, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    # Given a built course, with browser activation isolated from the real desktop.
    monkeypatch.chdir(project)
    monkeypatch.setattr(study_preview, "is_wsl", lambda: False)
    opened: list[str] = []
    served: list[str] = []

    def open_browser(url: str) -> int:
        opened.append(url)
        return 0

    def serve_once(server: ThreadingHTTPServer) -> None:
        server.timeout = 2
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        try:
            with httpx2.Client(trust_env=False, timeout=2) as client:
                response = client.get(url)
                assert response.status_code == 200
                assert response.content == (project / "app/index.html").read_bytes()
                served.append(url)
        finally:
            worker.join(timeout=3)
        raise KeyboardInterrupt

    monkeypatch.setattr(study_preview.typer, "launch", open_browser)
    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", serve_once)

    # When launching directly, or using the existing unattended preview command.
    arguments = ["study", "--port", "0"] if automatic else ["study", "serve", ".", "--port", "0"]
    result = CliRunner().invoke(app, arguments)

    # Then the real HTTP server serves the selected course; only launch opens a tab.
    assert result.exit_code == 0, result.output
    assert len(served) == 1 and served[0] in result.output
    assert opened == (served if automatic else [])


@pytest.mark.skipif(sys.platform == "win32", reason="Uses POSIX SIGINT and a selectable pipe.")
def test_interrupt_exits_while_an_agent_status_check_is_pending(
    project: Path, tmp_path: Path
) -> None:
    import pty
    import termios

    readiness_timeout = 60
    commands = tmp_path / "bin"
    commands.mkdir()
    with socket.create_server(("127.0.0.1", 0)) as gate:
        gate_address: tuple[str, int] = gate.getsockname()
        port = gate_address[1]
        # A provider CLI can enter raw mode on a terminal it inherits. Ctrl+C then
        # becomes an input byte, even though sending SIGINT directly still works.
        probe = (
            "import os, socket, tty; "
            "os.isatty(0) and tty.setraw(0); "
            f"socket.create_connection(('127.0.0.1', {port})).recv(1)"
        )
        claude = commands / "claude"
        _ = claude.write_text(
            f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(probe)}\n"
        )
        claude.chmod(0o700)
        gate.settimeout(readiness_timeout)
        master, slave = pty.openpty()
        attributes = termios.tcgetattr(slave)
        attributes[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attributes)
        terminal = (
            "import fcntl, runpy, termios; "
            "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
            "runpy.run_module('tum_mcp', run_name='__main__')"
        )
        with (
            os.fdopen(master, "wb", buffering=0) as keyboard,
            os.fdopen(slave, "rb") as tty,
            subprocess.Popen[str](
                [sys.executable, "-u", "-c", terminal, "study", "serve", ".", "--port", "0"],
                cwd=project,
                env={**os.environ, "PATH": str(commands)},
                start_new_session=True,
                stdin=tty,
                stdout=subprocess.PIPE,
                text=True,
            ) as preview,
        ):
            assert preview.stdout is not None
            try:
                assert select.select([preview.stdout], [], [], readiness_timeout)[0], (
                    "Preview did not start"
                )
                line = preview.stdout.readline()
                assert isinstance(line, str) and line.startswith("Study preview: ")
                url = line.removeprefix("Study preview: ").strip()
                address = urlsplit(url)
                assert address.hostname == "127.0.0.1" and address.port
                with closing(HTTPConnection(address.hostname, address.port, timeout=5)) as http:
                    http.request("GET", "/_study/agent/status")
                    pending = gate.accept()[0]
                    with pending:
                        keyboard.write(b"\x03")
                        assert preview.wait(timeout=3) == 0
                with (
                    pytest.raises(ConnectionRefusedError),
                    socket.create_connection((address.hostname, address.port), timeout=1),
                ):
                    pass
            finally:
                if preview.poll() is None:
                    preview.kill()


def test_launcher_without_a_built_site_preserves_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an unrelated directory containing personal notes.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_bytes(b"Keep these notes")
    opened: list[str] = []
    monkeypatch.setattr(study_preview.typer, "launch", lambda url: opened.append(url))

    # When the short command is invoked outside a prepared course.
    result = CliRunner().invoke(app, ["study"])

    # Then it requests preparation and neither opens the browser nor creates files.
    assert isinstance(result.exception, CampusError)
    assert result.exception.code == Code.ACTION_REQUIRED
    assert opened == []
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {
        "notes.txt": b"Keep these notes"
    }


def test_help_does_not_launch_a_server_or_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given the real CLI with server startup prohibited.
    def unexpected_launch(project: Path, port: int | None, *, open_browser: bool = False) -> None:
        pytest.fail("Help must not start a preview.")

    monkeypatch.setattr(study_preview, "serve", unexpected_launch)

    # When requesting command help.
    result = CliRunner().invoke(app, ["study", "--help"])

    # Then help completes without entering the launcher.
    assert result.exit_code == 0


def test_occupied_port_is_reported_without_opening_a_browser(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a port already bound by another process.
    monkeypatch.chdir(project)
    opened: list[str] = []
    monkeypatch.setattr(study_preview.typer, "launch", lambda url: opened.append(url))

    def unexpected_server(server: ThreadingHTTPServer) -> None:
        pytest.fail("An occupied preview port was rebound instead of rejected.")

    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", unexpected_server)

    class OccupiedServer(ThreadingHTTPServer):
        # Also expose accidental SO_REUSEPORT enabling on POSIX test hosts.
        allow_reuse_port = hasattr(socket, "SO_REUSEPORT")

    with OccupiedServer(("127.0.0.1", 0), study_preview.Handler) as occupied:
        # When the user requests that port for their course.
        result = CliRunner().invoke(app, ["study", "--port", str(occupied.server_port)])

    # Then the user gets an actionable error and no tab for an unrelated server.
    assert isinstance(result.exception, CampusError)
    assert result.exception.code == Code.ACTION_REQUIRED
    assert opened == []


@pytest.mark.parametrize("wsl", [False, True])
@pytest.mark.parametrize("browser_available", [False, True])
def test_browser_launch_failure_keeps_the_server_available(
    project: Path, monkeypatch: pytest.MonkeyPatch, wsl: bool, browser_available: bool
) -> None:
    # Given native or WSL browser activation, which may fail or time out.
    monkeypatch.chdir(project)
    monkeypatch.setattr(study_preview, "is_wsl", lambda: wsl)
    shell = "/Windows path/powershell.exe"
    monkeypatch.setattr(study_preview.shutil, "which", lambda name: shell)
    opened: list[str] = []
    served: list[str] = []

    def open_browser(url: str) -> int:
        opened.append(url)
        return 0 if browser_available else 1

    def windows_launch(
        args: list[str], *, capture_output: bool, timeout: int, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        assert len(args) == 5
        assert args[:4] == [shell, "-NoProfile", "-NonInteractive", "-Command"]
        assert capture_output and timeout == 10 and not check
        if not browser_available:
            raise subprocess.TimeoutExpired(args, timeout)
        opened.append(args[4].removeprefix("Start-Process '").removesuffix("'"))
        return subprocess.CompletedProcess(args, 0)

    def stop(server: ThreadingHTTPServer) -> None:
        served.append(f"http://127.0.0.1:{server.server_port}/")
        raise KeyboardInterrupt

    monkeypatch.setattr(study_preview.typer, "launch", open_browser)
    monkeypatch.setattr(study_preview.subprocess, "run", windows_launch)
    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", stop)

    # When starting the app with the short command.
    result = CliRunner().invoke(app, ["study", "--port", "0"])

    # Then browser failure cannot stop preview startup or hide the usable URL.
    assert result.exit_code == 0, result.output
    assert len(served) == 1 and served[0] in result.output
    assert opened == ([] if wsl and not browser_available else served)


@pytest.mark.parametrize("number", [errno.EADDRINUSE, 10048], ids=["posix", "winsock"])
def test_occupied_port_error_is_actionable_on_each_socket_platform(
    project: Path, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    def occupied(*args, **kwargs) -> None:
        raise OSError(number, "Address already in use")

    monkeypatch.setattr(study_preview, "PreviewServer", occupied)
    with pytest.raises(CampusError, match="Port 8765 is in use") as caught:
        study_preview.serve(project, 8765)
    assert caught.value.code == Code.ACTION_REQUIRED


def test_unrelated_bind_errors_are_not_misreported_as_an_occupied_port(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args, **kwargs) -> None:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(study_preview, "PreviewServer", denied)
    with pytest.raises(PermissionError):
        study_preview.serve(project, 8765)

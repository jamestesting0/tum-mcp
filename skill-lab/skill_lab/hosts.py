"""Headless Claude Code and Codex turns: command lines, output parsing, reported models."""

import json
import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from skill_lab.models import ModelSpec

CLAUDE_ALLOWED = (
    "Read",
    "Write",
    "Edit",
    "MultiEdit",
    "Glob",
    "Grep",
    "TodoWrite",
    "Skill",
    "Task",
    "Bash",
    "mcp__tum",
)
CLAUDE_DISALLOWED = (
    "WebFetch",
    "WebSearch",
    "Bash(git push:*)",
    "Bash(gh:*)",
    "Bash(curl:*)",
    "Bash(wget:*)",
    "Bash(npm publish:*)",
)
JUDGE_ALLOWED = ("Read", "Glob", "Grep")
DROPPED_ENV_PREFIXES = ("CLAUDE_CODE_", "CODEX_", "OMO_", "SENPI_", "PI_", "UV_")
DROPPED_ENV = frozenset(
    {"CLAUDECODE", "CLAUDE_CONFIG_DIR", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME"}
)
OFFLINE_ENV = frozenset(
    {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH"}
)


@dataclass
class TurnResult:
    session_id: str | None = None
    text: str = ""
    student_questions: str = ""
    model_reported: str | None = None
    usage: dict = field(default_factory=dict)
    cost_usd: float | None = None
    is_error: bool = False
    error: str = ""
    events: list[dict] = field(default_factory=list)
    raw_output: str | None = None


def clean_environment(
    extra: dict[str, str],
    profile: Path,
    path_prefix: Path | None,
    host: str,
    *,
    offline: bool = False,
) -> dict:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in DROPPED_ENV
        and not key.startswith(DROPPED_ENV_PREFIXES)
        and (not offline or key in OFFLINE_ENV)
    }
    browsers = Path.home() / "Library" / "Caches" / "ms-playwright"
    if browsers.is_dir():
        environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browsers))
    environment.update(extra)
    if host == "claude":
        environment["CLAUDE_CONFIG_DIR"] = str(profile)
    else:
        environment["HOME"] = str(profile)
    if path_prefix is not None:
        environment["PATH"] = f"{path_prefix}{os.pathsep}{environment.get('PATH', '')}"
    return environment


def claude_command(
    spec: ModelSpec,
    message: str,
    *,
    session: str | None,
    judge: bool = False,
) -> list[str]:
    command = [
        "claude",
        "-p",
        message,
        "--model",
        spec.model,
        "--effort",
        spec.effort,
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if judge:
        command += ["--strict-mcp-config", "--allowedTools", ",".join(JUDGE_ALLOWED)]
        command += ["--disallowedTools", "Bash,Write,Edit,WebFetch,WebSearch"]
    else:
        command += ["--permission-mode", "acceptEdits"]
        command += ["--allowedTools", ",".join(CLAUDE_ALLOWED)]
        command += ["--disallowedTools", ",".join(CLAUDE_DISALLOWED)]
    if session:
        command += ["--resume", session]
    return command


def offline_permissions(readable: tuple[Path, ...], *, author: bool) -> list[str]:
    """Grant the installed runtime and current workspace access, leaving the oracle and auth out."""
    roots = {":minimal": "read", ":workspace_roots": "write" if author else "read"}
    roots.update({str(path.resolve()): "read" for path in readable})
    filesystem = ", ".join(f"{json.dumps(key)} = {json.dumps(mode)}" for key, mode in roots.items())
    return [
        "-c", 'default_permissions="fai_trial"',
        "-c", f"permissions.fai_trial.filesystem={{{filesystem}}}",
        "-c", "permissions.fai_trial.network.enabled=false",
        "-c", "mcp_servers={}",
        "-c", 'web_search="disabled"',
        "-c", 'approval_policy="never"',
    ]  # fmt: skip


def checker_command(
    spec: ModelSpec, *, permissions: tuple[Path, ...] = (), executable: str = "codex"
) -> list[str]:
    """A fresh, read-only checker session with the trial's own model; `{prompt}` is filled in
    by `tum-mcp review run-checker`, which reads the answers from standard output."""
    if spec.host == "claude":
        return [
            "claude", "-p", "{prompt}", "--model", spec.model, "--effort", spec.effort,
            "--strict-mcp-config", "--allowedTools", ",".join(JUDGE_ALLOWED),
            "--disallowedTools", "Bash,Write,Edit,WebFetch,WebSearch",
        ]  # fmt: skip
    command = [
        executable, "exec", "--skip-git-repo-check", "-m", spec.model,
        "-c", f'model_reasoning_effort="{spec.effort}"',
    ]  # fmt: skip
    command += (
        offline_permissions(permissions, author=False)
        if permissions
        else ["-s", "read-only", "-c", "mcp_servers={}"]
    )
    if spec.tier == "fast":
        command += ["-c", 'service_tier="priority"']
    return [*command, "{prompt}"]


def codex_command(
    spec: ModelSpec,
    message: str,
    workspace: Path,
    *,
    session: str | None,
    judge: bool = False,
    downloads: str | None = None,
    permissions: tuple[Path, ...] = (),
    executable: str = "codex",
) -> list[str]:
    command = [
        executable,
        "exec",
        "--json",
        "--skip-git-repo-check",
        "-C",
        str(workspace),
        "-m",
        spec.model,
        "-c",
        f'model_reasoning_effort="{spec.effort}"',
    ]
    if spec.tier == "fast":
        command += ["-c", 'service_tier="priority"']
    if judge:
        command += ["-s", "read-only", "-c", "mcp_servers={}"]
    elif permissions:
        command += offline_permissions(permissions, author=True)
    else:
        command += ["-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=false"]
        # Moodle downloads land in the run's own folder, outside the workspace; the trial must
        # be able to import them, as a student imports from their Downloads folder.
        if downloads:
            command += ["--add-dir", downloads]
    if session:
        command += ["resume", session]
    command.append(message)
    return command


def parse_lines(output: str) -> list[dict]:
    events = []
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def parse_claude(events: list[dict]) -> TurnResult:
    result = TurnResult(events=events)
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "init":
            result.session_id = event.get("session_id") or result.session_id
            result.model_reported = event.get("model") or result.model_reported
        elif event.get("type") == "assistant":
            model = (event.get("message") or {}).get("model")
            if model and model != "<synthetic>":
                result.model_reported = model
        elif event.get("type") == "result":
            result.session_id = event.get("session_id") or result.session_id
            result.text = str(event.get("result") or "")
            result.usage = event.get("usage") or {}
            result.cost_usd = event.get("total_cost_usd")
            result.is_error = bool(event.get("is_error")) or event.get("subtype") != "success"
            if result.is_error:
                result.error = str(event.get("result") or event.get("subtype"))[:500]
    if not any(event.get("type") == "result" for event in events):
        result.is_error = True
        result.error = result.error or "Claude ended without a result event."
    return result


def _codex_session_info(home: Path, thread_id: str | None) -> tuple[str | None, str]:
    sessions_dir = home / ".codex" / "sessions"
    if not thread_id or not sessions_dir.is_dir():
        return None, ""
    model: str | None = None
    questions: list[str] = []
    for path in sorted(sessions_dir.rglob(f"*{thread_id}*.jsonl")):
        with path.open(encoding="utf-8", errors="ignore") as stream:
            for line in stream:
                need_model = model is None and '"turn_context"' in line
                maybe_user = '"user"' in line and '"message"' in line
                maybe_question = '"request_user_input_async"' in line
                if not (need_model or maybe_user or maybe_question):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                payload = record.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                if need_model and payload.get("model"):
                    model = str(payload["model"])
                if (
                    maybe_user
                    and payload.get("type") == "message"
                    and payload.get("role") == "user"
                ):
                    if not any(
                        part.get("text", "").lstrip().startswith("<hook_prompt ")
                        for part in payload.get("content", [])
                    ):
                        questions.clear()
                if (
                    maybe_question
                    and payload.get("type") == "function_call"
                    and payload.get("name") == "request_user_input_async"
                ):
                    try:
                        arguments = json.loads(payload.get("arguments", ""))
                    except ValueError:
                        continue
                    for question in arguments.get("questions", []):
                        title = question.get("title")
                        if isinstance(title, str) and title.strip():
                            questions.append(title.strip().rstrip("?") + "?")
    return model, "\n".join(questions)


def codex_session_model(home: Path, thread_id: str | None) -> str | None:
    sessions_dir = home / ".codex" / "sessions"
    if not thread_id or not sessions_dir.is_dir():
        return None
    for path in sorted(sessions_dir.rglob(f"*{thread_id}*.jsonl")):
        with path.open(encoding="utf-8", errors="ignore") as stream:
            for line in stream:
                if '"turn_context"' not in line:
                    continue
                try:
                    payload = json.loads(line).get("payload") or {}
                except ValueError:
                    continue
                if payload.get("model"):
                    return str(payload["model"])
    return None


def codex_student_questions(home: Path, thread_id: str | None) -> str:
    return _codex_session_info(home, thread_id)[1]


def parse_codex(events: list[dict], home: Path) -> TurnResult:
    result = TurnResult(events=events)
    messages = []
    for event in events:
        kind = event.get("type")
        if kind == "thread.started":
            result.session_id = event.get("thread_id")
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and item.get("text"):
                messages.append(str(item["text"]))
        elif kind == "turn.completed":
            result.usage = event.get("usage") or {}
        elif kind in {"turn.failed", "error"}:
            result.is_error = True
            error = event.get("error") or event.get("message") or kind
            result.error = str(error)[:500]
    result.text = messages[-1] if messages else ""
    if not any(event.get("type") == "turn.completed" for event in events):
        result.is_error = True
        result.error = result.error or "Codex ended without completing the turn."
    result.model_reported, result.student_questions = _codex_session_info(home, result.session_id)
    return result


def run_turn(
    spec: ModelSpec,
    message: str,
    *,
    workspace: Path,
    environment: dict,
    session: str | None,
    timeout: int,
    raw: Path,
    judge: bool = False,
    permissions: tuple[Path, ...] = (),
    executable: str = "codex",
) -> TurnResult:
    if spec.host == "claude":
        command = claude_command(spec, message, session=session, judge=judge)
    else:
        command = codex_command(
            spec,
            message,
            workspace,
            session=session,
            judge=judge,
            downloads=environment.get("TUM_MOODLE_DOWNLOAD_DIR"),
            permissions=permissions,
            executable=executable,
        )
    raw.parent.mkdir(parents=True, exist_ok=True)
    events: list[dict] = []
    try:
        completed = capture_turn(command, workspace, environment, timeout, events=events)
        output, failure = completed.stdout, ""
        if completed.returncode and (permissions or not output.strip()):
            failure = f"exit {completed.returncode}: {completed.stderr.strip()[-400:]}"
    except subprocess.TimeoutExpired as expired:
        output = expired.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        failure = f"turn timed out after {timeout}s"
    raw.write_text(output, encoding="utf-8")
    if spec.host == "claude":
        result = parse_claude(events)
    else:
        result = parse_codex(events, Path(environment["HOME"]))
    result.raw_output = output
    if failure:
        result.is_error = True
        result.error = failure
    return result


def capture_turn(
    command: list[str],
    workspace: Path,
    environment: dict,
    timeout: int,
    *,
    events: list[dict] | None = None,
) -> subprocess.CompletedProcess:
    """Timestamp streamed events on receipt, before the host's private logs are cleared."""
    lines = []
    with (
        tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as errors,
        subprocess.Popen(
            command,
            cwd=workspace,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        ) as process,
    ):

        def receive() -> None:
            for line in process.stdout:
                stripped = line.strip()
                if stripped.startswith("{"):
                    try:
                        event = json.loads(stripped)
                    except ValueError:
                        event = None
                    if isinstance(event, dict):
                        event["_lab_timestamp"] = datetime.now(UTC).isoformat()
                        if events is not None:
                            events.append(event)
                        line = json.dumps(event, ensure_ascii=False) + "\n"
                lines.append(line)

        reader = threading.Thread(target=receive)
        reader.start()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            reader.join()
            raise subprocess.TimeoutExpired(command, timeout, output="".join(lines)) from None
        reader.join()
        errors.seek(0)
        return subprocess.CompletedProcess(
            command, process.returncode, stdout="".join(lines), stderr=errors.read()
        )

"""Private, controller-pinned inputs for the offline exam comparison."""

import hashlib
import json
import re
from pathlib import Path

from skill_lab import LabError, paths

# The controller prepares the scoped course separately. Never copy a whole project tree.
INPUT = re.compile(
    r"AGENTS\.md|\.tum-mcp/(?:course\.md|state\.json)"
    r"|materials/(?:content|exams|exercises)/[\w.-]+\.pdf"
    r"|app/(?:study/course|study/units/[\w-]+|exercises/sets|exercises/[\w-]+/[\w-]+)\.json"
    r"|app/figures/[\w.-]+\.png"
)


def files(scenario: str) -> dict[str, Path]:
    root = paths.state() / "exam-transfer/fixtures" / scenario.removeprefix("exam-transfer-")
    result = {}
    if not root.is_dir() or root.is_symlink():
        raise LabError("Prepare a private exam fixture before creating this round.")
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file() and INPUT.fullmatch(name)):
            raise LabError(f"Unexpected exam fixture input: {name}")
        if path.is_file():
            result[name] = path
    if not {"AGENTS.md", ".tum-mcp/state.json", ".tum-mcp/course.md"} <= result.keys():
        raise LabError("The exam fixture has no complete local course binding.")
    return result


def manifest(scenario: str) -> dict[str, str]:
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest()
        for name, path in files(scenario).items()
    }


def seed(workspace: Path, scenario: str, expected: dict[str, str]) -> None:
    sources = files(scenario)
    if sources.keys() != expected.keys():
        raise LabError("The exam fixture file list changed after the round was frozen.")
    for name, source in sources.items():
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected[name]:
            raise LabError(f"Exam fixture changed after the round was frozen: {name}")
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)


def frozen_roots(workspace: Path, expected: dict[str, str]) -> tuple[Path, ...]:
    """Keep author output in Exam, even when a cross-workspace check suggests a repair."""
    roots = ("materials", "app/study", "app/exercises", "app/figures")
    protected = []
    for folder in roots:
        if not any(name.startswith(folder + "/") for name in expected):
            continue
        path = workspace / folder
        if path.resolve() != workspace.resolve() / folder or not path.is_dir():
            raise LabError(f"Missing or redirected exam input directory: {folder}")
        protected.append(path)
    return tuple(protected)


def verify_inputs(workspace: Path, expected: dict[str, str]) -> None:
    """Check restored snapshots and completed turns, independently of host permissions."""
    for root in frozen_roots(workspace, expected):
        prefix = root.relative_to(workspace).as_posix() + "/"
        actual = {}
        for path in root.rglob("*"):
            if path.is_symlink():
                raise LabError("Redirected frozen exam input.")
            if path.is_file():
                actual[path.relative_to(workspace).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        if actual != {key: value for key, value in expected.items() if key.startswith(prefix)}:
            raise LabError(f"Frozen exam inputs changed in {prefix} Keep edits inside Exam.")


def check_packet_count(workspace: Path, limit: int) -> None:
    """The single review round includes the original packets and all verification passes."""
    path = workspace / ".tum-mcp/loop.json"
    if not path.resolve().is_relative_to(workspace.resolve()) or not path.is_file():
        raise LabError("Start the local exam review before requesting a packet.")
    try:
        packets = json.loads(path.read_bytes())["rounds"][-1]["packets"]
    except (ValueError, KeyError, TypeError, IndexError) as error:
        raise LabError("Cannot read the exam review packet list.") from error
    # This is a lower bound. The existing broker still counts retries and enforces the cap.
    if len(packets) > limit:
        raise LabError(
            f"Exam review requires at least {len(packets)} checker launches, limit {limit}. "
            "Stop this stage and record incomplete review. Use a smaller family next round."
        )

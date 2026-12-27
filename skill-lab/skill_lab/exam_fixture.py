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
        path = workspace / folder
        if (
            not path.exists()
            and not path.is_symlink()
            and not any(name.startswith(folder + "/") for name in expected)
        ):
            continue
        if path.resolve() != workspace.resolve() / folder or not path.is_dir():
            raise LabError(f"Missing or redirected exam input directory: {folder}")
        protected.append(path)
    return tuple(protected)


def verify_inputs(workspace: Path, expected: dict[str, str]) -> None:
    """Check restored snapshots and completed turns, independently of host permissions."""
    for name in ("AGENTS.md", ".tum-mcp/course.md", ".tum-mcp/state.json"):
        path = workspace / name
        if (
            path.resolve() != workspace.resolve() / name
            or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected.get(name)
        ):
            raise LabError(f"Frozen exam inputs changed in {name}. Keep edits inside Exam.")
    for root in frozen_roots(workspace, expected):
        prefix = root.relative_to(workspace).as_posix() + "/"
        actual = {}
        for path in root.rglob("*"):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise LabError("Redirected frozen exam input.")
            if path.is_file():
                actual[path.relative_to(workspace).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        if actual != {key: value for key, value in expected.items() if key.startswith(prefix)}:
            raise LabError(f"Frozen exam inputs changed in {prefix} Keep edits inside Exam.")


def stage_scope(workspace: Path, *, review: bool, reservations: int = 0) -> dict:
    """Require a sheet and patterns in one finished batch, without an inherited review."""
    private = workspace / ".tum-mcp"

    def read(name: str) -> dict:
        path = private / name
        if path.resolve() != workspace.resolve() / ".tum-mcp" / name or not path.is_file():
            raise LabError(f"Missing or redirected exam evidence: {name}")
        value = json.loads(path.read_bytes())
        if not isinstance(value, dict):
            raise LabError(f"Invalid exam evidence: {name}")
        return value

    try:
        task = read("task.json")
        batch = task.get("batch")
        if (
            task.get("phase") != "complete"
            or task.get("review_rounds") != int(review)
            or not isinstance(batch, str)
            or not re.fullmatch(r"[\w.-]+", batch)
        ):
            raise LabError("Finish the declared exam task for this stage.")
        items = read(f"batches/{batch}.json")["items"]
        if (
            not isinstance(items, list)
            or "exam/sheet" not in items
            or not any(key.startswith("exam/pattern/") for key in items)
            or not all(
                key == "exam/sheet" or re.fullmatch(r"exam/pattern/[\w.-]+", key) for key in items
            )
        ):
            raise LabError("The exam batch must cover only the sheet and solving patterns.")
        if review:
            loop = read("loop.json")
            last = loop["rounds"][-1]
            if (
                loop["batch"] != batch
                or loop["status"] != "passed"
                or len(loop["rounds"]) != 1
                or not last["closed"]
                or last["gate"] is not True
                or not last["packets"]
                or set(last["packets"]) != set(last["answered"])
                or reservations < len(last["packets"])
            ):
                raise LabError("Finish a fresh checked review of the declared exam batch.")
        elif (private / "loop.json").exists():
            raise LabError("Keep the exam review separate from the draft.")
        return {"batch": batch, "items": sorted(items)}
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise LabError("Invalid exam task or review evidence.") from error


def check_packet_count(workspace: Path, limit: int, *, spent: int = 0) -> None:
    """The single review round includes the original packets and all verification passes."""
    path = workspace / ".tum-mcp/loop.json"
    if not path.resolve().is_relative_to(workspace.resolve()) or not path.is_file():
        raise LabError("Start the local exam review before requesting a packet.")
    try:
        current = json.loads(path.read_bytes())["rounds"][-1]
        packets = current["packets"]
        pending = set(packets).difference(current.get("answered", []))
    except (ValueError, KeyError, TypeError, IndexError) as error:
        raise LabError("Cannot read the exam review packet list.") from error
    # Each retry has already consumed a launch, even if it produced no answer.
    required = max(len(packets), spent + len(pending))
    if required > limit:
        raise LabError(
            f"Exam review requires at least {required} checker launches, limit {limit}. "
            "Stop this stage and record incomplete review. Use a smaller family next round."
        )

"""Inspect the actual local distributions before running the installed consumers."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def exactly_one(directory: Path, pattern: str) -> Path:
    paths = list(directory.glob(pattern))
    require(len(paths) == 1, f"Expected exactly one {pattern} in {directory}")
    return paths[0]


def check_names(names: list[str], expected: set[str]) -> None:
    require(len(names) == len(set(names)), "Duplicate archive member")
    require(
        set(names) == expected, f"Unexpected or missing files: {sorted(set(names) ^ expected)[:8]}"
    )


def check_wheel(data: bytes, version: str, sources: set[str]) -> None:
    metadata = {
        f"tum_mcp-{version}.dist-info/{name}"
        for name in (
            "WHEEL",
            "METADATA",
            "RECORD",
            "entry_points.txt",
            "licenses/LICENSE",
            "licenses/NOTICE",
        )
    }
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        check_names(wheel.namelist(), sources | metadata)
        require(wheel.testzip() is None, "Damaged wheel")
        for path in sources:
            require(
                wheel.read(path) == (ROOT / "src" / path).read_bytes(), f"Stale wheel file {path}"
            )


def inspect_dist(kind: str, directory: Path) -> None:
    package = json.loads((ROOT / "package.json").read_bytes())
    version = package["version"]
    files = set(
        subprocess.check_output(  # noqa: S603
            ["git", "ls-files", "-z"],  # noqa: S607
            cwd=ROOT,
            encoding="utf-8",
        )
        .strip("\0")
        .split("\0")
    )
    files = {p for p in files if not p.startswith(("skill-lab/", "website/"))}
    require(
        not any(p.startswith(("docs/local/", ".omo/", "src/tum_mcp/skill_lab/")) for p in files),
        "Development-only files in release inputs",
    )
    sources = {p.removeprefix("src/") for p in files if p.startswith("src/tum_mcp/")}
    require(
        {"tum_mcp/__init__.py", "tum_mcp/bundled/course_app/site/index.html"} <= sources,
        "Missing package entry points",
    )

    def artifact(pattern):
        path = exactly_one(directory, pattern)
        print(path.name, hashlib.sha256(path.read_bytes()).hexdigest())
        return path

    if kind == "python":
        check_wheel(artifact("*.whl").read_bytes(), version, sources)
        with tarfile.open(artifact("*.tar.gz")) as archive:
            check_names(
                archive.getnames(), {f"tum_mcp-{version}/{p}" for p in files | {"PKG-INFO"}}
            )
            require(all(member.isfile() for member in archive), "Unexpected source archive link")
        return
    require(kind == "npm", "Choose python or npm")
    path = artifact("*.tgz")
    require(path.name == f"jamestesting888-tum-mcp-{version}.tgz", "Wrong npm artifact name")
    with tarfile.open(path) as archive:

        def read(name: str) -> bytes:
            stream = archive.extractfile("package/" + name)
            if stream is None:
                raise ValueError(f"Missing package file {name}")
            return stream.read()

        require(all(member.isfile() for member in archive), "Unexpected package link")
        manifest = json.loads(read("npm/backend/manifest.json"))
        nested = "npm/backend/" + manifest["wheel"]
        require(nested == f"npm/backend/tum_mcp-{version}-py3-none-any.whl", "Wrong embedded wheel")
        entries = set(package["files"]) - {"npm/backend/*.whl"}
        check_names(
            archive.getnames(), {"package/" + p for p in entries | {"package.json", nested}}
        )
        for name in entries | {"package.json"}:
            require(read(name) == (ROOT / name).read_bytes(), f"Stale npm file {name}")
        for name, field in [
            (nested, "wheelSha256"),
            ("npm/backend/requirements.txt", "requirementsSha256"),
        ]:
            require(
                hashlib.sha256(read(name)).hexdigest() == manifest[field], f"Stale digest {name}"
            )
        check_wheel(read(nested), version, sources)


if __name__ == "__main__":
    inspect_dist(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "dist")

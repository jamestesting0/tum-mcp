"""Variants: a copy of the repo at a base plus patches, with its own Python environment."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

from skill_lab import LabError, paths, safety

WORKTREE = "WORKTREE"
VARIANT_PATHS = ("pyproject.toml", "README.md", "LICENSE", "NOTICE", "src/tum_mcp")


@dataclass
class Base:
    ref: str
    patches: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ref": self.ref, "patches": list(self.patches)}

    @classmethod
    def from_dict(cls, value: dict) -> "Base":
        return cls(str(value["ref"]), [str(item) for item in value.get("patches", [])])


def resolve_ref(ref: str) -> str:
    if ref == WORKTREE:
        return WORKTREE
    result = subprocess.run(
        ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
        cwd=paths.REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise LabError(f"Unknown git ref {ref!r}.")
    return result.stdout.strip()


def check_patch(patch: Path) -> list[str]:
    if not patch.is_file():
        raise LabError(f"Patch {patch} does not exist.")
    touched = safety.patch_paths(patch.read_text(encoding="utf-8"))
    if not touched:
        raise LabError(f"Patch {patch} changes no files.")
    outside = [path for path in touched if not path.startswith("src/tum_mcp/")]
    if outside:
        raise LabError("Variants may only change files under src/tum_mcp/: " + ", ".join(outside))
    blocked = safety.guarded(touched)
    if blocked:
        raise LabError(
            "Variants may not change campus, session, install or lab code: " + ", ".join(blocked)
        )
    return touched


def materialize(ref: str, destination: Path) -> None:
    destination.mkdir(parents=True)
    if ref == WORKTREE:
        # The working tree includes new files not yet added to git, but never ignored ones.
        listed = subprocess.run(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                *VARIANT_PATHS,
            ],
            cwd=paths.REPO,
            capture_output=True,
            check=True,
        ).stdout
        for relative in filter(None, listed.decode().split("\0")):
            source = paths.REPO / relative
            if source.is_file():
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        return
    archived = subprocess.run(
        ["git", "archive", "--format=tar", ref, "--", *VARIANT_PATHS],
        cwd=paths.REPO,
        capture_output=True,
        check=False,
    )
    if archived.returncode:
        # Synthetic test repos or older commits may omit optional root files like NOTICE.
        present = subprocess.run(
            ["git", "ls-tree", "--name-only", ref, "--", *VARIANT_PATHS],
            cwd=paths.REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        command = ["git", "archive", "--format=tar", ref]
        if present:
            command += ["--", *present]
        archive = subprocess.run(command, cwd=paths.REPO, capture_output=True, check=True).stdout
    else:
        archive = archived.stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(destination, filter="data")


def apply_patch(patch: Path, repo: Path) -> None:
    check_patch(patch)
    # The variant copy sits inside this repository's .omo/; without a ceiling, git would
    # treat it as a subdirectory of the outer repo and silently skip every path.
    environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(repo.parent)}
    for arguments in ([], ["--reverse", "--check"]):
        result = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", *arguments, str(patch.resolve())],
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode:
            raise LabError(f"Patch {patch.name} did not apply: {result.stderr.strip()[:400]}")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def spec_of(base: Base, patch: Path | None) -> dict:
    chain = [*base.patches, *([str(patch.resolve())] if patch else [])]
    return {"ref": base.ref, "patches": [{"path": p, "sha256": digest(Path(p))} for p in chain]}


def python_of(variant_dir: Path) -> Path:
    return variant_dir / "venv" / "bin" / "python"


def installed_hash(variant_dir: Path) -> str:
    """Fingerprint installed product and bundled skill bytes, excluding interpreter caches."""
    packages = list((variant_dir / "venv" / "lib").glob("python*/site-packages/tum_mcp"))
    if len(packages) != 1 or not packages[0].is_dir():
        raise LabError(
            "The variant has no isolated installed product. Build it with `lab variant`."
        )
    package = packages[0]
    manifest = {
        path.relative_to(package).as_posix(): digest(path)
        for path in sorted(package.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }
    if not manifest:
        raise LabError("The isolated installed product is empty.")
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def create(round_id: str, name: str, base: Base, patch: Path | None = None) -> Path:
    directory = paths.round_dir(round_id) / "variants" / name
    wanted = spec_of(base, patch)
    record = directory / "variant.json"
    if record.is_file():
        existing = json.loads(record.read_text(encoding="utf-8"))
        if existing.get("spec") == wanted and python_of(directory).is_file():
            return directory
        raise LabError(f"Variant {name} already exists with a different base or patch.")
    if directory.exists():
        shutil.rmtree(directory)
    repo = directory / "repo"
    materialize(base.ref, repo)
    for entry in wanted["patches"]:
        apply_patch(Path(entry["path"]), repo)
    subprocess.run(
        ["uv", "venv", "--quiet", "--python", "3.13", str(directory / "venv")], check=True
    )
    python = python_of(directory)
    if sys.platform == "darwin" and python.is_symlink():
        # Seatbelt can follow a direct link to the allowed binary without reading uv's alias.
        target = python.resolve(strict=True)
        if python.readlink() != target:
            python.unlink()
            python.symlink_to(target)
    subprocess.run(
        ["uv", "pip", "install", "--quiet", "--python", str(python), str(repo)],
        check=True,
    )
    record.write_text(
        json.dumps(
            {"name": name, "spec": wanted, "installed_hash": installed_hash(directory)}, indent=2
        ),
        encoding="utf-8",
    )
    return directory


def touched_paths(variant_dir: Path) -> list[str]:
    spec = json.loads((variant_dir / "variant.json").read_text(encoding="utf-8"))["spec"]
    found: set[str] = set()
    for entry in spec["patches"]:
        found.update(safety.patch_paths(Path(entry["path"]).read_text(encoding="utf-8")))
    return sorted(found)


def changed_inputs(before: Path, after: Path) -> list[str]:
    inputs = []
    for directory in (before, after):
        repo = directory / "repo"
        if not (repo / "src").is_dir() or not (repo / "pyproject.toml").is_file():
            raise LabError("Checkpoint comparison requires both materialized variant sources.")
        files = [repo / "pyproject.toml", *(repo / "src").rglob("*")]
        inputs.append({p.relative_to(repo).as_posix(): p for p in files if p.is_file()})
    old, new = inputs
    return sorted(
        name
        for name in old.keys() | new.keys()
        if name not in old or name not in new or old[name].read_bytes() != new[name].read_bytes()
    )

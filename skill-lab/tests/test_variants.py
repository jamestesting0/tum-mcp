import subprocess

import pytest
from skill_lab import LabError, variants

FILE = "src/tum_mcp/bundled/skills/demo/SKILL.md"


def make_patch(tmp_path, path=FILE):
    for side, text in (("a", "line one\n"), ("b", "line one\nline two\n")):
        target = tmp_path / "make" / side / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    diff = subprocess.run(
        ["git", "diff", "--no-index", f"a/{path}", f"b/{path}"],
        cwd=tmp_path / "make",
        capture_output=True,
        text=True,
    ).stdout
    patch = tmp_path / "change.patch"
    patch.write_text(diff.replace("a/a/", "a/").replace("b/b/", "b/"))
    return patch


def test_patch_applies_inside_a_copy_nested_in_another_repository(tmp_path):
    outer = tmp_path / "outer"
    subprocess.run(["git", "init", "-q", str(outer)], check=True)
    repo = outer / ".omo" / "variant" / "repo"
    (repo / FILE).parent.mkdir(parents=True)
    (repo / FILE).write_text("line one\n")
    variants.apply_patch(make_patch(tmp_path), repo)
    assert (repo / FILE).read_text() == "line one\nline two\n"


def test_patches_outside_the_package_or_into_guarded_code_are_refused(tmp_path):
    with pytest.raises(LabError, match="only change files under src/tum_mcp"):
        variants.check_patch(make_patch(tmp_path, "docs/study.md"))
    with pytest.raises(LabError, match="campus, session"):
        variants.check_patch(make_patch(tmp_path, "src/tum_mcp/moodle/service.py"))


def test_materialize_restricts_to_package_pathspecs_and_handles_missing_optional_files(
    tmp_path, monkeypatch
):
    from skill_lab import paths

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for rel, body in (
        ("pyproject.toml", '[project]\nname = "demo"\n'),
        ("LICENSE", "MIT\n"),
        ("src/tum_mcp/__init__.py", "x = 1\n"),
        ("docs/guide.md", "excluded\n"),
        ("website/index.html", "excluded\n"),
    ):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
    git_env = {
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, env=git_env, check=True)
    # Add an untracked package file and an untracked excluded file to test WORKTREE too.
    (repo / "src/tum_mcp/extra.py").write_text("y = 2\n")
    (repo / "tests/ignored.py").parent.mkdir(parents=True)
    (repo / "tests/ignored.py").write_text("excluded\n")

    monkeypatch.setattr(paths, "REPO", repo)

    wt_dest = tmp_path / "out-worktree"
    variants.materialize(variants.WORKTREE, wt_dest)
    wt_files = sorted(p.relative_to(wt_dest).as_posix() for p in wt_dest.rglob("*") if p.is_file())
    assert wt_files == [
        "LICENSE",
        "pyproject.toml",
        "src/tum_mcp/__init__.py",
        "src/tum_mcp/extra.py",
    ]

    ref_dest = tmp_path / "out-head"
    variants.materialize("HEAD", ref_dest)
    ref_files = sorted(
        p.relative_to(ref_dest).as_posix() for p in ref_dest.rglob("*") if p.is_file()
    )
    assert ref_files == ["LICENSE", "pyproject.toml", "src/tum_mcp/__init__.py"]

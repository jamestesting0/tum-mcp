import runpy
from pathlib import Path

import pytest

check = runpy.run_path(str(Path(__file__).parents[2] / "scripts/check_artifacts.py"))


def test_distribution_requires_exactly_one_build(tmp_path):
    one = check["exactly_one"]
    with pytest.raises(ValueError):
        one(tmp_path, "*.tgz")
    first = tmp_path / "a.tgz"
    first.touch()
    assert one(tmp_path, "*.tgz") == first
    (tmp_path / "b.tgz").touch()
    with pytest.raises(ValueError):
        one(tmp_path, "*.tgz")


def test_archive_rejects_missing_extra_and_duplicate_members():
    for paths in [[], ["app", "app"], ["app", "website/demo"], ["app", "tum_mcp/skill_lab/test"]]:
        with pytest.raises(ValueError):
            check["check_names"](paths, {"app"})

"""A trial's fresh video review runs on the host with the trial's own checker command."""

from pathlib import Path

import pytest
from skill_lab.runs import LabError, _render_request


def test_a_fresh_video_review_names_one_stem_and_run(tmp_path: Path) -> None:
    job = {"arguments": ["video-notes", "fresh-review", "course", "01_qubits", "--run",
                         "r-0123abcd"], "cwd": str(tmp_path)}  # fmt: skip
    arguments, cwd = _render_request(job, tmp_path, ["codex", "exec", "{prompt}"])
    assert arguments[:6] == job["arguments"] and arguments[6] == "--command"
    assert cwd == tmp_path.resolve()
    with pytest.raises(LabError):
        _render_request(job | {"arguments": [*job["arguments"], "--host", "claude"]},
                        tmp_path, ["codex"])  # fmt: skip

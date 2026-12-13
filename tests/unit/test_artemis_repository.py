import json
from pathlib import Path

import httpx2
import pytest

from tum_mcp.artemis import Artemis
from tum_mcp.course.sources.repository import (
    import_clone,
    listing,
    read_snapshot,
    select,
    write_snapshot,
)
from tum_mcp.credentials import Credential
from tum_mcp.errors import CampusError
from tum_mcp.settings import Account, Provider
from tum_mcp.transport import API

TEMPLATE, WORK = "a" * 40, "b" * 40
FILES = {
    TEMPLATE: {
        "src/Idle.java": "class Idle {\n    // TODO\n}\n",
        "src/State.java": "abstract class State {}\n",
        "build.gradle": "repositories { maven { url 'https://user:secret@example.org' } }",
        "gradle/wrapper/gradle-wrapper.properties": "distributionUrl=x",
        ".vscode/settings.json": "{}",
        ".gitignore": "build/",
    },
    WORK: {"src/Idle.java": "class Idle { solved(); }\n"},
}


def provider(
    participations: list[dict], history: list[dict] | None = None, initialized: bool = True
) -> tuple[Artemis, list[str]]:
    seen: list[str] = []
    exercise = {
        "id": 11,
        "title": "State",
        "type": "programming",
        "course": {"id": 77},
        "releaseDate": "2020-01-01T00:00:00Z",
        "studentParticipations": participations,
    }
    routes = {
        "/api/core/public/account": {"id": 7, "login": "student"},
        "/api/course/courses/77/exercises-for-overview": {"exercises": [exercise]},
        "/api/exercise/exercises/11/details": {"exercise": exercise},
        "/api/programming/programming-exercise-participations/9/commit-history": history
        or [
            {"hash": WORK, "timestamp": "2026-11-02T10:00:00Z", "author": "me"},
            {"hash": TEMPLATE, "timestamp": "2026-10-01T10:00:00Z", "author": "staff"},
        ],
    }
    for item in participations:
        routes[
            f"/api/programming/programming-exercise-participations/{item['id']}/"
            "student-participation-with-all-results"
        ] = item | ({"initializationDate": "2026-11-01T09:00:00Z"} if initialized else {})

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        seen.append(str(request.url))
        if request.url.path.endswith("/files-content-commit-details"):
            return httpx2.Response(200, json=FILES[request.url.params["commitId"]])
        return httpx2.Response(200, json=routes[request.url.path])

    account = Account(provider=Provider.ARTEMIS, origin="https://artemis.tum.de", principal="7")
    api = API(account, Credential(account_id=account.id), httpx2.MockTransport(handler))
    return Artemis(api), seen


def test_the_template_is_the_commit_artemis_copied_not_the_students_work() -> None:
    artemis, seen = provider([{"id": 9, "testRun": False}])
    commit, files = artemis.template_files(artemis.exercise(77, 11).exercise)
    assert commit == TEMPLATE
    assert files["src/Idle.java"].endswith("// TODO\n}\n")
    assert all("participationId=9" in url for url in seen if "files-content" in url)


def test_an_unstarted_exercise_is_never_started() -> None:
    artemis, seen = provider([])
    with pytest.raises(CampusError, match="not_started"):
        artemis.template_files(artemis.exercise(77, 11).exercise)
    assert not any("programming" in url for url in seen)


def test_the_snapshot_keeps_sources_and_never_lists_their_text(tmp_path: Path) -> None:
    kept, dropped = select(FILES[TEMPLATE])
    assert sorted(kept) == ["src/Idle.java", "src/State.java"]
    assert {item.path for item in dropped} == set(FILES[TEMPLATE]) - set(kept)
    manifest = write_snapshot(tmp_path / "snap", "artemis-11", TEMPLATE, FILES[TEMPLATE])
    assert not (tmp_path / "snap/files/build.gradle").exists()
    shown = json.dumps(listing(*read_snapshot(tmp_path / "snap")))
    assert "secret" not in shown and "TODO" not in shown.replace('"todo"', "")
    assert manifest.files["src/Idle.java"] in shown
    (tmp_path / "snap/files/src/Idle.java").write_text("changed")
    with pytest.raises(CampusError, match="changed"):
        read_snapshot(tmp_path / "snap")


def test_a_repository_beyond_the_editor_is_narrowed_with_include() -> None:
    big = {f"src/F{n}.java": "class F {}\n" for n in range(70)}
    with pytest.raises(CampusError, match="--include"):
        select(big)
    kept, _ = select(big, ("src/F1*.java",))
    assert len(kept) == 11


def test_a_practice_repository_without_a_setup_time_uses_its_only_commit() -> None:
    only = [{"hash": TEMPLATE, "timestamp": "2026-10-01T10:00:00Z", "author": "staff"}]
    artemis, _ = provider([{"id": 9, "testRun": True}], history=only, initialized=False)
    assert artemis.template_files(artemis.exercise(77, 11).exercise)[0] == TEMPLATE
    artemis, _ = provider([{"id": 9, "testRun": True}], initialized=False)
    with pytest.raises(CampusError, match="unclear"):
        artemis.template_files(artemis.exercise(77, 11).exercise)


def test_a_clone_is_snapshotted_without_entering_git(tmp_path: Path) -> None:
    clone, project = tmp_path / "clone", tmp_path / "course"
    for path, text in FILES[TEMPLATE].items():
        (clone / path).parent.mkdir(parents=True, exist_ok=True)
        (clone / path).write_text(text)
    (clone / ".git").mkdir()
    (clone / ".git/config").write_text("url = https://user:secret@example.org/repo.git")
    (project / ".tum-mcp").mkdir(parents=True)
    manifest, files = import_clone(project, clone, 11)
    assert manifest.key == "artemis-11" and sorted(files) == ["src/Idle.java", "src/State.java"]
    assert ".git/config" not in {item.path for item in manifest.dropped}


def test_read_clone_skips_reading_dropped_files_and_preserves_manifest_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.sources.repository import read_clone

    clone, project = tmp_path / "clone", tmp_path / "course"
    (clone / "src").mkdir(parents=True)
    (clone / "src/Main.java").write_text("class Main {}\n", encoding="utf-8")
    (clone / "build.gradle").write_text("plugins {}\n", encoding="utf-8")
    (clone / "node_modules/pkg").mkdir(parents=True)
    (clone / "node_modules/pkg/index.js").write_text("export {};\n", encoding="utf-8")
    (clone / "lib").mkdir()
    (clone / "lib/dep.jar").write_bytes(b"PK\x03\x04binary")
    (project / ".tum-mcp").mkdir(parents=True)

    real_read_text = Path.read_text
    opened: list[str] = []

    def track_read_text(self: Path, *args, **kwargs):
        opened.append(self.name)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track_read_text)
    cloned = read_clone(clone)
    assert opened == ["Main.java"]
    assert cloned["build.gradle"] == ""
    assert cloned["node_modules/pkg/index.js"] == ""
    assert cloned["lib/dep.jar"] == ""
    monkeypatch.undo()

    manifest, files = import_clone(project, clone, 12)
    assert list(files) == ["src/Main.java"]
    dropped = {item.path: item.reason for item in manifest.dropped}
    assert dropped == {
        "build.gradle": "build script or build output",
        "lib/dep.jar": "not a source or text file",
        "node_modules/pkg/index.js": "build script or build output",
    }


def test_snapshot_preserves_crlf_line_endings_and_prevalidates_paths(tmp_path: Path) -> None:
    target = tmp_path / "snap"
    crlf = "class Main {\r\n    int x = 1;\r\n}\r\n"
    write_snapshot(target, "artemis-11", TEMPLATE, {"src/Main.java": crlf})
    manifest, files = read_snapshot(target)
    assert files == {"src/Main.java": crlf}
    assert (target / "files/src/Main.java").read_bytes() == crlf.encode("utf-8")

    # A bad path in a replacement snapshot must fail before deleting the existing snapshot.
    with pytest.raises(CampusError, match="leaves the project"):
        write_snapshot(
            target,
            "artemis-11",
            WORK,
            {"src/Good.java": "class Good {}\n", "/abs/Escape.java": "class Bad {}\n"},
        )
    reloaded_manifest, reloaded_files = read_snapshot(target)
    assert reloaded_manifest == manifest
    assert reloaded_files == {"src/Main.java": crlf}

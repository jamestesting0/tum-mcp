from pathlib import Path

import httpx2
import pytest

from tum_mcp import workspace
from tum_mcp.artemis import Artemis
from tum_mcp.credentials import Credential
from tum_mcp.errors import CampusError
from tum_mcp.settings import Account, Preferences, Provider
from tum_mcp.transport import API

COMMIT = "a" * 40


def provider(
    *,
    sensitive: bool = True,
    wrong_course: bool = False,
    workspace_enabled: bool = True,
    overview: dict | None = None,
    statement: str = "Do the exercise.",
    files: dict[str, bytes] | None = None,
) -> Artemis:
    account = Account(
        provider=Provider.ARTEMIS,
        origin="https://artemis.tum.de",
        principal="7",
        sensitive_reads=sensitive,
        workspace_writes=workspace_enabled,
    )
    participation = {
        "id": 9,
        "testRun": False,
        "repositoryUri": "https://student:never-show-this@artemis.tum.de/git/course/student.git",
        "branch": "main",
        "exercise": {"id": 11},
        "submissions": [
            {
                "id": 8,
                "commitHash": COMMIT,
                "results": [
                    {
                        "id": 6,
                        "completionDate": "2020-01-01T00:00:00Z",
                        "successful": False,
                        "score": 50,
                    }
                ],
            }
        ],
    }
    exercise = {
        "id": 11,
        "title": "Assignment",
        "type": "programming",
        "course": {"id": 88 if wrong_course else 77},
        "releaseDate": "2020-01-01T00:00:00Z",
        "allowOfflineIde": True,
        "problemStatement": statement,
        "studentParticipations": [participation],
    }

    routes = {
        "/api/core/public/account": {"id": 7, "login": "student"},
        "/api/course/courses/77/exercises-for-overview": overview
        if overview is not None
        else {
            "exercises": [exercise, {"id": 12, "title": "Exam", "type": "quiz"}],
        },
        "/api/exercise/exercises/11/details": {"exercise": exercise},
        "/api/assessment/participations/9/results/6/details": [
            {
                "id": 51,
                "text": "test_core",
                "detailText": "Expected 2, received 1",
                "positive": False,
            },
        ],
        "/api/programming/programming-exercise-participations/9/"
        "student-participation-with-all-results": participation,
    }

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        if request.url.path in (files or {}):
            return httpx2.Response(200, content=(files or {})[request.url.path])
        assert request.url.path in routes
        return httpx2.Response(200, json=routes[request.url.path])

    return Artemis(API(account, Credential(account_id=account.id), httpx2.MockTransport(handler)))


def test_feedback_matches_exact_revision_and_mode() -> None:
    # Given a visible completed result for one precise participation/revision.
    artemis = provider(sensitive=False)
    exercise = artemis.exercise(77, 11).exercise
    # When that revision is requested.
    result = artemis.feedback(exercise, "graded", COMMIT)
    # Then the visible failing result is returned, without exposing repository credentials.
    assert result.participation_id == 9
    assert result.submission_id == 8
    assert result.results[0].score == 50
    assert result.results[0].successful is False
    assert result.results[0].feedbacks[0].positive is False
    assert result.state == "completed"
    assert "never-show-this" not in exercise.model_dump_json()


def test_statement_tasks_and_embedded_images_are_read_within_bounds() -> None:
    # Given a statement with graded tasks, one same-origin image, a mislabelled image and
    # images on other hosts or in other formats.
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    statement = (
        "[task][Implement the Controller](<testid>410558</testid>,<testid>410567</testid>)\n"
        "![State chart](/api/core/files/markdown/Markdown_chart.png)\n"
        "![Again](/api/core/files/markdown/Markdown_chart.png)\n"
        "![Fake](/api/core/files/markdown/Markdown_fake.png)\n"
        "![Elsewhere](https://example.com/chart.png) ![Vector](/api/core/files/markdown/a.svg)"
    )
    files = {
        "/api/core/files/markdown/Markdown_chart.png": png,
        "/api/core/files/markdown/Markdown_fake.png": b"<html>",
    }
    artemis = provider(statement=statement, files=files)
    view = artemis.exercise(77, 11)
    # Then the tasks carry their test ids, and only same-origin raster images are listed once.
    assert [(task.name, task.tests) for task in view.tasks] == [
        ("Implement the Controller", ("410558", "410567"))
    ]
    assert [image.path for image in view.images] == list(files)
    # When the images are saved, the real one is kept and the mislabelled one is reported.
    saved = artemis.save_images(view).images
    assert saved[0].saved_path and Path(saved[0].saved_path).read_bytes() == png
    assert saved[1].saved_path is None and saved[1].problem


def test_feedback_rejects_a_different_commit() -> None:
    # Given server feedback for a previous revision.
    artemis = provider()
    exercise = artemis.exercise(77, 11).exercise
    # When a new commit is requested, then it cannot inherit an old result.
    with pytest.raises(CampusError, match="STALE_RESULT"):
        artemis.feedback(exercise, "graded", "b" * 40)


def test_practice_does_not_reuse_graded_participation() -> None:
    # Given an existing graded participation but no practice participation.
    artemis = provider()
    exercise = artemis.exercise(77, 11).exercise
    # When practice is requested, then no hidden start or mode switch occurs.
    with pytest.raises(CampusError, match="ACTION_REQUIRED"):
        artemis.feedback(exercise, "practice", COMMIT)


def test_course_listing_omits_sensitive_records_and_assessments() -> None:
    # Given old local grants for another course, plus participation data and a quiz.
    artemis = provider(sensitive=False)
    artemis.api.account = artemis.api.account.model_copy(update={"courses": (99,)})
    # When released programming exercises are listed.
    result = artemis.exercises(77)
    # Then the public projection excludes both private records and assessments.
    assert [item.id for item in result.exercises] == [11]
    assert result.exercises[0].student_participations is None
    assert result.exercises[0].problem_statement is None
    assert artemis.exercise(77, 11).exercise.student_participations[0].id == 9


def test_overview_accepts_omitted_empty_exercise_list() -> None:
    # Artemis omits its empty exercise set but retains all score summaries.
    response = {
        f"{kind}Scores": {}
        for kind in ("total", "text", "programming", "modeling", "fileUpload", "quiz")
    }
    overview = provider(overview=response).exercises(77)
    assert overview.model_dump(mode="json") == {"exercises": []}


@pytest.mark.parametrize("response", [{}, {"totalScores": {}}, {"exercises": {}}])
def test_overview_rejects_unrecognized_missing_or_malformed_list(response: dict) -> None:
    with pytest.raises(CampusError, match="INVALID_RESPONSE"):
        provider(overview=response).exercises(77)


def test_cross_course_exercise_response_is_rejected() -> None:
    # Given a provider response that changes the exercise's course identity.
    artemis = provider(wrong_course=True)
    # When details are retrieved, then no cross-course content is returned.
    with pytest.raises(CampusError, match="SCOPE_DENIED"):
        artemis.exercise(77, 11)


def test_existing_unrelated_workspace_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given unrelated work already occupying the requested preparation path.
    artemis = provider()
    monkeypatch.setattr(workspace, "preferences", lambda: Preferences(workspace_root=tmp_path))
    existing = tmp_path / "course-77/exercise-11-graded"
    existing.mkdir(parents=True)
    note = existing / "notes.txt"
    note.write_text("Keep my work", encoding="utf-8")
    # When preparation is requested, then it stops before credentials/network cloning.
    with pytest.raises(CampusError, match="WORKSPACE_CONFLICT"):
        workspace.prepare(artemis, artemis.exercise(77, 11), "graded")
    assert note.read_text(encoding="utf-8") == "Keep my work"


def test_course_access_denied_by_server_is_preserved() -> None:
    # Given a connected identity whose server denies this course.
    account = Account(provider=Provider.ARTEMIS, origin="https://artemis.tum.de", principal="7")
    routes = {
        "/api/core/public/account": httpx2.Response(200, json={"id": 7, "login": "student"}),
        "/api/course/courses/77/exercises-for-overview": httpx2.Response(403),
    }
    api = API(
        account,
        Credential(account_id=account.id),
        httpx2.MockTransport(lambda request: routes[request.url.path]),
    )
    # When reading without local grants, then server-side authorization still applies.
    with pytest.raises(CampusError, match="AUTH_REQUIRED"):
        Artemis(api).exercises(77)


def test_read_grants_do_not_authorize_workspace_creation() -> None:
    # Given a read-enabled account without the separate workspace capability.
    artemis = provider(workspace_enabled=False)
    # When direct tool-style preparation bypasses a skill, then no local write occurs.
    with pytest.raises(CampusError, match="ACTION_REQUIRED"):
        workspace.prepare(artemis, artemis.exercise(77, 11), "graded")


def test_concurrent_save_images_preserves_order_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TUM_MCP_DATA_DIR", str(tmp_path))
    png = b"\x89PNG\r\n\x1a\n" + b"a" * 16
    jpg = b"\xff\xd8\xff" + b"b" * 16
    statement = (
        "![One](/api/core/files/markdown/one.png)\n"
        "![Bad](/api/core/files/markdown/bad.png)\n"
        "![Two](/api/core/files/markdown/two.jpg)\n"
    )
    files = {
        "/api/core/files/markdown/one.png": png,
        "/api/core/files/markdown/bad.png": b"not-a-png",
        "/api/core/files/markdown/two.jpg": jpg,
    }
    artemis = provider(statement=statement, files=files)
    view = artemis.exercise(77, 11)
    saved = artemis.save_images(view).images
    assert [img.alt for img in saved] == ["One", "Bad", "Two"]
    assert saved[0].saved_path and Path(saved[0].saved_path).read_bytes() == png
    assert saved[1].saved_path is None and saved[1].problem == "Not the image it names."
    assert saved[2].saved_path and Path(saved[2].saved_path).read_bytes() == jpg


@pytest.mark.parametrize("count", [19, 20, 21])
def test_distinct_omitted_images(count):
    links = [f"![a](/api/core/files/markdown/{n}.png)" for n in range(count)]
    view = provider(statement=" ".join(links + links[:2])).exercise(77, 11)
    assert len(view.images) == min(count, 20)
    assert view.omitted_images == max(count - 20, 0)

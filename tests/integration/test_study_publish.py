import json
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event
from typing import Literal, assert_never

import pytest
from documents import content_file
from filelock import FileLock, Timeout
from study_publish_fixture import GitHubFixture
from test_course_tasks import task_project as task_project
from test_preparation_workflow import write
from test_review_loop import answer, check_all, packets
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.app import github as study_github
from tum_mcp.course.app import preview_launch, publish_site
from tum_mcp.course.app import publish as study_publish
from tum_mcp.course.app.build import RETIRED_TEMPLATE_FILES, build
from tum_mcp.course.app.publish_models import load_publication
from tum_mcp.course.app.publish_site import MARKER, SITE_FILES, blob_sha
from tum_mcp.course.checks import batch
from tum_mcp.course.project.store import load_state
from tum_mcp.course.review import loop
from tum_mcp.errors import CampusError, Code


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHubFixture:
    fixture = GitHubFixture()
    monkeypatch.setattr(study_github.shutil, "which", lambda name: "/synthetic/gh")
    monkeypatch.setattr(study_github.subprocess, "run", fixture.run)
    monkeypatch.setenv("GH_DEBUG", "api")
    return fixture


@pytest.fixture(autouse=True)
def reviewed(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Upload tests treat the review gate as passed; the draft tests keep the real gate."""
    if "draft" not in request.node.name:
        monkeypatch.setattr(study_publish, "unreviewed", lambda root: [])


def test_a_draft_build_stays_local_until_the_review_gate_passes(
    task_project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = task_project
    study = content_file(project, "study")
    content = json.loads(study.read_bytes())
    (graphs,) = (unit for unit in content["units"] if unit["key"] == "graphs")
    study.write_text(json.dumps(content | {"units": [graphs]}))
    content_file(project, "exam").write_text(
        json.dumps(
            {
                "course_key": content["course_key"],
                "topics": [{"key": "graphs", "title": "Graphs", "order": 1}],
                "concepts": [
                    {
                        "key": "degree",
                        "topic": "graphs",
                        "title": "Vertex degree",
                        "kind": "definition",
                        "line": "The degree counts the edge ends at a vertex.",
                        "basis": "emphasized",
                        "units": ["graphs"],
                        "sources": graphs["sources"],
                    }
                ],
            },
        )
    )
    ledger_path = project / ".tum-mcp/coverage.json"
    ledger = json.loads(ledger_path.read_bytes())
    ledger["sources"][0]["exam"] = [
        {"key": "degree", "text": "Define vertex degree.", "locator": "2", "concepts": ["degree"]}
    ]
    ledger["sources"].extend(
        {
            "source": entry.resource.key,
            "status": {"checked_at": "2026-11-06"},
            "exam": [
                {
                    "key": f"outside-{entry.resource.key}",
                    "text": entry.resource.title,
                    "locator": "Listing",
                    "status": "out_of_scope",
                    "note": "This batch covers vertex degree only.",
                }
            ],
        }
        for entry in load_state(project).resources
        if entry.resource.key != "graphs"
    )
    write(ledger_path, ledger)
    request_path = project / ".tum-mcp/batches/selected.json"
    request = batch.Batch.model_validate_json(request_path.read_bytes())
    request = request.model_copy(update={"items": (*request.items, "exam/sheet")})
    _ = request_path.write_text(request.model_dump_json())
    monkeypatch.setattr(batch, "_browser_problems", lambda *args: [])
    first = first_publish(project)
    assert first.exit_code == 0, first.output or repr(first.exception)
    baseline = load_publication(project)
    assert baseline is not None
    repository = baseline.repository
    change_lesson(project)
    _ = build(project, publish=False)

    assert study_publish.unreviewed(project) == ["course", "exam/sheet", "study/graphs"]
    _ = loop.start(project, budget=2, batch="selected")
    for packet in packets(project, loop.next_round(project)):
        if packet["profile"] != "exam-sheet":
            _ = loop.record(project, answer(packet), "fresh")
    assert loop.close_round(project, incomplete=True)["status"] == "running"
    requests, commits = len(github.requests), len(github.commits)
    held = build(project).publication
    assert held is not None and held.status == "held"
    assert study_publish.unreviewed(project) == ["exam/sheet"]
    assert len(github.requests) == requests

    _ = check_all(project)
    assert loop.close_round(project)["status"] == "passed"
    published = build(project).publication
    assert published is not None and published.status == "deployed"
    assert len(github.commits) == commits + 1
    assert b"Updated synthetic lesson" in github.files(repository)["data.mjs"]

    revised = request.model_copy(
        update={"request": request.request + " Also explain why loops contribute twice."}
    )
    _ = request_path.write_text(revised.model_dump_json())
    change_lesson(project)
    requests = len(github.requests)
    reopened = build(project).publication
    assert reopened is not None and reopened.status == "held"
    assert study_publish.unreviewed(project) == ["course", "exam/sheet", "study/graphs"]
    assert len(github.requests) == requests


def test_a_draft_is_published_anyway_on_explicit_sync(project: Path, github: GitHubFixture) -> None:
    assert first_publish(project).exit_code == 0
    change_lesson(project)
    commits = len(github.commits)
    held = build(project).publication
    assert held is not None and held.status == "held"
    result = CliRunner().invoke(app, ["study", "publish", "sync", str(project)])
    assert result.exit_code == 0, result.output
    assert len(github.commits) == commits + 1


def first_publish(project: Path, *options: str):
    return CliRunner().invoke(
        app,
        [
            "study",
            "publish",
            "--project",
            str(project),
            "--public-site",
            "--wait-seconds",
            "0",
            *options,
        ],
    )


# Binary, so each file travels as its own uploaded blob.
MEDIA = {f"videos/tracks/0{index}_topic.mp4": bytes([index, 255]) * 64 for index in range(1, 4)}


def install_media(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]) -> None:
    from tum_mcp.course.app import publish_cli

    monkeypatch.setattr(publish_site, "media_files", lambda root: dict(files))
    monkeypatch.setattr(study_publish, "installed", lambda root: bool(files))
    monkeypatch.setattr(publish_cli, "installed", lambda root: bool(files))


def change_lesson(project: Path) -> None:
    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    content["introduction"] += " Updated synthetic lesson."
    path.write_text(json.dumps(content), encoding="utf-8")


def test_proposal_has_no_uploads_or_authentication(project: Path, github: GitHubFixture) -> None:
    # Given a local study website without publication consent.
    # When the agent asks for the publication proposal.
    result = CliRunner().invoke(app, ["study", "publish", "--project", str(project)])
    # Then it shows the privacy boundary without contacting GitHub or creating settings.
    assert result.exit_code == 0, result.output
    proposal = json.loads(result.output)
    assert proposal["repository_visibility"] == "private"
    assert proposal["website_visibility"] == "public"
    assert proposal["suggested_name"].startswith("study-algorithms-graphs-")
    assert github.requests == [] and not (project / ".tum-mcp/github.json").exists()


def test_full_app_publication_requires_renewed_consent_for_selective_settings(
    exercise_project: Path, github: GitHubFixture
) -> None:
    root = exercise_project
    assert first_publish(root).exit_code == 0
    before = load_publication(root)
    assert before.schema_version == 3
    assert b"sample-relaxation" in github.files(before.repository)["data.mjs"]
    saved = root / ".tum-mcp/github.json"
    old = json.loads(saved.read_bytes())
    old.update(schema_version=1, include_exercises=False, include_lectures=False)
    saved.write_text(json.dumps(old))
    requests = len(github.requests)
    assert build(root).publication.status == "failed"
    assert len(github.requests) == requests
    unapproved = CliRunner().invoke(
        app, ["study", "publish", "--project", str(root), "--wait-seconds", "0"]
    )
    assert unapproved.exit_code != 0
    assert len(github.requests) == requests
    assert first_publish(root).exit_code == 0
    after = load_publication(root)
    assert after.schema_version == 3
    assert (after.repository, after.branch, after.hosted_url) == (
        before.repository,
        before.branch,
        before.hosted_url,
    )
    assert b"sample-relaxation" in github.files(after.repository)["data.mjs"]
    assert len(github.repositories) == 1


def test_first_publication_exports_only_the_site(project: Path, github: GitHubFixture) -> None:
    # Given private source, comment and arbitrary files alongside the generated app.
    (project / "app/private.txt").write_text("synthetic-private-original", encoding="utf-8")
    (project / ".tum-mcp/comments.json").write_text("synthetic-local-comment", encoding="utf-8")
    (project / ".env").write_text("synthetic-credential-file", encoding="utf-8")
    # When public site publication is explicitly authorized.
    result = first_publish(project)
    # Then the private repository contains only the site and its ownership marker.
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    files = github.files(receipt["repository"])
    assert set(files) == {*SITE_FILES, MARKER, "README.md"}
    assert all(b"synthetic-private-original" not in value for value in files.values())
    assert b"data.hosted = true" in files["data.mjs"]
    assert b"data.hosted" not in (project / "app/data.mjs").read_bytes()
    creation = next(request for request in github.requests if request.endpoint == "user/repos")
    assert creation.body["private"] is True
    saved = load_publication(project)
    assert saved.commit == saved.deployed_commit == receipt["commit"]
    assert saved.hosted_url == receipt["hosted_url"]


def test_build_updates_the_same_repository_and_unchanged_build_is_local(
    project: Path,
    github: GitHubFixture,
) -> None:
    # Given a verified publication and an edited local lesson.
    assert first_publish(project).exit_code == 0
    before = load_publication(project)
    change_lesson(project)
    # When the normal build command runs.
    result = CliRunner().invoke(app, ["study", "build", str(project)])
    # Then the same repository and URL advance once, and a repeat requires no API calls.
    assert result.exit_code == 0, result.output
    after = load_publication(project)
    assert after.repository == before.repository and after.hosted_url == before.hosted_url
    assert after.commit != before.commit and after.commit == after.deployed_commit
    assert len(github.repositories) == 1
    count = len(github.requests)
    repeated = build(project)
    assert repeated.publication.status == "unchanged" and len(github.requests) == count


def test_concurrent_publish_cannot_restore_an_older_prepared_snapshot(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tum_mcp.course.app import publish as study_publish

    assert first_publish(project).exit_code == 0
    repository = load_publication(project).repository
    captured, release = Event(), Event()
    prepare = study_publish.build_for_publication

    def pause_first_snapshot(root: Path, **options: bool) -> dict[str, bytes]:
        site = prepare(root, **options)
        if not captured.is_set():
            captured.set()
            assert release.wait(10), "The competing publisher did not release the first snapshot."
        return site

    def newer_publish():
        try:
            with FileLock(str(project / ".tum-mcp/publish.lock"), timeout=0):
                pass
        except Timeout:
            release.set()
        try:
            return study_publish.publish(project, wait_seconds=0)
        finally:
            release.set()

    monkeypatch.setattr(study_publish, "build_for_publication", pause_first_snapshot)
    change_lesson(project)
    with ThreadPoolExecutor(max_workers=2) as workers:
        older = workers.submit(first_publish, project)
        assert captured.wait(10), "The first publisher did not prepare its snapshot."
        path = content_file(project, "study")
        content = json.loads(path.read_bytes())
        content["introduction"] += " NEWEST_PUBLIC_CONTENT"
        path.write_text(json.dumps(content))
        newer = workers.submit(newer_publish)
        assert older.result(timeout=20).exit_code == 0
        assert newer.result(timeout=20).status == "deployed"
    assert b"NEWEST_PUBLIC_CONTENT" in github.files(repository)["data.mjs"]


@pytest.mark.parametrize("retired", [RETIRED_TEMPLATE_FILES[0], "reading.mjs"])
def test_retired_template_files_leave_an_older_publication(
    project: Path, github: GitHubFixture, retired: str
) -> None:
    # Given a site published while the template still shipped a now-retired file.
    assert first_publish(project).exit_code == 0
    repository = load_publication(project).repository
    github.edit(repository, retired, b"synthetic retired font")
    marker = json.loads(github.files(repository)[MARKER])
    marker["files"][retired] = blob_sha(b"synthetic retired font")
    github.edit(repository, MARKER, json.dumps(marker, indent=2).encode())
    change_lesson(project)
    # When the next build updates the configured site.
    result = build(project)
    # Then the update succeeds and removes the retired file and its marker entry.
    assert result.publication.status == "deployed", result.publication
    files = github.files(repository)
    assert retired not in files
    assert retired not in json.loads(files[MARKER])["files"]


def test_study_refresh_keeps_the_hosted_site_untouched(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert first_publish(project).exit_code == 0
    publication = load_publication(project)
    assert publication.auto_sync
    before = github.files(publication.repository)
    change_lesson(project)

    monkeypatch.chdir(project)
    refreshed = CliRunner().invoke(app, ["study", "refresh"])
    assert refreshed.exit_code == 0, refreshed.output
    assert b"Updated synthetic lesson." in (project / "app/data.mjs").read_bytes()
    assert github.files(publication.repository) == before


@pytest.mark.parametrize("pending", ["build", "old_commit", "checks", "workflow"])
def test_pending_deployment_retries_without_duplicate_commits(
    project: Path,
    github: GitHubFixture,
    pending: Literal["build", "old_commit", "checks", "workflow"],
) -> None:
    # Given a build or check that has not completed for the uploaded commit.
    match pending:
        case "build":
            github.build_status = "building"
        case "old_commit":
            github.build_commit = "0" * 40
        case "checks":
            github.check_status = "in_progress"
        case "workflow":
            github.workflow_status = "queued"
        case unreachable:
            assert_never(unreachable)
    # When the first publication uploads its site.
    result = first_publish(project)
    # Then it remains explicitly pending and a later retry verifies the same commit.
    assert result.exit_code == 2, result.output
    assert json.loads(result.output)["status"] == "pending"
    pending_publication = load_publication(project)
    assert pending_publication.deployed_commit is None
    commits = len(github.commits)
    github.build_status, github.build_commit, github.check_status = "built", None, "completed"
    github.workflow_status = "completed"
    retry = CliRunner().invoke(
        app, ["study", "publish", "sync", str(project), "--wait-seconds", "0"]
    )
    assert retry.exit_code == 0, retry.output
    assert len(github.commits) == commits
    assert load_publication(project).deployed_commit == pending_publication.commit


def test_free_plan_publishes_from_a_new_public_repository(
    project: Path,
    github: GitHubFixture,
) -> None:
    # Given an account whose plan serves Pages only from public repositories.
    github.plan_eligible = False
    # Public site consent alone leaves repository history private.
    refused = first_publish(project)
    assert "--allow-public-repository" in str(refused.exception)
    assert all(remote["private"] for remote in github.repositories.values())
    assert not any(r.method == "PATCH" for r in github.requests)
    result = first_publish(project, "--allow-public-repository")
    # Then the new repository turns public before any site file is uploaded, and stays so.
    assert result.exit_code == 0, result.output
    [(name, remote)] = github.repositories.items()
    assert remote["private"] is False and name in github.pages
    switched = next(i for i, r in enumerate(github.requests) if r.method == "PATCH")
    first_blob = next(i for i, r in enumerate(github.requests) if r.endpoint.endswith("/git/trees"))
    assert switched < first_blob
    saved = load_publication(project)
    assert saved.repository_visibility == "public" and saved.deployed_commit == saved.commit
    change_lesson(project)
    assert build(project).publication.status == "deployed"


@pytest.mark.parametrize("drift", ["head", "identity"])
def test_public_fallback_requires_the_same_untouched_repository(project, github, drift):
    github.plan_eligible = False
    assert first_publish(project).exit_code != 0
    name = next(iter(github.repositories))
    if drift == "head":
        github.edit(name, "extra.txt", b"unrelated")
    else:
        github.repositories[name]["id"] += 1
    assert first_publish(project, "--allow-public-repository").exit_code != 0
    assert github.repositories[name]["private"]
    assert not any(r.method == "PATCH" for r in github.requests)


@pytest.mark.parametrize("applied", [True, False])
def test_interrupted_visibility_reconciles_either_outcome(project, github, monkeypatch, applied):
    github.plan_eligible = False
    respond = github.respond

    def interrupt(method, endpoint, body):
        if method == "PATCH":
            if applied:
                respond(method, endpoint, body)
            return 500, {}
        return respond(method, endpoint, body)

    with monkeypatch.context() as patch:
        patch.setattr(github, "respond", interrupt)
        assert first_publish(project, "--allow-public-repository").exit_code != 0
    assert first_publish(project, "--allow-public-repository").exit_code == 0
    assert len(github.repositories) == 1
    assert load_publication(project).repository_visibility == "public"


def test_an_organization_repository_never_turns_public(
    project: Path,
    github: GitHubFixture,
) -> None:
    # Given an organization repository on a plan without private Pages.
    github.plan_eligible = False
    # When publication reaches the Pages step.
    result = first_publish(project, "--repository", "synthetic-org/course-site")
    # Then it stops with a plan message and the repository stays private.
    assert isinstance(result.exception, CampusError)
    assert "plan" in str(result.exception)
    assert "synthetic-private-value" not in str(result.exception)
    assert github.repositories["synthetic-org/course-site"]["private"] is True
    assert not any(request.method == "PATCH" for request in github.requests)


def test_large_uploads_continue_across_bounded_calls(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given installed media and a time budget that lets each call start one upload.
    install_media(monkeypatch, MEDIA)
    monkeypatch.setattr(publish_site, "UPLOAD_SECONDS", -1)
    # When the first publication runs, the site stays unchanged until every blob is there.
    first = first_publish(project)
    assert first.exit_code == 2, first.output
    assert json.loads(first.output)["status"] == "uploading"
    repository = load_publication(project).repository
    assert set(github.files(repository)) == {"README.md"}
    sync = ["study", "publish", "sync", str(project), "--wait-seconds", "0"]
    statuses = []
    while not statuses or statuses[-1] == "uploading":
        assert len(statuses) < 100, statuses
        statuses.append(json.loads(CliRunner().invoke(app, sync).output)["status"])
    # Then each call sends new blobs only, and one commit carries the whole site.
    assert statuses[-1] == "deployed", statuses
    files = github.files(repository)
    assert all(files[name] == value for name, value in MEDIA.items())
    posts = [r for r in github.requests if r.endpoint.endswith("/git/blobs")]
    assert len(posts) == len(github.blobs)
    assert sum(1 for r in github.requests if r.endpoint.endswith("/git/commits")) == 1


def test_a_dropped_upload_resumes_without_resending(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a connection that drops after two of the media uploads.
    install_media(monkeypatch, MEDIA)
    github.upload_limit = 2
    failed = first_publish(project)
    assert isinstance(failed.exception, CampusError) and failed.exception.code == Code.OFFLINE
    sent = dict(github.blobs)
    # When the student retries.
    github.upload_limit = None
    retry = CliRunner().invoke(app, ["study", "publish", "sync", str(project)])
    # Then the blobs that arrived are not sent again and the site is complete.
    assert retry.exit_code == 0, retry.output
    posts = [r for r in github.requests if r.endpoint.endswith("/git/blobs")]
    assert len(sent) == 2 and len(github.blobs) > len(sent)
    assert len(posts) == len(github.blobs) + 1  # the dropped request
    assert set(MEDIA) <= set(github.files(load_publication(project).repository))


def test_an_earlier_site_adds_media_only_when_asked(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a site published before media could be published.
    install_media(monkeypatch, {})
    assert first_publish(project).exit_code == 0
    saved = project / ".tum-mcp/github.json"
    settings = json.loads(saved.read_bytes())
    settings["schema_version"] = 2
    saved.write_text(json.dumps(settings))
    repository = load_publication(project).repository
    # When videos are installed and the next build publishes.
    install_media(monkeypatch, MEDIA)
    change_lesson(project)
    held = build(project).publication
    # Then the site updates without media and says why.
    assert held.status == "deployed" and "stay local" in held.message
    assert not set(MEDIA) & set(github.files(repository))
    # And an explicit publish request adds them.
    assert first_publish(project).exit_code == 0
    assert load_publication(project).schema_version == 3
    assert set(MEDIA) <= set(github.files(repository))


def test_automatic_sync_keeps_a_paused_site(project: Path, github: GitHubFixture) -> None:
    assert first_publish(project).exit_code == 0
    assert CliRunner().invoke(app, ["study", "publish", "pause", str(project)]).exit_code == 0
    change_lesson(project)
    _ = build(project, publish=False)
    count = len(github.requests)
    result = CliRunner().invoke(app, ["study", "publish", "sync", str(project), "--automatic"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "paused"
    assert len(github.requests) == count


def test_oversized_media_stops_before_any_upload(
    project: Path, github: GitHubFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_media(monkeypatch, MEDIA)
    monkeypatch.setattr(publish_site, "FILE_BUDGET", 100)
    result = first_publish(project)
    assert isinstance(result.exception, CampusError)
    assert "videos/tracks/01_topic.mp4" in str(result.exception)
    assert github.requests == []


def test_lost_creation_response_reuses_the_chosen_repository(
    project: Path,
    github: GitHubFixture,
) -> None:
    # Given a successful GitHub creation whose response never reaches the client.
    github.lose_creation_response = True
    # When setup is interrupted, then retried with the same publication request.
    first = first_publish(project)
    retry = first_publish(project)
    # Then the saved creation intent prevents another repository being created.
    assert isinstance(first.exception, CampusError) and first.exception.code == Code.OFFLINE
    assert retry.exit_code == 0, retry.output
    assert len(github.repositories) == 1
    assert not (project / ".tum-mcp/github-setup.json").exists()


def test_remote_edits_are_not_overwritten(project: Path, github: GitHubFixture) -> None:
    # Given a manually edited generated file and a new local lesson.
    assert first_publish(project).exit_code == 0
    repository = load_publication(project).repository
    github.edit(repository, "styles.css", b"Manual remote changes")
    change_lesson(project)
    # When automatic publication runs after the local build.
    result = build(project)
    # Then it keeps both local work and the remote edit for review.
    assert result.publication.status == "failed"
    assert result.publication.message.startswith("WORKSPACE_CONFLICT")
    assert github.files(repository)["styles.css"] == b"Manual remote changes"
    assert b"Updated synthetic lesson" in (project / "app/data.mjs").read_bytes()


def test_explicit_sync_rechecks_an_unchanged_site(project: Path, github: GitHubFixture) -> None:
    # Given a verified site whose Pages configuration was removed externally.
    assert first_publish(project).exit_code == 0
    repository = load_publication(project).repository
    del github.pages[repository]
    commits = len(github.commits)
    # When the user explicitly requests publication recovery.
    result = CliRunner().invoke(app, ["study", "publish", "sync", str(project)])
    # Then Pages is restored and verified without another content commit.
    assert result.exit_code == 0, result.output
    assert repository in github.pages and len(github.commits) == commits


def test_concurrent_remote_commit_is_rejected(project: Path, github: GitHubFixture) -> None:
    # Given a publication and a competing commit during the next upload.
    assert first_publish(project).exit_code == 0
    repository = load_publication(project).repository
    github.concurrent_push = True
    change_lesson(project)
    # When the generated commit attempts to advance the remote branch.
    result = build(project)
    # Then optimistic publishing preserves the competing change and reports failure.
    assert result.publication.status == "failed"
    assert github.files(repository)["README.md"] == b"Concurrent remote edit"
    assert b"Updated synthetic lesson" not in github.files(repository)["data.mjs"]


def test_failed_authentication_never_prints_cli_stderr(
    project: Path, github: GitHubFixture
) -> None:
    # Given a GitHub authentication failure containing a synthetic sensitive value.
    github.authentication = False
    # When setup checks the authenticated account.
    result = first_publish(project)
    # Then errors give a login hint without echoing captured CLI output.
    assert isinstance(result.exception, CampusError) and result.exception.code == Code.AUTH_REQUIRED
    assert "synthetic-private-value" not in result.output + str(result.exception)
    assert github.repositories == {}


def test_name_collision_uses_a_stable_suffix(project: Path, github: GitHubFixture) -> None:
    # Given an unrelated repository occupying the proposed name.
    from tum_mcp.course.app.publish_models import course_identity, repository_name
    from tum_mcp.course.project.store import load_state

    course = load_state(project).course
    occupied = f"student/{repository_name(course)}"
    original = github.create(occupied)
    # When default-name publication is requested.
    result = first_publish(project)
    # Then a deterministic alternative is chosen and the occupied repository is untouched.
    assert result.exit_code == 0, result.output
    assert load_publication(project).repository == occupied + "-" + course_identity(course)[:8]
    assert github.repositories[occupied] == original and len(github.files(occupied)) == 1


def test_paused_and_local_only_builds_do_not_upload(project: Path, github: GitHubFixture) -> None:
    # Given a configured site with automatic uploads paused.
    assert first_publish(project).exit_code == 0
    assert CliRunner().invoke(app, ["study", "publish", "pause", str(project)]).exit_code == 0
    change_lesson(project)
    count = len(github.requests)
    # When the user builds locally and later opts out of publishing one resumed build.
    result = build(project)
    assert CliRunner().invoke(app, ["study", "publish", "resume", str(project)]).exit_code == 0
    local = CliRunner().invoke(app, ["study", "build", str(project), "--local-only"])
    # Then both local builds remain usable without an upload.
    assert result.publication.status == "paused" and local.exit_code == 0
    assert len(github.requests) == count


def test_launcher_shows_local_hosted_and_repository_links(
    project: Path,
    github: GitHubFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given a published course, with local browser activation isolated.
    assert first_publish(project).exit_code == 0
    saved = load_publication(project)
    monkeypatch.chdir(project)
    monkeypatch.setattr(preview_launch, "_open_browser", lambda url: True)

    def stop(server: ThreadingHTTPServer) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", stop)
    count = len(github.requests)
    # When the user starts their normal study session.
    result = CliRunner().invoke(app, ["study", "--port", "0"])
    # Then all links are available without authenticating or republishing.
    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:" in result.output and saved.hosted_url in result.output
    assert f"https://github.com/{saved.repository}" in result.output
    assert len(github.requests) == count

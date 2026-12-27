"""Explicit first publication, then incremental publishing after configured study builds."""

import time
from pathlib import Path
from urllib.parse import quote

from filelock import FileLock

from tum_mcp.course.app.github import Account, GitHub, Head, Pages, PagesPlanRequired, Repository
from tum_mcp.course.app.publish_checks import create_pages, deployed, verify_pages
from tum_mcp.course.app.publish_media import installed
from tum_mcp.course.app.publish_models import (
    SETUP,
    Publication,
    PublicationSetup,
    PublishReport,
    RepositoryName,
    course_identity,
    load_publication,
    load_setup,
    repository_name,
    save_publication,
)
from tum_mcp.course.app.publish_site import Uploading, commit_site, export_site, site_digest
from tum_mcp.course.project.store import (
    Write,
    apply,
    load_state,
    private_name,
    private_path,
    read_bytes,
)
from tum_mcp.errors import CampusError, Code


def _head(github: GitHub, remote: Repository) -> str:
    branch = quote(remote.default_branch, safe="")
    return github.require(f"repos/{remote.full_name}/git/ref/heads/{branch}", Head).object.sha


def _save_setup(root: Path, setup: PublicationSetup) -> None:
    apply(
        root,
        (
            Write(
                private_name(root, SETUP),
                read_bytes(private_path(root, SETUP)),
                setup.model_dump_json().encode(),
            ),
        ),
    )


def configure(
    root: Path,
    *,
    repository: str | None = None,
    site: dict[str, bytes] | None = None,
    consent: bool = True,
    allow_public_repository: bool = False,
) -> Publication:
    """Create the repository only after the caller explicitly requests a public site.

    `consent` is that request: it moves saved settings to the current scope (schema 3,
    including Video and Audio Notes). A plain rerun keeps the saved scope.
    """
    from pydantic import TypeAdapter, ValidationError

    root = root.expanduser().resolve()
    with FileLock(str(private_path(root, "publish.lock")), is_singleton=True):
        previous = load_publication(root)
        if previous is not None:
            if repository is not None and repository.casefold() != previous.repository.casefold():
                raise CampusError(
                    Code.WORKSPACE_CONFLICT, "This course already has a publishing repository."
                )
            if consent and previous.schema_version != 3:
                previous = previous.model_copy(update={"schema_version": 3})
                save_publication(root, previous)
            return previous
        interrupted = load_setup(root)
        if (
            interrupted is not None
            and repository is not None
            and interrupted.repository.casefold() != repository.casefold()
        ):
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                "Resume the interrupted repository setup before choosing another name.",
            )
        with FileLock(str(private_path(root, "update.lock"))):
            course = load_state(root).course
            if site is None:
                site = export_site(root)
        github = GitHub.discover()
        account = github.require("user", Account)
        chosen = (
            interrupted.repository
            if interrupted
            else repository or f"{account.login}/{repository_name(course)}"
        )
        try:
            chosen = TypeAdapter(RepositoryName).validate_python(chosen)
        except ValidationError:
            raise CampusError(
                Code.ACTION_REQUIRED, "Use a GitHub repository in OWNER/NAME form."
            ) from None
        remote = github.api(f"repos/{chosen}", Repository, missing_ok=True)
        # A saved name alone does not establish ownership of a repository.
        setup = interrupted
        if remote is not None and repository is None and interrupted is None:
            owner, name = chosen.split("/")
            chosen = f"{owner}/{name[:91].rstrip('-')}-{course_identity(course)[:8]}"
            remote = github.api(f"repos/{chosen}", Repository, missing_ok=True)
            if remote is not None:
                raise CampusError(
                    Code.WORKSPACE_CONFLICT,
                    "The generated repository name is occupied; choose --repository OWNER/NAME.",
                )
        if remote is None:
            owner, name = chosen.split("/")
            setup = PublicationSetup(
                course_identity=course_identity(course),
                repository=chosen,
                public_site=True,
            )
            _save_setup(root, setup)
            endpoint = (
                "user/repos"
                if owner.casefold() == account.login.casefold()
                else f"orgs/{owner}/repos"
            )
            remote = github.require(
                endpoint,
                Repository,
                method="POST",
                payload={
                    "name": name,
                    "private": True,
                    "auto_init": True,
                    "description": "Generated course study website",
                },
            )
            if (
                remote.private
                and remote.id is not None
                and remote.full_name.casefold() == chosen.casefold()
            ):
                setup = setup.model_copy(
                    update={"created_id": remote.id, "initial_head": _head(github, remote)}
                )
                _save_setup(root, setup)
        visibility = setup.repository_visibility if setup else "private"
        if (
            interrupted
            and setup
            and setup.created_id is not None
            and (remote.id != setup.created_id or _head(github, remote) != setup.initial_head)
        ):
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                "The setup repository or its history changed. Review it before publishing.",
            )
        if visibility == "public":
            if not (setup and setup.created_id and consent and allow_public_repository):
                raise CampusError(
                    Code.ACTION_REQUIRED,
                    "Review the interrupted public repository setup before continuing "
                    "with --public-site --allow-public-repository.",
                )
            # A visibility request may have failed before GitHub changed anything.
            if remote.private:
                visibility = "private"
        if (
            remote.private != (visibility == "private")
            or remote.full_name.casefold() != chosen.casefold()
        ):
            raise CampusError(
                Code.SCOPE_DENIED, f"Publishing requires the chosen {visibility} repository."
            )
        if github.api(f"repos/{remote.full_name}/pages", Pages, missing_ok=True) is None:
            draft = Publication(
                course_identity=course_identity(course),
                repository=remote.full_name,
                branch=remote.default_branch,
                commit="0" * 40,
                public_site=True,
            )
            try:
                _ = create_pages(github, draft)
            except PagesPlanRequired:
                owner = remote.full_name.split("/")[0]
                if (
                    not remote.private
                    or not setup
                    or not setup.created_id
                    or owner.casefold() != account.login.casefold()
                ):
                    raise
                if not (consent and allow_public_repository):
                    raise CampusError(
                        Code.ACTION_REQUIRED,
                        "This plan requires a public repository for Pages. "
                        "To expose its history too, "
                        "rerun with --public-site --allow-public-repository.",
                    ) from None
                if _head(github, remote) != setup.initial_head:
                    raise CampusError(
                        Code.WORKSPACE_CONFLICT, "Repository history changed before publication."
                    ) from None
                visibility = "public"
                _save_setup(root, setup.model_copy(update={"repository_visibility": visibility}))
                remote = github.require(
                    f"repos/{remote.full_name}",
                    Repository,
                    method="PATCH",
                    payload={"visibility": "public"},
                )
                if (
                    remote.private
                    or remote.id != setup.created_id
                    or remote.full_name.casefold() != chosen.casefold()
                ):
                    raise CampusError(
                        Code.INVALID_RESPONSE, "GitHub did not make the repository public."
                    ) from None
                _ = create_pages(github, draft)
        head = github.require(
            f"repos/{remote.full_name}/git/ref/heads/{quote(remote.default_branch, safe='')}", Head
        )
        publication = Publication(
            course_identity=course_identity(course),
            repository=remote.full_name,
            branch=remote.default_branch,
            commit=head.object.sha,
            public_site=True,
            repository_visibility=visibility,
            schema_version=3,
        )
        # Save before uploading: an interrupted setup retries the same repository.
        save_publication(root, publication)
        private_path(root, SETUP).unlink(missing_ok=True)
        return publication


def publish(
    root: Path,
    *,
    wait_seconds: int = 60,
    rebuild: bool = True,
    verify_unchanged: bool = False,
    site: dict[str, bytes] | None = None,
) -> PublishReport:
    """Upload changed site assets and verify deployment for the exact resulting commit."""
    root = root.expanduser().resolve()
    with FileLock(str(private_path(root, "publish.lock")), is_singleton=True):
        publication = load_publication(root)
        if publication is None:
            raise CampusError(
                Code.ACTION_REQUIRED, "Configure study publish with --public-site first."
            )
        if publication.schema_version == 1:
            raise CampusError(
                Code.ACTION_REQUIRED,
                "The saved selective publication needs explicit --public-site consent "
                "for all prepared workspaces.",
            )
        media = publication.schema_version == 3
        notes: list[str] = []
        if not media and installed(root):
            notes.append(
                "Videos and audio notes stay local until the student asks to publish them."
            )
        if site is None:
            if rebuild:
                site = build_for_publication(root, media=media)
            else:
                with FileLock(str(private_path(root, "update.lock"))):
                    site = export_site(root, media=media)
        fingerprint = site_digest(site)
        if (
            fingerprint == publication.site_digest
            and publication.deployed_commit == publication.commit
            and not verify_unchanged
        ):
            return PublishReport(
                "unchanged", publication.repository, publication.hosted_url, publication.commit
            )
        github = GitHub.discover()
        remote = github.require(f"repos/{publication.repository}", Repository)
        if (
            remote.private != (publication.repository_visibility == "private")
            or remote.default_branch != publication.branch
        ):
            raise CampusError(
                Code.WORKSPACE_CONFLICT,
                "The repository visibility or default branch changed; review before publishing.",
            )
        if remote.size > 1_000_000:
            notes.append(
                f"The repository holds {remote.size / 1_000_000:.1f} GB, above GitHub's 1 GB "
                "recommendation; earlier media versions stay in its history."
            )
        # Check an existing site's source before changing its publishing branch.
        existing = github.api(f"repos/{publication.repository}/pages", Pages, missing_ok=True)
        if existing is not None:
            verify_pages(existing, publication)
        commit = commit_site(github, publication, site)
        if isinstance(commit, Uploading):
            return PublishReport(
                "uploading",
                publication.repository,
                publication.hosted_url,
                publication.commit,
                f"Uploaded {commit.sent / 1_000_000:.0f} of {commit.total / 1_000_000:.0f} MB. "
                "Run study publish sync again to continue.",
            )
        publication = publication.model_copy(update={"commit": commit, "site_digest": fingerprint})
        save_publication(root, publication)
        pages = existing or create_pages(github, publication)
        # Validate even server-provided URLs before persisting or printing them.
        publication = Publication.model_validate(
            {**publication.model_dump(), "hosted_url": pages.html_url}
        )
        save_publication(root, publication)
        deadline = time.monotonic() + max(0, min(wait_seconds, 60))
        while not deployed(github, publication):
            if time.monotonic() >= deadline:
                return PublishReport(
                    "pending",
                    publication.repository,
                    publication.hosted_url,
                    commit,
                    " ".join(
                        (
                            "Retry study publish sync; deployment or commit checks are pending.",
                            *notes,
                        )
                    ),
                )
            time.sleep(min(3, max(0, deadline - time.monotonic())))
        publication = publication.model_copy(update={"deployed_commit": commit})
        save_publication(root, publication)
        return PublishReport(
            "deployed", publication.repository, publication.hosted_url, commit, " ".join(notes)
        )


def build_for_publication(root: Path, *, media: bool = True) -> dict[str, bytes]:
    """Build once, then capture one validated public export before network access."""
    from tum_mcp.course.app.build import _build_locked
    from tum_mcp.course.app.publish_site import _export_from_payload

    root = root.expanduser().resolve()
    load_state(root)
    with FileLock(str(private_path(root, "update.lock"))):
        _, state, payload, record = _build_locked(root, refresh_ui=False)
        return _export_from_payload(root, state, payload, record=record, media=media)


def unreviewed(root: Path) -> list[str]:
    """Items no passing review gate covers yet: never reviewed, or reviewed and still held."""
    from tum_mcp.course.review.loop import load, publication_problems, read_state

    state = read_state(root)
    scope = state.scope if state else ()
    context = load(root)
    blocked = (
        {key for key, problems in publication_problems(context, state).items() if problems}
        if state
        else set()
    )
    return sorted({key for key in context.items if key not in scope} | blocked)


def after_build(
    root: Path,
    *,
    site: dict[str, bytes] | None = None,
    export_error: CampusError | None = None,
) -> PublishReport | None:
    """Keep a valid local build usable if configured publishing is pending or unavailable.

    A draft stays local: the site updates after a build only once the review gate covers
    every item; `study publish sync` publishes anyway on the student's request.
    """
    try:
        publication = load_publication(root)
        if publication is None:
            return None
        if not publication.auto_sync:
            return PublishReport(
                "paused", publication.repository, publication.hosted_url, publication.commit
            )
        if drafts := unreviewed(root):
            return PublishReport(
                "held",
                publication.repository,
                publication.hosted_url,
                publication.commit,
                message=f"{len(drafts)} item(s) await the review gate, such as {drafts[0]}. "
                "The site updates after the gate passes, or now with study publish sync.",
            )
        if export_error is not None:
            raise export_error
        return publish(root, rebuild=False, site=site)
    except CampusError as error:
        return PublishReport("failed", "", message=str(error))

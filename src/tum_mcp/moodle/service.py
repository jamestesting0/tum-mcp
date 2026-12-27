import hashlib
import time
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from pydantic import JsonValue

from tum_mcp.moodle.auth import SessionStore
from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.downloads import save_download
from tum_mcp.moodle.errors import ErrorCode, MoodleError
from tum_mcp.moodle.extract_worker import run_extraction
from tum_mcp.moodle.forums import posts_from_api
from tum_mcp.moodle.http_client import Download, MoodleHTTP
from tum_mcp.moodle.library import Library
from tum_mcp.moodle.models import Extracted, Material, Post, TextPage
from tum_mcp.moodle.moodle import Moodle
from tum_mcp.moodle.parsing import (
    discussions_from_html,
    files_from_html,
    linked_pages_from_html,
    main_text,
)


def _next_page(soup: BeautifulSoup, url: str, page: int) -> bool:
    current = urlsplit(url)
    for link in soup.select("a[href]"):
        target = urlsplit(urljoin(url, str(link["href"])))
        if (target.scheme, target.netloc, target.path) != (
            current.scheme,
            current.netloc,
            current.path,
        ):
            continue
        query = parse_qs(target.query)
        if query.get("id") != parse_qs(current.query).get("id"):
            continue
        if any(query.get(key) == [str(page + 1)] for key in ("p", "page")):
            return True
    return False


class Service:
    def __init__(self) -> None:
        self.store = SessionStore(Paths.default())
        session = self.store.load()
        self.generation = session.generation
        self.http = MoodleHTTP(self.store, session.generation)
        self.moodle = Moodle(self.http)
        self.library = Library(self.store.paths, session.generation)

    def check_generation(self) -> None:
        if self.generation != self.store.generation():
            raise MoodleError(ErrorCode.SESSION_EXPIRED, "The session was disconnected.")

    def courses(self, include_past: bool = False) -> dict[str, JsonValue]:
        term, courses, ambiguous = self.moodle.courses(include_past=include_past)
        return {
            "semester": term,
            "courses": [course.model_dump(mode="json") for course in courses],
            "unclassified": [course.model_dump(mode="json") for course in ambiguous],
            "checked_at": time.time(),
        }

    def materials(self, course_id: int) -> list[Material]:
        roots = self.moodle.materials(course_id)
        self.library.put_materials(roots, replace_course=course_id)
        return [
            item
            for item in self.library.materials(course_id)
            if not item.kind.startswith("private_")
        ]

    def require_material(self, identity: str) -> Material:
        material = self.library.material(identity)
        self.moodle.require_course(material.course_id)
        self.check_generation()
        return material

    def _expand_download(
        self, material: Material, page: int = 0
    ) -> tuple[list[Material], bool, Download]:
        url = material.url + (f"&p={page}" if page else "")
        download = self.http.get(url)
        soup = BeautifulSoup(download.text(), "html.parser")
        has_more = _next_page(soup, material.url, page)
        if material.kind == "forum":
            children = discussions_from_html(soup, material)
            self.library.put_materials(children)
        else:
            children = self._files(soup, material, page == 0 and not has_more)
        return children, has_more, download

    def _files(self, soup: BeautifulSoup, material: Material, first: bool) -> list[Material]:
        children = files_from_html(soup, material)
        tree = soup.select_one(".foldertree, .folder_tree, #folder_tree")
        complete = (
            material.kind == "folder"
            and first
            and tree is not None
            and not soup.select_one(
                ".pagination, .paging, .errorbox, .alert-danger, [aria-busy=true], [data-lazyload]"
            )
            and len(tree.select('a[href*="/pluginfile.php/"]')) == len(children)
        )
        self.library.put_materials(children, complete_folder=material if complete else None)
        return children

    def expand(self, material: Material, page: int = 0) -> tuple[list[Material], bool]:
        children, has_more, _ = self._expand_download(material, page)
        return children, has_more

    def _discussion(self, identity: str) -> tuple[Material, list[Post], Extracted, float]:
        material = self.require_material(identity)
        if material.kind != "discussion":
            raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "Choose a forum discussion.")
        value = self.http.read_api(
            "mod_forum_get_discussion_posts",
            {
                "discussionid": int(identity.split(":")[1]),
                "sortby": "created",
                "sortdirection": "ASC",
            },
        )
        posts = posts_from_api(value, material)
        attachments = [attachment for post in posts for attachment in post.attachments]
        self.library.put_materials(attachments)
        extracted = Extracted(
            pages=[
                TextPage(number=i, text=post.text, unit="post") for i, post in enumerate(posts, 1)
            ]
        )
        self.library.put_content(material, extracted)
        self.check_generation()
        return material, posts, extracted, time.time()

    def discussion(self, identity: str) -> dict[str, JsonValue]:
        material, posts, _, fetched_at = self._discussion(identity)
        return {
            "discussion": material.model_dump(mode="json"),
            "posts": [post.model_dump(mode="json") for post in posts],
            "fetched_at": fetched_at,
        }

    def extract(
        self, material: Material, response: Download | None = None
    ) -> tuple[Extracted, bytes]:
        if material.kind == "url":
            return Extracted(
                pages=[TextPage(number=1, text=material.url, unit="section")],
                warnings=["LINK_ONLY: open the source/player link; no transcript."],
            ), b""
        if material.kind == "label":
            return Extracted(
                pages=[TextPage(number=1, text=material.inline_text, unit="section")]
            ), b""
        if material.kind == "discussion":
            _, _, extracted, _ = self._discussion(material.id)
            return extracted, b""
        allowed = {
            "resource",
            "file",
            "page",
            "book",
            "folder",
            "forum",
            "assign",
            "glossary",
            "wiki",
            "quiz",
            "choice",
            "private_file",
        }
        if material.kind not in allowed:
            raise MoodleError(
                ErrorCode.RESOURCE_UNSUPPORTED,
                f"Interactive activity type '{material.kind}' is not opened automatically.",
            )
        download = response or self.http.get(material.url)
        if download.content_type.startswith(("video/", "audio/")):
            return Extracted(
                pages=[TextPage(number=1, text=material.url, unit="section")],
                warnings=["LINK_ONLY: recordings are not downloaded or transcribed."],
            ), b""
        if "html" in download.content_type and not download.body.startswith(
            (b"%PDF-", b"PK\x03\x04")
        ):
            soup = BeautifulSoup(download.text(), "html.parser")
            self._files(soup, material, not _next_page(soup, material.url, 0))
            if material.kind in {"book", "wiki"}:
                self.library.put_materials(linked_pages_from_html(soup, material))
            return (
                Extracted(pages=[TextPage(number=1, text=main_text(soup), unit="section")]),
                download.body,
            )
        extracted = run_extraction(download.body, download.content_type)
        return extracted, download.body

    def read(
        self, identity: str, *, refresh: bool = False, response: Download | None = None
    ) -> tuple[Material, Extracted, float]:
        material = self.require_material(identity)
        cached = None if refresh else self.library.cached_content(identity)
        if response is None and material.kind not in {"url", "label", "discussion"}:
            response = self.http.get(
                material.url,
                etag=cached.etag if cached is not None else "",
                modified=cached.modified if cached is not None else "",
            )
        if cached is not None and response is not None and response.not_modified:
            extracted, timestamp = cached.extracted, cached.fetched
        else:
            unchanged = False
            if (
                cached is not None
                and response is not None
                and cached.blob is not None
                and cached.blob.is_file()
            ):
                if cached.sha256:
                    unchanged = (
                        cached.size == len(response.body)
                        and hashlib.sha256(response.body).hexdigest() == cached.sha256
                    )
                else:
                    unchanged = cached.blob.read_bytes() == response.body
            if cached is not None and unchanged:
                extracted, timestamp = cached.extracted, cached.fetched
            else:
                extracted, body = self.extract(material, response)
                self.library.put_content(
                    material,
                    extracted,
                    body,
                    etag=response.etag if response else "",
                    modified=response.modified if response else "",
                )
                timestamp = time.time()
        self.check_generation()
        return material, extracted, timestamp

    def refresh(self, course_id: int, scope: str, offset: int, limit: int) -> dict[str, JsonValue]:
        roots = self.materials(course_id)
        errors: list[JsonValue] = []
        if scope == "metadata":
            return {
                "materials": [item.model_dump(mode="json") for item in roots],
                "coverage": self.library.coverage(course_id),
                "next_cursor": None,
            }
        deadline = time.monotonic() + 45
        snapshot = self.library.materials(course_id)
        done = offset
        for material in snapshot[offset : offset + limit]:
            if time.monotonic() > deadline:
                break
            try:
                prefetched: Download | None = None
                if material.kind in {"forum", "folder"}:
                    _, _, prefetched = self._expand_download(material)
                self.read(material.id, refresh=True, response=prefetched)
            except MoodleError as error:
                errors.append(
                    {"material_id": material.id, "code": error.code.value, "message": error.message}
                )
            done += 1
        self.check_generation()
        count = len(self.library.materials(course_id))
        return {
            "processed": done - offset,
            "errors": errors,
            "coverage": self.library.coverage(course_id),
            "next_cursor": str(done) if done < count else None,
        }

    def download(self, identity: str) -> dict[str, JsonValue]:
        material = self.require_material(identity)
        if material.kind not in {"resource", "file", "private_file"}:
            raise MoodleError(
                ErrorCode.RESOURCE_UNSUPPORTED, "This item is read through its source link."
            )
        response = self.http.get(material.url)
        self.check_generation()
        return save_download(material, response)

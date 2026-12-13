"""Artemis lecture reading, always using the student attachment variant."""

import hashlib
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Final
from urllib.parse import unquote, urlsplit

from tum_mcp.artemis.client import Artemis
from tum_mcp.artemis.lecture_models import (
    AttachmentView,
    Lecture,
    LectureDirectory,
    LectureList,
    LectureUnit,
    LectureView,
)
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write
from tum_mcp.moodle.errors import MoodleError
from tum_mcp.moodle.extract_worker import run_extraction
from tum_mcp.moodle.models import Extracted
from tum_mcp.parsing import decode
from tum_mcp.settings import data_dir

_REAL_RUN_EXTRACTION = run_extraction
_EXTRACTION_CACHE_MAX: Final = 32
_EXTRACTION_CACHE_LOCK = threading.Lock()
_EXTRACTION_CACHE: OrderedDict[tuple[str, int, int], tuple[Callable[..., Extracted], Extracted]] = (
    OrderedDict()
)


def _extract_range(body: bytes, digest: str, page_start: int, page_end: int) -> Extracted:
    extractor = run_extraction
    key = (digest, page_start, page_end)
    with _EXTRACTION_CACHE_LOCK:
        cached = _EXTRACTION_CACHE.get(key)
        if cached is not None and cached[0] is extractor:
            _EXTRACTION_CACHE.move_to_end(key)
            return cached[1]
    if extractor is _REAL_RUN_EXTRACTION:
        extracted = extractor(body, "application/pdf", page_start=page_start, page_end=page_end)
    else:
        try:
            extracted = extractor(body, "application/pdf", page_start=page_start, page_end=page_end)
        except TypeError:
            extracted = extractor(body, "application/pdf")
    with _EXTRACTION_CACHE_LOCK:
        _EXTRACTION_CACHE[key] = (extractor, extracted)
        _EXTRACTION_CACHE.move_to_end(key)
        while len(_EXTRACTION_CACHE) > _EXTRACTION_CACHE_MAX:
            _EXTRACTION_CACHE.popitem(last=False)
    return extracted


def released(date: datetime | None) -> bool:
    return date is None or date <= datetime.now(UTC)


def readable(unit: LectureUnit) -> bool:
    if not unit.visible or not released(unit.release_date):
        return False
    if unit.attachment and not released(unit.attachment.release_date):
        return False
    if unit.exercise:
        exercise = unit.exercise
        return (
            exercise.type in {"programming", "text", "modeling", "file-upload"}
            and exercise.exercise_group is None
            and released(exercise.release_date)
        )
    return True


class Lectures:
    def __init__(self, artemis: Artemis) -> None:
        self.artemis = artemis
        self.api = artemis.api

    def directory(self, course_id: int) -> LectureDirectory:
        self.artemis.identity()
        lectures = decode(
            LectureList, self.api.get(f"/api/lecture/courses/{course_id}/lectures-for-overview")
        ).root
        return LectureDirectory(
            account_id=self.api.account.id,
            course_id=course_id,
            lectures=lectures,
            fetched_at=time.time(),
            source_link=f"{self.api.account.origin}/courses/{course_id}/lectures",
        )

    def lecture(self, course_id: int, lecture_id: int) -> LectureView:
        if not any(item.id == lecture_id for item in self.directory(course_id).lectures):
            raise CampusError(Code.SCOPE_DENIED, "Lecture does not belong to the selected course.")
        lecture = decode(Lecture, self.api.get(f"/api/lecture/lectures/{lecture_id}/details"))
        if lecture.id != lecture_id or lecture.course.id != course_id:
            raise CampusError(Code.SCOPE_DENIED, "Lecture identity or course changed.")
        supported = {"text", "online", "attachment", "video", "exercise"}
        units = tuple(
            unit.model_copy(
                update={
                    "exercise": unit.exercise.model_copy(update={"student_participations": None})
                    if unit.exercise
                    else None,
                }
            )
            for unit in lecture.units
            if unit.type in supported and readable(unit)
        )
        return LectureView(
            account_id=self.api.account.id,
            course_id=course_id,
            lecture=lecture.model_copy(
                update={
                    "units": units,
                    "attachments": tuple(
                        a for a in lecture.attachments if released(a.release_date)
                    ),
                }
            ),
            unsupported_units=tuple(
                sorted({u.type for u in lecture.units if u.type not in supported})
            ),
            fetched_at=time.time(),
            source_link=f"{self.api.account.origin}/courses/{course_id}/lectures/{lecture_id}",
        )

    def attachment(
        self,
        course_id: int,
        lecture_id: int,
        attachment_id: int,
        *,
        page_start: int = 1,
        page_limit: int = 8,
        save_original: bool = False,
    ) -> AttachmentView:
        if page_start < 1 or not 1 <= page_limit <= 12:
            raise CampusError(Code.ACTION_REQUIRED, "Use a positive page and a limit from 1 to 12.")
        view = self.lecture(course_id, lecture_id)
        matches = [
            u for u in view.lecture.units if u.attachment and u.attachment.id == attachment_id
        ]
        if len(matches) != 1:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED, "No unique readable attachment unit found."
            )
        unit = matches[0]
        attachment = unit.attachment
        if attachment is None:
            raise CampusError(Code.INVALID_RESPONSE, "Attachment metadata changed.")
        # Never fetch the staff/original link: the student endpoint removes hidden slides.
        supplied = urlsplit(attachment.student_version or attachment.link)
        if supplied.netloc and f"{supplied.scheme}://{supplied.netloc}" != self.api.account.origin:
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED,
                "External attachment: use its cited website separately.",
            )
        filename = unquote(PurePosixPath(supplied.path).name)
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,180}\.pdf", filename):
            raise CampusError(
                Code.CAPABILITY_UNSUPPORTED, "Only supported student PDF attachments can be read."
            )
        path = f"/api/core/files/attachments/attachment-video-units/{unit.id}/student/{filename}"
        body = self.api.get_lecture_file(path)
        if not body.startswith(b"%PDF-"):
            raise CampusError(Code.INVALID_RESPONSE, "The student attachment is not a PDF.")
        digest = hashlib.sha256(body).hexdigest()
        page_end = page_start + page_limit - 1
        try:
            extracted = _extract_range(body, digest, page_start, page_end)
        except MoodleError as error:
            raise CampusError(Code.CAPABILITY_UNSUPPORTED, error.message) from None
        raw_total = getattr(extracted, "total_pages", None)
        total_pages = raw_total if isinstance(raw_total, int) else len(extracted.pages)
        selected_pages = [page for page in extracted.pages if page_start <= page.number <= page_end]
        pages = []
        remaining = 40000
        for page in selected_pages:
            text = page.text[:remaining]
            pages.append(page.model_copy(update={"text": text}))
            remaining -= len(text)
            if not remaining:
                break
        saved = None
        if save_original:
            from tum_mcp.course.project.store import confined, read_bytes

            relative = (
                f"downloads/artemis/{self.api.account.id}/course-{course_id}/"
                f"{attachment_id}-{digest}.pdf"
            )
            target = confined(data_dir(), relative)
            before = read_bytes(target)
            if before is not None and before != body:
                raise CampusError(Code.WORKSPACE_CONFLICT, "The edited student copy was preserved.")
            if before is None:
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                private_write(target, body)
            saved = str(target)
        return AttachmentView(
            account_id=self.api.account.id,
            course_id=course_id,
            lecture_id=lecture_id,
            attachment_id=attachment_id,
            title=attachment.name,
            sha256=digest,
            total_pages=total_pages,
            pages=tuple(pages),
            truncated=page_start > 1 or page_start - 1 + len(pages) < total_pages or not remaining,
            saved_path=saved,
            warnings=tuple(extracted.warnings),
            fetched_at=time.time(),
            source_link=view.source_link + f"#attachment-{attachment_id}",
        )

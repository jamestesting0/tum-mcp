"""Bounded Moodle material search tool."""

from typing import Annotated, Literal, assert_never

from pydantic import Field, JsonValue

from tum_mcp.moodle.pagination import offset_of
from tum_mcp.moodle.service import Service

CourseId = Annotated[int, Field(gt=0)]
Limit = Annotated[int, Field(ge=1, le=50)]


def moodle_search_materials(
    query: Annotated[str, Field(min_length=1, max_length=500)],
    course_id: CourseId | None = None,
    mode: Literal["text", "titles"] = "text",
    limit: Limit = 20,
    cursor: str | None = None,
    include_past: bool = False,
) -> dict[str, JsonValue]:
    service = Service()
    start = offset_of(cursor)
    skip = start
    if course_id is None:
        _, courses, _ = service.moodle.courses(include_past=include_past)
        ids = [course.id for course in courses]
    else:
        ids = [course_id]
    hits: list[JsonValue] = []
    coverage: dict[str, JsonValue] = {}
    for identity in ids:
        service.moodle.require_course(identity)
        coverage[str(identity)] = service.library.coverage(identity)
        count = limit + 1 - len(hits)
        if not count:
            continue
        match mode:
            case "titles":
                matches = [
                    item
                    for item in service.library.materials(identity)
                    if not item.kind.startswith("private_")
                    and query.casefold() in item.title.casefold()
                ]
                window = matches[skip : skip + count]
                skip = max(0, skip - len(matches))
                hits.extend(item.model_dump(mode="json") for item in window)
            case "text":
                if skip:
                    total = service.library.match_count(query, identity)
                    if skip >= total:
                        skip -= total
                        continue
                hits.extend(
                    item.model_dump(mode="json")
                    for item in service.library.search(query, identity, count, skip)
                )
                skip = 0
            case unreachable:
                assert_never(unreachable)
    return {
        "hits": hits[:limit],
        "next_cursor": str(start + limit) if limit < len(hits) else None,
        "coverage": coverage,
        "note": "Only indexed text was searched. Check originals flagged by partial_text.",
    }

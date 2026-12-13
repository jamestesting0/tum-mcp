from typing import Literal, assert_never

import anyio
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from moodle_semester_fixture import MoodleSite, moodle_site

from tum_mcp.moodle.errors import MoodleError
from tum_mcp.moodle.server import (
    moodle_list_courses,
    moodle_list_materials,
    moodle_read_material,
    moodle_search_materials,
    server,
)
from tum_mcp.moodle.service import Service

__all__ = ["moodle_site"]


def test_discovery_keeps_every_semester_and_prefers_current_across_pages(
    moodle_site: MoodleSite,
) -> None:
    first = moodle_list_courses(limit=1, include_past=True)
    assert [course["id"] for course in first["courses"]] == [2]
    rest = moodle_list_courses(cursor=first["next_cursor"], include_past=True)
    assert [course["id"] for course in rest["courses"]] == [1, 3, 4, 6]
    assert [course["id"] for course in rest["unclassified"]] == [4]
    assert rest["next_cursor"] is None


@pytest.mark.parametrize("course_id", [1, 3, 4, 5, 6])
def test_material_reads_allow_old_unclassified_and_unlisted_accessible_courses(
    moodle_site: MoodleSite,
    course_id: int,
) -> None:
    materials = moodle_list_materials(course_id)["materials"]
    resource = next(item for item in materials if item["kind"] == "resource")
    reading = moodle_read_material(resource["id"])
    assert reading["material"]["course_id"] == course_id
    assert "Past semester lecture on scheduling" in reading["pages"][0]["text"]
    for mode in ("text", "titles"):
        found = moodle_search_materials("Past", course_id=course_id, mode=mode)
        identity = "material_id" if mode == "text" else "id"
        assert resource["id"] in [hit[identity] for hit in found["hits"]]
        assert str(course_id) in found["coverage"]


@pytest.mark.parametrize("course_id", [90, 91, 92, 93])
def test_server_denials_enrollment_pages_and_wrong_courses_are_rejected(
    moodle_site: MoodleSite,
    course_id: int,
) -> None:
    with pytest.raises(MoodleError, match="ACCESS_DENIED"):
        moodle_list_materials(course_id)


@pytest.mark.parametrize("operation", ["read", "inline", "download", "search", "search_all"])
def test_revoked_course_cannot_read_cached_materials_or_search(
    moodle_site: MoodleSite,
    operation: Literal["read", "inline", "download", "search", "search_all"],
) -> None:
    service = Service()
    materials = service.materials(1)
    resource = next(item for item in materials if item.kind == "resource")
    inline = next(item for item in materials if item.kind == "label")
    service.read(resource.id)
    moodle_site.denied.add(1)
    with pytest.raises(MoodleError, match="ACCESS_DENIED"):
        match operation:
            case "read":
                service.read(resource.id)
            case "inline":
                service.read(inline.id)
            case "download":
                service.download(resource.id)
            case "search":
                moodle_search_materials("Past", course_id=1)
            case "search_all":
                moodle_search_materials("Past", include_past=True)
            case unreachable:
                assert_never(unreachable)


def test_unscoped_search_keeps_past_hits_after_current_hits(moodle_site: MoodleSite) -> None:
    service = Service()
    for course_id in (1, 2):
        resource = next(item for item in service.materials(course_id) if item.kind == "resource")
        service.read(resource.id)
    moodle_site.course_reads.clear()
    found = moodle_search_materials("scheduling")
    assert [hit["material_id"] for hit in found["hits"]] == ["module:200"]
    assert moodle_site.course_reads == [2]
    moodle_site.course_reads.clear()
    found = moodle_search_materials("scheduling", include_past=True)
    assert moodle_site.course_reads == [2, 1, 3, 4, 6]
    assert [hit["material_id"] for hit in found["hits"]] == ["module:200", "module:100"]


def test_mcp_tool_calls_discover_read_and_reject_denied_past_courses(
    moodle_site: MoodleSite,
) -> None:
    async def check() -> None:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            async with anyio.create_task_group() as group:
                group.start_soon(
                    server._lowlevel_server.run,
                    *server_streams,
                    server._lowlevel_server.create_initialization_options(),
                )
                async with ClientSession(*client_streams) as client:
                    await client.initialize()
                    for tool, args, supplied, cap in (
                        ("moodle_list_courses", {"include_past": True}, 100, 50),
                        ("moodle_list_materials", {"course_id": 1}, 200, 50),
                    ):
                        invalid = await client.call_tool(tool, args | {"limit": supplied})
                        message = invalid.content[0].text
                        assert invalid.is_error
                        assert f"limit must be at most {cap}" in message
                        assert str(supplied) not in message
                        assert "next_cursor as cursor with the same filters" in message
                        first = (
                            await client.call_tool(tool, args | {"limit": 1})
                        ).structured_content
                        rest = (
                            await client.call_tool(tool, args | {"cursor": first["next_cursor"]})
                        ).structured_content
                        field = tool.removeprefix("moodle_list_")
                        assert not rest["next_cursor"]
                        assert set(row["id"] for row in first[field]).isdisjoint(
                            row["id"] for row in rest[field]
                        )
                    current = await client.call_tool("moodle_list_courses", {})
                    assert [c["id"] for c in current.structured_content["courses"]] == [2]
                    listed = await client.call_tool("moodle_list_courses", {"include_past": True})
                    assert [c["id"] for c in listed.structured_content["courses"]] == [
                        2,
                        1,
                        3,
                        4,
                        6,
                    ]
                    materials = await client.call_tool("moodle_list_materials", {"course_id": 1})
                    resource = materials.structured_content["materials"][0]
                    read = await client.call_tool(
                        "moodle_read_material", {"material_id": resource["id"]}
                    )
                    assert "scheduling" in read.structured_content["pages"][0]["text"]
                    moodle_site.denied.add(1)
                    denied = await client.call_tool("moodle_list_materials", {"course_id": 1})
                    assert denied.is_error and "ACCESS_DENIED" in denied.content[0].text
                group.cancel_scope.cancel()

    anyio.run(check)


def test_default_discovery_returns_current_term_and_separate_unclassified(
    moodle_site: MoodleSite,
) -> None:
    result = moodle_list_courses()
    assert [course["id"] for course in result["courses"]] == [2]
    assert [course["id"] for course in result["unclassified"]] == [4]
    assert result["next_cursor"] is None


def test_known_past_course_search_skips_enrollment_discovery(moodle_site: MoodleSite) -> None:
    result = moodle_search_materials("lecture", course_id=1, mode="titles")
    assert result["coverage"].keys() == {"1"}
    assert moodle_site.course_reads == [1]
    assert moodle_site.inventory_reads == 0


def test_read_uses_conditional_etag_304_without_reextracting(
    moodle_site: MoodleSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx2

    from tum_mcp.moodle import http_client
    from tum_mcp.moodle import service as service_module

    service = Service()
    resource = next(item for item in service.materials(1) if item.kind == "resource")
    if_none_matches: list[str] = []

    def respond_with_etag(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/mod/resource/view.php":
            tag = request.headers.get("if-none-match", "")
            if_none_matches.append(tag)
            if tag == '"res-v1"':
                return httpx2.Response(304, headers={"ETag": '"res-v1"'})
            return httpx2.Response(
                200,
                content=b"Past semester lecture on scheduling.",
                headers={"Content-Type": "text/plain", "ETag": '"res-v1"'},
            )
        return moodle_site.respond(request)

    real_client = http_client._REAL_HTTPX_CLIENT
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: real_client(transport=httpx2.MockTransport(respond_with_etag), **kwargs),
    )
    _, first, first_ts = service.read(resource.id)
    assert "scheduling" in first.pages[0].text
    monkeypatch.setattr(
        service_module,
        "run_extraction",
        lambda *a, **kw: pytest.fail("304 Not Modified must not re-extract"),
    )
    _, second, second_ts = service.read(resource.id)
    _, third, third_ts = service.read(resource.id)
    assert second == first and third == first
    assert second_ts <= first_ts and third_ts == second_ts
    assert if_none_matches == ["", '"res-v1"', '"res-v1"']

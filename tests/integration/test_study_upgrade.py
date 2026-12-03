import json
from pathlib import Path

from documents import content_file

from tum_mcp.course.app.build import build, read_content
from tum_mcp.course.checks.report import quality_flags
from tum_mcp.course.checks.structure import forward_terms


def test_a_lesson_saved_before_definition_headings_still_validates_and_builds(
    project: Path,
) -> None:
    # Before a definition titled apart from its term opened a section, its title was not a
    # heading and the schema ignored its level. A lesson opening with such a definition at
    # level 3 was valid then, so an upgrade must not reject the saved course.
    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    unit = content["units"][0]
    first = unit["blocks"][0]
    definition = {
        "kind": "definition",
        "key": "legacy-term",
        "title": "Keeping the cheaper route",
        "term": "Relaxation",
        "statement": "Relaxation keeps the cheaper of the stored and the offered distance.",
        "level": 3,
        "sources": first["sources"],
    }
    unit["blocks"].insert(0, definition)
    path.write_text(json.dumps(content), encoding="utf-8")

    read_content(project)
    build(project, publish=False)
    data = json.loads(
        (project / "app/data.mjs")
        .read_text(encoding="utf-8")
        .removeprefix("export default ")
        .removesuffix(";\n")
    )
    opening = data["units"][0]["blocks"][0]
    # The app shows the lesson's first heading at level 1, not as a skipped level-3 heading.
    assert (opening["title"], opening["level"]) == ("Keeping the cheaper route", 1)


def test_a_saved_shallow_definition_inside_a_subsection_builds_a_valid_outline(
    project: Path,
) -> None:
    # Saved lessons often left a titled definition at the default level 1 inside a level-2
    # subsection, with a level-3 heading after it. Its title now opens a section, so the
    # built app must not show the outline 1, 2, 1, 3, which jumps back and skips a level.
    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    unit = content["units"][0]
    sources = unit["blocks"][0]["sources"]
    text = {"kind": "text", "sources": sources, "paragraphs": ["Each update lowers a distance."]}
    unit["blocks"] = [
        text | {"title": "Shortest paths", "level": 1},
        text | {"title": "Relaxing edges", "level": 2},
        {
            "kind": "definition",
            "title": "Keeping the cheaper route",
            "term": "Relaxation",
            "statement": "Relaxation keeps the cheaper of the stored and the offered distance.",
            "sources": sources,
        },
        text | {"title": "Why it ends", "level": 3},
    ]
    path.write_text(json.dumps(content), encoding="utf-8")

    read_content(project)
    build(project, publish=False)
    data = json.loads(
        (project / "app/data.mjs")
        .read_text(encoding="utf-8")
        .removeprefix("export default ")
        .removesuffix(";\n")
    )
    levels = [block["level"] for block in data["units"][0]["blocks"] if block.get("title")]
    # Each heading starts at level 1 and goes at most one level deeper than the one before.
    assert levels[0] == 1
    assert all(level <= before + 1 for before, level in zip(levels, levels[1:], strict=False))
    assert levels == [1, 2, 2, 3]


def test_a_lesson_saved_before_definition_headings_raises_no_new_gate_defects(
    project: Path,
) -> None:
    # Such a definition used to render inside the passage before it, so that passage could
    # mark its term and work a result in the blocks after it. Now that its title opens a
    # section, the unchanged lesson must not gain forward_term or unworked_result defects,
    # which hold the review gate.
    path = content_file(project, "study")
    content = json.loads(path.read_bytes())
    unit = content["units"][0]
    sources = unit["blocks"][0]["sources"]
    unit["blocks"][:0] = [
        {
            "kind": "text",
            "title": "Shortest paths",
            "sources": sources,
            "paragraphs": [r"Each {{relaxation}} step keeps \(2^3 = 8\) as the shorter route."],
        },
        {
            "kind": "definition",
            "title": "Keeping the cheaper route",
            "term": "Relaxation",
            "statement": "Relaxation keeps the cheaper of the stored and the offered distance.",
            "sources": sources,
        },
        {
            "kind": "code",
            "language": "python",
            "code": "print(2 ** 3)",
            "explanation": "Prints the route count.",
            "sources": sources,
        },
    ]
    path.write_text(json.dumps(content), encoding="utf-8")

    saved = read_content(project)
    assert forward_terms(saved) == []
    unworked = [
        flag["item"]
        for flag in quality_flags(saved, None)
        if flag["flag"] == "unworked_result" and str(flag["item"]).startswith(f"{unit['key']}/")
    ]
    assert unworked == []

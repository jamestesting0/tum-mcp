import json
from pathlib import Path

import pytest
from material_fixture import material_project

from tum_mcp.course.checks.report import whole_slide
from tum_mcp.course.sources.page_figures import crop_figure, page_regions
from tum_mcp.errors import CampusError

# A 4:3 slide: a title bar, two boxed boards with a label beside them, and a footer bar.
SLIDE = """0 0 1 rg 0 270 400 30 re f
0 0 0 RG 2 w 60 80 90 90 re S 210 80 90 90 re S
60 125 m 150 125 l S 210 125 m 300 125 l S
BT /F1 10 Tf 305 120 Td (goal) Tj ET
0 0 1 rg 0 0 400 12 re f"""


# A figure low on the slide, with the course name printed in the footer margin just below it.
LOW_FIGURE = """0 0 0 RG 2 w 60 14 280 60 re S
BT /F1 8 Tf 60 5 Td (Real-Time Systems) Tj ET"""


# A slide whose background is tiled into three full-width strips, a title ornament, one chart.
BACKDROP = """0.9 0.9 0.9 rg 10 0 380 100 re f 10 100 380 100 re f 10 200 380 100 re f
0 0 1 rg 80 280 240 12 re f
0 0 0 RG 2 w 240 60 120 80 re S"""


def slide_pdf(content: str = SLIDE) -> bytes:
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 3 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    body, offsets = b"%PDF-1.4\n", []
    for number, value in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{value}\nendobj\n".encode()
    start = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    body += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    body += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return body


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return material_project(tmp_path, {"slides": ("content", slide_pdf())})


def test_a_page_lists_its_figures_without_the_title_bar_and_footer(project: Path) -> None:
    listed = page_regions(project, "slides", 1)
    boxes = [region["box"] for region in listed["regions"]]
    assert (project / listed["preview"]).is_file()
    assert len(boxes) == 2, "each board on its own, neither slide band"
    for x0, y0, x1, y1 in boxes:
        assert 0.1 < y0 < y1 < 0.75 and x1 - x0 < 0.9
    assert any(x1 > 0.8 for _, _, x1, _ in boxes), "the label touching a board belongs to it"


def test_a_figure_region_leaves_out_footer_text_beside_it(tmp_path: Path) -> None:
    project = material_project(tmp_path, {"slides": ("content", slide_pdf(LOW_FIGURE))})
    [region] = page_regions(project, "slides", 1)["regions"]
    assert region["box"][3] < 0.97, "the footer's course name is not part of the figure"


def test_a_tiled_slide_background_does_not_swallow_its_figure(tmp_path: Path) -> None:
    project = material_project(tmp_path, {"slides": ("content", slide_pdf(BACKDROP))})
    [region] = page_regions(project, "slides", 1)["regions"]
    x0, y0, x1, y1 = region["box"]
    assert x0 > 0.55 and y1 < 0.85, "only the chart, neither the background nor the ornament"


def test_merged_regions_crop_into_the_app_with_their_page(project: Path) -> None:
    result = crop_figure(project, "slides", 1, "boards", regions=[1, 2])
    image = project / "app" / result["image"]
    width, height = (int.from_bytes(image.read_bytes()[at : at + 4]) for at in (16, 20))
    assert result["pages"] == "1" and result["sources"] == ["slides"]
    assert width > 2 * height, "two boards side by side, trimmed to the drawing"
    record = json.loads((project / ".tum-mcp/figures.json").read_text())["figures/boards.png"]
    assert record["page"] == 1 and record["source"] == "slides"
    assert not whole_slide(project, "figures/boards.png", record)

    crop_figure(project, "slides", 1, "slide", box=[0, 0, 1, 1])
    record = json.loads((project / ".tum-mcp/figures.json").read_text())["figures/slide.png"]
    assert whole_slide(project, "figures/slide.png", record)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"regions": [3]}, "regions 1-2"),
        ({"regions": [1], "box": [0, 0, 1, 1]}, "--region or --box"),
        ({"regions": [1], "name": "Boards!"}, "lowercase"),
    ],
)
def test_a_crop_names_one_listed_region_or_box(project: Path, change: dict, message: str) -> None:
    arguments = {"name": "boards", "regions": None, "box": None} | change
    with pytest.raises(CampusError, match=message):
        crop_figure(project, "slides", 1, **arguments)


def test_spatial_merge_matches_transitive_closure_reference() -> None:
    from tum_mcp.moodle.page_figures import _merge, _near

    def naive_merge(boxes: list[list[float]], gap: float) -> list[list[float]]:
        merged: list[list[float]] = []
        for box in boxes:
            box = list(box)
            joined = True
            while joined:
                joined = False
                for other in merged:
                    if _near(box, other, gap):
                        merged.remove(other)
                        box = [
                            min(box[0], other[0]),
                            min(box[1], other[1]),
                            max(box[2], other[2]),
                            max(box[3], other[3]),
                        ]
                        joined = True
                        break
            merged.append(box)
        return merged

    def canonical(boxes: list[list[float]]) -> list[tuple[float, ...]]:
        return sorted(tuple(round(v, 9) for v in box) for box in boxes)

    # Transitive bbox bridge: A near B, merging A+B bridges to C (neither A nor B alone is near C).
    bridge = [[0.0, 0.0, 0.1, 0.1], [0.11, 0.11, 0.2, 0.2], [0.0, 0.21, 0.05, 0.25]]
    assert canonical(_merge(bridge, 0.015)) == canonical(naive_merge(bridge, 0.015))
    assert len(_merge(bridge, 0.015)) == 1

    state = 42

    def unit() -> float:
        nonlocal state
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        return state / 0x7FFFFFFF

    for gap in (0.0, 0.015, 0.03):
        for count in (10, 80, 140):
            boxes = []
            for _ in range(count):
                x0 = unit() * 0.95
                y0 = unit() * 0.95
                w = 0.002 + unit() * (0.198 if unit() < 0.08 else 0.023)
                h = 0.002 + unit() * (0.198 if unit() < 0.08 else 0.023)
                boxes.append([x0, y0, min(1.0, x0 + w), min(1.0, y0 + h)])
            assert canonical(_merge(boxes, gap)) == canonical(naive_merge(boxes, gap))

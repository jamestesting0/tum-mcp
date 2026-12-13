"""Figure regions of a PDF page and their crops; runs only inside the bounded extract worker.

Boxes are page fractions `[x0, y0, x1, y1]` with the origin at the top left.
"""

import io
import math
from typing import Final

import pypdfium2
import pypdfium2.raw as pdfium
from PIL import Image, ImageChops, ImageDraw

GRAPHICS: Final = {pdfium.FPDF_PAGEOBJ_PATH, pdfium.FPDF_PAGEOBJ_IMAGE, pdfium.FPDF_PAGEOBJ_SHADING}
CROP_EDGE: Final = 1400
PREVIEW_EDGE: Final = 1200
MAX_SCALE: Final = 8.0
MAX_REGIONS: Final = 8

Box = list[float]


def _fractions(bounds: tuple[float, float, float, float], width: float, height: float) -> Box:
    left, bottom, right, top = bounds
    return [
        min(max(left / width, 0.0), 1.0),
        min(max(1 - top / height, 0.0), 1.0),
        min(max(right / width, 0.0), 1.0),
        min(max(1 - bottom / height, 0.0), 1.0),
    ]


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _near(first: Box, second: Box, gap: float) -> bool:
    return (
        first[0] <= second[2] + gap
        and second[0] <= first[2] + gap
        and first[1] <= second[3] + gap
        and second[1] <= first[3] + gap
    )


def _find(parent: list[int], index: int) -> int:
    while parent[index] != index:
        parent[index] = parent[parent[index]]
        index = parent[index]
    return index


def _union_roots(parent: list[int], first: int, second: int) -> None:
    root_a, root_b = _find(parent, first), _find(parent, second)
    if root_a != root_b:
        parent[root_b] = root_a


def _merge(boxes: list[Box], gap: float) -> list[Box]:
    if len(boxes) <= 1:
        return [list(box) for box in boxes]
    current = [list(box) for box in boxes]
    axis_offsets = ((1, 0), (2, 0), (0, 1), (0, 2))
    diag_offsets = (
        (1, 1),
        (1, -1),
        (2, 1),
        (2, -1),
        (1, 2),
        (1, -2),
        (2, 2),
        (2, -2),
    )
    while len(current) > 1:
        n = len(current)
        parent = list(range(n))

        if gap <= 0.0 or n <= 64:
            order = sorted(range(n), key=lambda idx: current[idx][0])
            for pos, i in enumerate(order):
                bi = current[i]
                limit_x = bi[2] + gap
                yi0, yi1 = bi[1], bi[3]
                for pos2 in range(pos + 1, n):
                    j = order[pos2]
                    bj = current[j]
                    if bj[0] > limit_x:
                        break
                    if (
                        _find(parent, i) != _find(parent, j)
                        and yi0 <= bj[3] + gap
                        and bj[1] <= yi1 + gap
                    ):
                        _union_roots(parent, i, j)
        else:
            # Cell side < gap guarantees every pair overlapping the same cell is within `gap`,
            # while any `_near` pair lies within at most 2 cells in each axis.
            cell = gap * 0.99
            inv_cell = 1.0 / cell
            grid: dict[tuple[int, int], list[int]] = {}
            cell_bounds: dict[tuple[int, int], Box] = {}
            large: list[int] = []
            for idx, box in enumerate(current):
                cx0 = math.floor(box[0] * inv_cell)
                cx1 = math.floor(box[2] * inv_cell)
                cy0 = math.floor(box[1] * inv_cell)
                cy1 = math.floor(box[3] * inv_cell)
                if (cx1 - cx0 + 1) * (cy1 - cy0 + 1) > 64:
                    large.append(idx)
                    continue
                for cx in range(cx0, cx1 + 1):
                    for cy in range(cy0, cy1 + 1):
                        key = (cx, cy)
                        bucket = grid.get(key)
                        if bucket is None:
                            grid[key] = [idx]
                            cell_bounds[key] = [box[0], box[1], box[2], box[3]]
                        else:
                            _union_roots(parent, bucket[0], idx)
                            bucket.append(idx)
                            bounds = cell_bounds[key]
                            if box[0] < bounds[0]:
                                bounds[0] = box[0]
                            if box[1] < bounds[1]:
                                bounds[1] = box[1]
                            if box[2] > bounds[2]:
                                bounds[2] = box[2]
                            if box[3] > bounds[3]:
                                bounds[3] = box[3]
            for (cx, cy), bucket in grid.items():
                rep_a = bucket[0]
                bounds_a = cell_bounds[(cx, cy)]
                for dx, dy in axis_offsets:
                    other = grid.get((cx + dx, cy + dy))
                    if other is None:
                        continue
                    rep_b = other[0]
                    if _find(parent, rep_a) == _find(parent, rep_b):
                        continue
                    bounds_b = cell_bounds[(cx + dx, cy + dy)]
                    if dx > 0:
                        if bounds_a[2] + gap >= bounds_b[0]:
                            _union_roots(parent, rep_a, rep_b)
                    elif bounds_a[3] + gap >= bounds_b[1]:
                        _union_roots(parent, rep_a, rep_b)
                for dx, dy in diag_offsets:
                    other = grid.get((cx + dx, cy + dy))
                    if other is None:
                        continue
                    rep_b = other[0]
                    if _find(parent, rep_a) == _find(parent, rep_b):
                        continue
                    bounds_b = cell_bounds[(cx + dx, cy + dy)]
                    if not _near(bounds_a, bounds_b, gap):
                        continue
                    min_x_b = bounds_b[0] - gap
                    max_x_a = bounds_a[2] + gap
                    cand_a = [i for i in bucket if current[i][2] >= min_x_b]
                    cand_b = [j for j in other if current[j][0] <= max_x_a]
                    matched = False
                    for i in cand_a:
                        bi = current[i]
                        for j in cand_b:
                            if _near(bi, current[j], gap):
                                _union_roots(parent, rep_a, rep_b)
                                matched = True
                                break
                        if matched:
                            break
            for idx in large:
                bi = current[idx]
                for other_idx, bj in enumerate(current):
                    if _find(parent, idx) != _find(parent, other_idx) and _near(bi, bj, gap):
                        _union_roots(parent, idx, other_idx)

        groups: dict[int, Box] = {}
        for idx, box in enumerate(current):
            root = _find(parent, idx)
            existing = groups.get(root)
            if existing is None:
                groups[root] = [box[0], box[1], box[2], box[3]]
            else:
                if box[0] < existing[0]:
                    existing[0] = box[0]
                if box[1] < existing[1]:
                    existing[1] = box[1]
                if box[2] > existing[2]:
                    existing[2] = box[2]
                if box[3] > existing[3]:
                    existing[3] = box[3]
        if len(groups) == n:
            break
        current = list(groups.values())
    return current


def _union(first: Box, second: Box) -> Box:
    return [
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[2], second[2]),
        max(first[3], second[3]),
    ]


def _band(box: Box) -> bool:
    """A slide's title bar or footer: a full-width strip at the top or bottom."""
    return box[2] - box[0] > 0.9 and (box[3] < 0.2 or box[1] > 0.9)


def _backdrop(box: Box) -> bool:
    """A slide background, often tiled into full-width strips, which would swallow every figure."""
    return box[2] - box[0] > 0.9 and box[3] - box[1] > 0.2


def _in_margin(box: Box) -> bool:
    """Inside a slide's title or footer margin: a course name, a page number, a title ornament."""
    return box[3] < 0.12 or box[1] > 0.92


def regions(body: bytes, number: int) -> tuple[list[Box], bytes]:
    """Graphic clusters on the page, with the text labels touching them, largest first."""
    document = pypdfium2.PdfDocument(body)
    try:
        if not 1 <= number <= len(document):
            raise ValueError("Page out of range")
        page = document[number - 1]
        width, height = page.get_size()
        graphics: list[Box] = []
        labels: list[Box] = []
        for item in page.get_objects(max_depth=4):
            box = _fractions(item.get_bounds(), width, height)
            if _area(box) <= 0 or _area(box) > 0.85:
                continue
            if item.type in GRAPHICS:
                if not _backdrop(box) and not _in_margin(box):
                    graphics.append(box)
            elif item.type == pdfium.FPDF_PAGEOBJ_TEXT:
                labels.append(box)
        # A lone bullet glyph is no figure; left in, it would pull its bullet text along.
        clusters = [
            box for box in _merge(graphics, 0.015) if not _band(box) and _area(box) >= 0.002
        ]
        labels = [label for label in labels if not _in_margin(label) and label[2] - label[0] < 0.5]
        found: list[Box] = []
        for cluster in clusters:
            # City names, axis labels and tile numbers belong to the figure they touch. Only
            # the drawing itself attracts labels, so a label never pulls in the text beside it.
            box = cluster
            for label in labels:
                if _near(cluster, label, 0.02):
                    box = _union(box, label)
            # Text bounds are tight; a little room keeps glyph tops whole. The crop trims it.
            found.append(
                [
                    max(box[0] - 0.005, 0),
                    max(box[1] - 0.005, 0),
                    min(box[2] + 0.005, 1),
                    min(box[3] + 0.005, 1),
                ]
            )
        found = [box for box in _merge(found, 0.0) if _area(box) >= 0.02]
        found.sort(key=_area, reverse=True)
        found = [[round(value, 4) for value in box] for box in found[:MAX_REGIONS]]
        preview = _preview(page, found)
        page.close()
        return found, preview
    finally:
        document.close()


def _preview(page: pypdfium2.PdfPage, found: list[Box]) -> bytes:
    bitmap = page.render(scale=PREVIEW_EDGE / max(page.get_size()))
    try:
        image = bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()
    draw = ImageDraw.Draw(image)
    width, height = image.size
    # A tenths grid, so a --box can be read off the preview instead of guessed.
    for tenth in range(1, 10):
        x, y = width * tenth / 10, height * tenth / 10
        draw.line([(x, 0), (x, height)], fill=(70, 120, 230), width=1)
        draw.line([(0, y), (width, y)], fill=(70, 120, 230), width=1)
        draw.text((x + 3, 3), f".{tenth}", fill=(40, 90, 210), font_size=16)
        draw.text((3, y + 3), f".{tenth}", fill=(40, 90, 210), font_size=16)
    for index, box in enumerate(found, start=1):
        corners = (box[0] * width, box[1] * height, box[2] * width, box[3] * height)
        draw.rectangle(corners, outline=(214, 40, 40), width=4)
        tag = (corners[0], max(corners[1] - 30, 0), corners[0] + 34, max(corners[1] - 30, 0) + 30)
        draw.rectangle(tag, fill=(214, 40, 40))
        draw.text((tag[0] + 10, tag[1] + 6), str(index), fill=(255, 255, 255), font_size=20)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def crop(body: bytes, number: int, box: Box) -> bytes:
    """Render one region sharply, then trim the empty margin around the drawing."""
    if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise ValueError("A box is x0,y0,x1,y1 within 0..1 with x0 < x1 and y0 < y1")
    document = pypdfium2.PdfDocument(body)
    try:
        if not 1 <= number <= len(document):
            raise ValueError("Page out of range")
        page = document[number - 1]
        width, height = page.get_size()
        long_edge = max((box[2] - box[0]) * width, (box[3] - box[1]) * height)
        scale = min(CROP_EDGE / long_edge, MAX_SCALE)
        margins = (box[0] * width, (1 - box[3]) * height, (1 - box[2]) * width, box[1] * height)
        bitmap = page.render(scale=scale, crop=margins)
        try:
            image = bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()
            page.close()
    finally:
        document.close()
    background = Image.new("RGB", image.size, image.getpixel((0, 0)))
    content = (
        ImageChops.difference(image, background).convert("L").point(lambda v: 255 if v > 24 else 0)
    )
    if bounds := content.getbbox():
        pad = 16
        image = image.crop(
            (
                max(bounds[0] - pad, 0),
                max(bounds[1] - pad, 0),
                min(bounds[2] + pad, image.width),
                min(bounds[3] + pad, image.height),
            )
        )
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()

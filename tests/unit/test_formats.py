import io
import subprocess
import zipfile
from pathlib import Path

import pytest

from tum_mcp.moodle import extraction
from tum_mcp.moodle.extraction import extract_office


def test_word_document_text_is_extracted() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:word"><w:p><w:r><w:t>Deadline</w:t></w:r></w:p></w:document>',
        )
    result = extract_office(buffer.getvalue())
    assert result.pages[0].text == "Deadline"
    assert result.pages[0].unit == "section"


def test_powerpoint_slides_keep_numeric_order() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for number in (10, 2, 1):
            archive.writestr(
                f"ppt/slides/slide{number}.xml",
                f'<a:sld xmlns:a="urn:slide"><a:t>Slide {number}</a:t></a:sld>',
            )
    assert [page.text for page in extract_office(buffer.getvalue()).pages] == [
        "Slide 1",
        "Slide 2",
        "Slide 10",
    ]


def test_ocr_finds_intel_homebrew_without_shell_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extraction.shutil, "which", lambda _: None)
    executable = Path("/usr/local/bin/tesseract")
    scan = (tmp_path / "scan space.png").resolve()
    monkeypatch.setattr(Path, "is_file", lambda path: path == executable)

    def run(
        command: list[str], *, check: bool, capture_output: bool, timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        assert command == [str(executable), str(scan), "stdout", "-l", "eng"]
        assert check and capture_output and timeout == 45
        return subprocess.CompletedProcess(command, 0, stdout=b"Scanned lecture text\n")

    monkeypatch.setattr(extraction.subprocess, "run", run)
    assert extraction.image_text(scan) == "Scanned lecture text"


def test_powerpoint_extraction_ignores_non_numbered_slide_entries() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "ppt/slides/slideLayout1.xml",
            '<a:sld xmlns:a="urn:slide"><a:t>Layout</a:t></a:sld>',
        )
        for number in (10, 2, 1):
            archive.writestr(
                f"ppt/slides/slide{number}.xml",
                f'<a:sld xmlns:a="urn:slide"><a:t>Slide {number}</a:t></a:sld>',
            )
    assert [page.text for page in extract_office(buffer.getvalue()).pages] == [
        "Slide 1",
        "Slide 2",
        "Slide 10",
    ]


def test_extract_pdf_closes_document_when_page_limit_is_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tum_mcp.moodle.errors import MoodleError

    closed = False

    class OversizedPdf:
        encrypted = False
        count = 1501
        fallback: list[int] = []

        def __init__(self, body: bytes) -> None:
            del body

        def close(self) -> None:
            nonlocal closed
            closed = True

    monkeypatch.setattr(extraction, "PdfText", OversizedPdf)
    with pytest.raises(MoodleError, match="1,500-page limit"):
        extraction.extract_pdf(b"%PDF-1.4")
    assert closed is True


@pytest.mark.parametrize("size", [199999, 200000, 200001])
def test_extraction_marks_only_clipped_pages(monkeypatch, size):
    from types import SimpleNamespace

    text = "A" * size
    pdf = SimpleNamespace(
        encrypted=False, count=1, text=lambda _: text, close=lambda: None, fallback=[]
    )
    monkeypatch.setattr(extraction, "PdfText", lambda _: pdf)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml", f'<w:document xmlns:w="urn:word"><w:t>{text}</w:t></w:document>'
        )
    for result in (extraction.extract_pdf(b"%PDF-1.4"), extract_office(buffer.getvalue())):
        assert len(result.pages[0].text) == min(size, 200000)
        assert bool(result.warnings) == (size > 200000)


def test_clipped_page_does_not_skip_the_next_or_hide_an_exhausted_budget():
    from types import SimpleNamespace

    chunks = ["x" * 200001, "next", *(["x" * 200000] * 10)]
    result = extraction.pdf_text_layer(SimpleNamespace(count=len(chunks), text=chunks.__getitem__))
    pages = result["pages"]
    assert result["truncated"] and pages[0]["clipped"]
    assert pages[1]["text"] == "next"
    assert sum(len(p["text"]) for p in pages) == 2000000
    assert pages[-1]["text"] == "" and pages[-1]["clipped"]

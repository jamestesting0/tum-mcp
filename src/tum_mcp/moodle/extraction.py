import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from tum_mcp.moodle.errors import ErrorCode, MoodleError
from tum_mcp.moodle.models import Extracted, TextPage

_SLIDE_XML = re.compile(r"ppt/slides/slide(\d+)\.xml")

if TYPE_CHECKING:
    import pypdfium2


class ExtractedPages(Extracted):
    total_pages: int | None = None


_REAL_WHICH = shutil.which
_REAL_IS_FILE = Path.is_file


def _find_tesseract() -> str | None:
    return shutil.which("tesseract") or next(
        (
            str(candidate)
            for candidate in (
                Path("/opt/homebrew/bin/tesseract"),
                Path("/usr/local/bin/tesseract"),
            )
            if candidate.is_file()
        ),
        None,
    )


@lru_cache(maxsize=1)
def _cached_tesseract() -> str | None:
    return _find_tesseract()


def _tesseract_executable() -> str:
    executable = (
        _cached_tesseract()
        if shutil.which is _REAL_WHICH and Path.is_file is _REAL_IS_FILE
        else _find_tesseract()
    )
    if executable is None:
        raise MoodleError(ErrorCode.NEEDS_OCR, "Install Tesseract to read scanned documents.")
    return executable


def image_text(path: Path) -> str:
    executable = _tesseract_executable()
    result = subprocess.run(
        [executable, str(path.resolve()), "stdout", "-l", "eng"],
        check=True,
        capture_output=True,
        timeout=45,
    )
    return result.stdout.decode("utf-8", errors="replace").strip()


def _ppm_text(ppm: bytes) -> str:
    executable = _tesseract_executable()
    result = subprocess.run(
        [executable, "stdin", "stdout", "-l", "eng"],
        input=ppm,
        check=True,
        capture_output=True,
        timeout=45,
    )
    return result.stdout.decode("utf-8", errors="replace").strip()


class PdfText:
    """Page text from pypdf, or from PDFium for a page or a whole file that pypdf cannot read.

    pypdf keeps the math symbols of TeX fonts, which PDFium often loses. PDFium repairs damaged
    cross-reference tables and reads content streams beyond pypdf's parsing limits.
    """

    def __init__(self, body: bytes, *, strict: bool = False) -> None:
        from pypdf import PdfReader

        self._body = body
        self._pdfium: pypdfium2.PdfDocument | None = None
        self.fallback: list[int] = []
        self.reader: PdfReader | None
        try:
            self.reader = PdfReader(io.BytesIO(body), strict=strict)
            self.count = len(self.reader.pages)
        except Exception:  # pypdf raises many error types for damaged files
            self.reader = None
            self.count = len(self.pdfium)

    @property
    def encrypted(self) -> bool:
        return self.reader is not None and self.reader.is_encrypted

    @property
    def pdfium(self) -> "pypdfium2.PdfDocument":
        if self._pdfium is None:
            import pypdfium2

            self._pdfium = pypdfium2.PdfDocument(self._body)
        return self._pdfium

    def text(self, index: int) -> str:
        """Text of one page; empty when neither engine can read it."""
        if self.reader is not None:
            with suppress(Exception):  # pypdf rejects some readable pages; PDFium follows
                return self.reader.pages[index].extract_text() or ""
        self.fallback.append(index + 1)
        import pypdfium2

        try:
            page = self.pdfium[index]
            textpage = page.get_textpage()
            try:
                return textpage.get_text_range().replace("\r\n", "\n")
            finally:
                textpage.close()
                page.close()
        except pypdfium2.PdfiumError:
            return ""

    def close(self) -> None:
        if self._pdfium is not None:
            self._pdfium.close()


PAGE_CHARS = 200_000
DOCUMENT_CHARS = 2_000_000


def bounded_page(number: int, text: str, remaining: int = PAGE_CHARS) -> TextPage:
    kept = text[: min(PAGE_CHARS, remaining)]
    return TextPage(number=number, text=kept, clipped=len(kept) < len(text))


def clipping_warning(page: TextPage) -> str:
    return (
        f"{page.unit.capitalize()} {page.number} is partial. Only the first "
        f"{len(page.text)} characters were retained. Check the original for the rest."
    )


def pdf_text_layer(pdf: PdfText) -> dict:
    """Preserve page numbering even when the document budget is exhausted."""
    pages = []
    remaining = DOCUMENT_CHARS
    for index in range(pdf.count):
        if remaining:
            page = bounded_page(index + 1, pdf.text(index), remaining)
            remaining -= len(page.text)
            text, clipped = page.text, page.clipped
        else:
            text, clipped = "", True
        pages.append(
            {
                "number": index + 1,
                "text": text,
                "text_available": bool(text.strip()),
                **({"clipped": True} if clipped else {}),
            }
        )
    return {
        "pages": pages,
        "total_pages": len(pages),
        "truncated": any(p.get("clipped") for p in pages),
    }


def extract_pdf(
    body: bytes,
    *,
    page_start: int | None = None,
    page_end: int | None = None,
) -> ExtractedPages:
    pdf = PdfText(body)
    try:
        if pdf.encrypted:
            raise MoodleError(
                ErrorCode.RESOURCE_UNSUPPORTED, "Password-protected PDFs are unsupported."
            )
        if pdf.count > 1500:
            raise MoodleError(ErrorCode.TOO_LARGE, "PDF exceeds the 1,500-page limit.")
        start = max(1, page_start) if page_start is not None else 1
        end = min(pdf.count, page_end) if page_end is not None else pdf.count
        pages: list[TextPage] = []
        warnings: list[str] = []
        total = 0
        for number in range(start, end + 1):
            text = pdf.text(number - 1)
            if len(text.strip()) < 10:
                page = pdf.pdfium[number - 1]
                try:
                    bitmap = page.render(scale=2)
                    try:
                        pil_image = bitmap.to_pil()
                        if pil_image.mode != "RGB":
                            pil_image = pil_image.convert("RGB")
                        buffer = io.BytesIO()
                        pil_image.save(buffer, format="PPM")
                        ppm = buffer.getvalue()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                text = _ppm_text(ppm)
                del ppm
                warnings.append(
                    f"Page {number} uses OCR; verify equations and diagrams in the original."
                )
            retained = bounded_page(number, text, DOCUMENT_CHARS - total)
            pages.append(retained)
            if retained.clipped:
                warnings.append(clipping_warning(retained))
            total += len(retained.text)
            if total == DOCUMENT_CHARS and number < end:
                warnings.append(
                    "Text limit reached; only the first part of this document is indexed."
                )
                break
        if pdf.fallback:
            warnings.append(
                f"{len(pdf.fallback)} page(s) were read with a second PDF reader; "
                "verify formulas against the original."
            )
        return ExtractedPages(pages=pages, warnings=warnings, total_pages=pdf.count)
    finally:
        pdf.close()


def extract_office(body: bytes) -> Extracted:
    from defusedxml import ElementTree

    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entries = archive.infolist()
        if len(entries) > 3000 or sum(entry.file_size for entry in entries) > 100 * 1024 * 1024:
            raise MoodleError(ErrorCode.TOO_LARGE, "Office archive exceeds extraction limits.")
        documents = [entry.filename for entry in entries if entry.filename == "word/document.xml"]
        slide_matches = [
            (int(match[1]), entry.filename)
            for entry in entries
            if (match := _SLIDE_XML.fullmatch(entry.filename)) is not None
        ]
        slide_matches.sort()
        slides = [name for _, name in slide_matches]
        names = documents or slides
        if not names:
            raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "This Office format is unsupported.")
        pages: list[TextPage] = []
        for number, name in enumerate(names, 1):
            xml = archive.read(name)
            if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "XML entities are unsupported.")
            root = ElementTree.fromstring(xml)
            text = " ".join(
                node.text for node in root.iter() if node.tag.endswith("}t") and node.text
            )
            pages.append(
                bounded_page(number, text).model_copy(
                    update={"unit": "slide" if slides else "section"}
                )
            )
        return Extracted(pages=pages, warnings=[clipping_warning(p) for p in pages if p.clipped])


def extract(
    body: bytes,
    content_type: str,
    *,
    page_start: int | None = None,
    page_end: int | None = None,
) -> Extracted:
    if body.startswith(b"%PDF-"):
        return extract_pdf(body, page_start=page_start, page_end=page_end)
    if body.startswith(b"PK\x03\x04"):
        return extract_office(body)
    if content_type.startswith("image/"):
        with tempfile.TemporaryDirectory(prefix="tum-moodle-image-") as directory:
            path = Path(directory) / "image"
            path.write_bytes(body)
            return Extracted(
                pages=[TextPage(number=1, text=image_text(path))],
                warnings=["OCR text may contain recognition errors."],
            )
    if "html" in content_type:
        from tum_mcp.moodle.parsing import main_text

        return Extracted(
            pages=[
                TextPage(number=1, text=main_text(body.decode("utf-8", "replace")), unit="section")
            ]
        )
    if content_type.startswith("text/"):
        return Extracted(
            pages=[TextPage(number=1, text=body.decode("utf-8", "replace"), unit="section")]
        )
    raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "No text extractor supports this resource.")

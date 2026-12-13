import base64
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Final

from tum_mcp.moodle.errors import ErrorCode, MoodleError

if TYPE_CHECKING:
    import psutil

    from tum_mcp.moodle.models import Extracted

EXTRACTION_SECONDS: Final = 60
PAGE_IMAGE_EDGE: Final = 1600


class ExtractionLimit(MoodleError):
    def __init__(self) -> None:
        super().__init__(
            ErrorCode.EXTRACTION_FAILED, "Document exceeded extraction time or memory limits."
        )


def kill_worker(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        return
    import psutil

    with suppress(psutil.NoSuchProcess):
        for child in psutil.Process(process.pid).children(recursive=True):
            with suppress(psutil.NoSuchProcess):
                child.kill()
    process.kill()


def run_extraction(
    body: bytes,
    content_type: str,
    *,
    page_start: int | None = None,
    page_end: int | None = None,
) -> "Extracted":
    from tum_mcp.moodle.models import Extracted

    if page_start is not None or page_end is not None:
        from tum_mcp.moodle.extraction import ExtractedPages

        extra = [
            "" if page_start is None else str(page_start),
            "" if page_end is None else str(page_end),
        ]
        return ExtractedPages.model_validate_json(_run_worker(body, content_type, extra_args=extra))
    return Extracted.model_validate_json(_run_worker(body, content_type))


def validate_pdf(body: bytes) -> int:
    """Check every PDF page in the bounded worker without OCR or rewriting bytes."""
    if len(body) > 50 * 1024 * 1024 or not body.startswith(b"%PDF-"):
        raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "A PDF under 50 MiB is required.")
    try:
        result = json.loads(_run_worker(body, "application/x-tum-pdf-validation"))
        pages = result["pages"]
        if not isinstance(pages, int) or isinstance(pages, bool) or not 1 <= pages <= 1500:
            raise ValueError
        return pages
    except (ValueError, KeyError, TypeError):
        raise MoodleError(ErrorCode.EXTRACTION_FAILED, "PDF validation failed.") from None


def render_pdf_pages(body: bytes, numbers: Sequence[int]) -> list[bytes]:
    """Render up to 12 PDF pages to PNG, long edge 1600 px, in the bounded worker."""
    if not 1 <= len(numbers) <= 12 or len(body) > 50 * 1024 * 1024 or not body.startswith(b"%PDF-"):
        raise MoodleError(
            ErrorCode.RESOURCE_UNSUPPORTED, "Render 1 to 12 pages of a PDF under 50 MiB."
        )
    try:
        pages = ",".join(str(number) for number in numbers)
        result = json.loads(_run_worker(body, f"application/x-tum-pdf-render:{pages}"))
        return [base64.b64decode(image, validate=True) for image in result["images"]]
    except (ValueError, KeyError, TypeError):
        raise MoodleError(ErrorCode.EXTRACTION_FAILED, "PDF pages could not be rendered.") from None


def pdf_figure_regions(body: bytes, number: int) -> dict:
    """Candidate figure regions of one PDF page and a preview with them numbered."""
    try:
        result = json.loads(_run_worker(body, f"application/x-tum-pdf-regions:{number}"))
        regions = [[float(value) for value in box] for box in result["regions"]]
        return {"regions": regions, "preview": base64.b64decode(result["preview"], validate=True)}
    except (ValueError, KeyError, TypeError):
        raise MoodleError(ErrorCode.EXTRACTION_FAILED, "The page could not be read.") from None


def crop_pdf_page(body: bytes, number: int, box: Sequence[float]) -> bytes:
    """One region of a PDF page as a PNG, its empty margins trimmed."""
    try:
        corners = ",".join(f"{value:.4f}" for value in box)
        result = json.loads(_run_worker(body, f"application/x-tum-pdf-crop:{number}:{corners}"))
        return base64.b64decode(result["image"], validate=True)
    except (ValueError, KeyError, TypeError):
        raise MoodleError(
            ErrorCode.EXTRACTION_FAILED, "The region could not be rendered."
        ) from None


def read_pdf_text(body: bytes) -> dict:
    """Read every page's text layer in one bounded worker pass, without OCR."""
    if len(body) > 50 * 1024 * 1024 or not body.startswith(b"%PDF-"):
        raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "A PDF under 50 MiB is required.")
    try:
        result = json.loads(_run_worker(body, "application/x-tum-pdf-text"))
        if not isinstance(result, dict) or not isinstance(result.get("pages"), list):
            raise ValueError
        return result
    except (ValueError, TypeError):
        raise MoodleError(ErrorCode.EXTRACTION_FAILED, "PDF text could not be read.") from None


def _run_worker(body: bytes, content_type: str, *, extra_args: Sequence[str] = ()) -> bytes:
    import psutil

    with tempfile.TemporaryDirectory(prefix="tum-moodle-extract-") as directory:
        path = Path(directory) / "document"
        path.write_bytes(body)
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tum_mcp.moodle.extract_worker",
                str(path),
                content_type,
                *extra_args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        ) as process:
            deadline = time.monotonic() + EXTRACTION_SECONDS
            observed = psutil.Process(process.pid)
            while True:
                try:
                    output, _ = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    memory = _tree_memory(observed)
                    if memory > 512 * 1024**2 or time.monotonic() > deadline:
                        kill_worker(process)
                        process.communicate()
                        raise ExtractionLimit() from None
            if process.returncode != 0:
                raise MoodleError(ErrorCode.EXTRACTION_FAILED, "Document could not be extracted.")
            return output


def _tree_memory(worker: "psutil.Process") -> int:
    """Resident memory of the worker and its children. Sandboxes such as macOS seatbelt deny
    listing every process, so the worker's own memory is the bound there. A child that exits
    while Windows lists it raises NoSuchProcess; the next poll reads the tree again."""
    import psutil

    try:
        children = worker.children(recursive=True)
    except (psutil.AccessDenied, psutil.NoSuchProcess, PermissionError):
        children = []
    try:
        return sum(process.memory_info().rss for process in [worker, *children])
    except psutil.NoSuchProcess:
        return 0


if __name__ == "__main__":
    if os.name == "posix":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    body = Path(sys.argv[1]).read_bytes()
    if sys.argv[2].startswith("application/x-tum-pdf-render:"):
        import pypdfium2

        numbers = [int(value) for value in sys.argv[2].split(":", 1)[1].split(",")]
        document = pypdfium2.PdfDocument(body)
        if not 1 <= len(numbers) <= 12 or not all(1 <= n <= len(document) for n in numbers):
            raise ValueError("Invalid page range")
        images = []
        for number in numbers:
            page = document[number - 1]
            bitmap = page.render(scale=PAGE_IMAGE_EDGE / max(page.get_size()))
            try:
                output = io.BytesIO()
                bitmap.to_pil().save(output, format="PNG")
            finally:
                bitmap.close()
                page.close()
            images.append(base64.b64encode(output.getvalue()).decode("ascii"))
        document.close()
        sys.stdout.write(json.dumps({"images": images}))
    elif sys.argv[2].startswith(("application/x-tum-pdf-regions:", "application/x-tum-pdf-crop:")):
        from tum_mcp.moodle.page_figures import crop, regions

        _, number, *corners = sys.argv[2].split(":")
        if corners:
            image = crop(body, int(number), [float(value) for value in corners[0].split(",")])
            sys.stdout.write(json.dumps({"image": base64.b64encode(image).decode("ascii")}))
        else:
            found, preview = regions(body, int(number))
            encoded = base64.b64encode(preview).decode("ascii")
            sys.stdout.write(json.dumps({"regions": found, "preview": encoded}))
    elif sys.argv[2].startswith("application/x-tum-pdf-"):
        from tum_mcp.moodle.extraction import PdfText

        pdf = PdfText(body, strict=True)
        if pdf.encrypted or not 1 <= pdf.count <= 1500:
            raise ValueError("Unsupported PDF")
        if sys.argv[2] == "application/x-tum-pdf-validation":
            if pdf.reader is None:
                for index in range(pdf.count):
                    pdf.pdfium[index].close()
            else:
                for page in pdf.reader.pages:
                    _ = page.mediabox
                    _ = page.get_contents()
            sys.stdout.write(json.dumps({"pages": pdf.count}))
        elif sys.argv[2] == "application/x-tum-pdf-text":
            pages, total, truncated = [], 0, False
            for index in range(pdf.count):
                extracted = pdf.text(index)[:200_000] if not truncated else ""
                total += len(extracted)
                if total > 2_000_000:
                    extracted, truncated = "", True
                pages.append(
                    {
                        "number": index + 1,
                        "text": extracted,
                        "text_available": bool(extracted.strip()),
                    }
                )
            sys.stdout.write(
                json.dumps({"pages": pages, "total_pages": len(pages), "truncated": truncated})
            )
        else:
            raise ValueError("Unknown PDF request")
    else:
        from tum_mcp.moodle.extraction import extract

        page_start = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None
        page_end = int(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None
        result = extract(body, sys.argv[2], page_start=page_start, page_end=page_end)
        sys.stdout.write(result.model_dump_json())

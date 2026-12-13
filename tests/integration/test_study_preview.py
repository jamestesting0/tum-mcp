import mimetypes
import socket
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx2
import pytest

from tum_mcp.course.app.preview import Handler, PreviewServer


def test_loopback_preview_confines_files_and_rejects_foreign_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows registry associations must not decide whether ES modules can run.
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, ".mjs", "text/plain")
    site = tmp_path / "app"
    site.mkdir()
    (site / "index.html").write_text("<!doctype html><title>Course</title>", encoding="utf-8")
    (site / "app.mjs").write_bytes(b"export default 42;\n")
    css = "body { color: navy; }\n" * 200
    (site / "styles.css").write_bytes(css.encode("utf-8"))
    (site / ".managed.json").write_text("private build metadata", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("outside study", encoding="utf-8")
    (site / "folder").mkdir()
    linked = False
    try:
        (site / "linked.txt").symlink_to(tmp_path / "AGENTS.md")
        linked = True
    except OSError:
        pass  # Native Windows may not grant creation of test symlinks.
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(site))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with httpx2.Client(trust_env=False, timeout=3) as client:
                good = client.get(base + "/")
                assert good.status_code == 200
                module = client.get(base + "/app.mjs")
                assert module.headers["content-type"].split(";")[0] == "text/javascript"
                assert "default-src 'self'" in good.headers["content-security-policy"]
                assert good.headers["referrer-policy"] == "no-referrer"
                compressed = client.get(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                assert compressed.text == css and compressed.headers["content-encoding"] == "gzip"
                assert int(compressed.headers["content-length"]) < len(css)
                assert compressed.headers["vary"] == "Accept-Encoding"
                head = client.head(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                assert (
                    head.content == b""
                    and head.headers["content-length"] == compressed.headers["content-length"]
                )
                for encoding in ("identity", "gzip;q=0"):
                    plain = client.get(base + "/styles.css", headers={"Accept-Encoding": encoding})
                    assert plain.text == css and "content-encoding" not in plain.headers
                for path in ("/.managed.json", "/folder/", "/../AGENTS.md", "/%2e%2e/AGENTS.md"):
                    response = client.get(base + path)
                    assert response.status_code == 404, (path, response.status_code)
                if linked:
                    assert client.get(base + "/linked.txt").status_code == 404
                assert client.get(base, headers={"Host": "attacker.invalid"}).status_code == 403
                assert (
                    client.get(base, headers={"Origin": "https://attacker.invalid"}).status_code
                    == 403
                )
        finally:
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive(), "Preview test server did not stop."


def test_preview_queues_the_apps_parallel_module_burst(tmp_path: Path) -> None:
    # The app opens ~30 module requests at once. A listen backlog of 5 makes Windows
    # refuse the rest (and others stall), which shows "Course unavailable".
    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(tmp_path))) as server:
        port = server.server_address[1]
        clients = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(40)]
        for client in clients:
            client.close()


def test_preview_server_caches_gzipped_assets_by_stat_and_streams_materials(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gzip

    from tum_mcp.course.app import preview
    from tum_mcp.course.project.models import Resource, ResourceState
    from tum_mcp.course.project.store import digest, load_state, private_path

    site = project / "app"
    css_file = site / "styles.css"
    first_css = "body { color: navy; }\n" * 200
    css_file.write_text(first_css, encoding="utf-8")

    state = load_state(project)
    existing = next(item for item in state.resources if item.status == "current" and item.path)
    assert existing.path is not None
    existing_body = (project / existing.path).read_bytes()

    pdf_rel = "materials/content/material-sample-slides.pdf"
    pdf_body = b"%PDF-1.4\n%synthetic\n%%EOF\n"
    pdf_file = project / pdf_rel
    pdf_file.parent.mkdir(parents=True, exist_ok=True)
    pdf_file.write_bytes(pdf_body)
    pdf_resource = ResourceState(
        resource=Resource(
            key="sample-slides",
            binding=state.course.bindings[0].key,
            kind="content",
            title="Slides",
            url="https://example.invalid/slides.pdf",
        ),
        path=pdf_rel,
        sha256=digest(pdf_body),
        status="current",
    )
    updated = state.model_copy(update={"resources": (*state.resources, pdf_resource)})
    private_path(project, "state.json").write_text(
        updated.model_dump_json(indent=2), encoding="utf-8"
    )

    calls = 0
    real_compress = gzip.compress

    def counting_compress(data: bytes, *args: object, **kwargs: object) -> bytes:
        nonlocal calls
        calls += 1
        return real_compress(data, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(preview.gzip, "compress", counting_compress)

    with PreviewServer(("127.0.0.1", 0), partial(Handler, directory=str(site))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with httpx2.Client(trust_env=False, timeout=3) as client:
                r1 = client.get(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                r2 = client.get(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                head = client.head(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                assert r1.text == first_css and r2.text == first_css
                assert r1.headers["content-encoding"] == "gzip"
                assert head.headers["content-length"] == r1.headers["content-length"]
                assert calls == 1

                second_css = "body { color: teal; font-size: 16px; }\n" * 210
                css_file.write_text(second_css, encoding="utf-8")
                r3 = client.get(base + "/styles.css", headers={"Accept-Encoding": "gzip"})
                assert r3.text == second_css
                assert calls == 2

                note = client.get(f"{base}/{existing.path}")
                assert note.status_code == 200
                assert note.content == existing_body
                assert int(note.headers["content-length"]) == len(existing_body)
                assert note.headers["content-security-policy"] == "sandbox; default-src 'none'"

                pdf = client.get(f"{base}/{pdf_rel}")
                assert pdf.status_code == 200
                assert pdf.content == pdf_body
                assert int(pdf.headers["content-length"]) == len(pdf_body)
                assert "content-security-policy" not in pdf.headers
        finally:
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()

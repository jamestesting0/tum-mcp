from pathlib import Path

from tum_mcp.moodle.config import Paths
from tum_mcp.moodle.library import Library
from tum_mcp.moodle.models import Extracted, Material, TextPage


def material() -> Material:
    return Material(
        id="module:1",
        course_id=7,
        title="Timing",
        kind="resource",
        url="https://www.moodle.tum.de/mod/resource/view.php?id=1",
    )


def test_refresh_replaces_indexed_text(tmp_path: Path) -> None:
    library = Library(Paths(tmp_path), "account-1")
    item = material()
    library.put_materials([item])
    library.put_content(item, Extracted(pages=[TextPage(number=2, text="old deadline")]))
    assert library.search("deadline", 7, 20)[0].number == 2
    library.put_content(item, Extracted(pages=[TextPage(number=3, text="new scheduling")]))
    assert library.search("deadline", 7, 20) == []
    assert library.search("scheduling", 7, 20)[0].number == 3


def test_account_change_purges_previous_content(tmp_path: Path) -> None:
    library = Library(Paths(tmp_path), "account-1")
    item = material()
    library.put_materials([item])
    library.put_content(item, Extracted(pages=[TextPage(number=1, text="private")]), b"content")
    replacement = Library(Paths(tmp_path), "account-2")
    assert replacement.coverage(7) == {"discovered": 0, "indexed": 0, "pending": 0}
    assert list((tmp_path / "files").iterdir()) == []


def test_deleted_material_disappears_from_search(tmp_path: Path) -> None:
    library = Library(Paths(tmp_path), "account-1")
    item = material()
    library.put_materials([item])
    library.put_content(item, Extracted(pages=[TextPage(number=1, text="private")]))
    library.put_materials([], replace_course=7)
    assert library.search("private", 7, 20) == []


def test_refresh_preserves_children_of_live_folders(tmp_path: Path) -> None:
    library = Library(Paths(tmp_path), "account-1")
    parent = material()
    child = Material(
        id="file:2", course_id=7, title="Child", kind="file", url="", parent_id=parent.id
    )
    library.put_materials([parent, child])
    library.put_materials([parent], replace_course=7)
    assert library.material(child.id) == child
    library.put_materials([], replace_course=7)
    assert library.materials(7) == []


def test_additive_migration_and_children_index_and_multilevel_bfs(tmp_path: Path) -> None:
    import sqlite3
    from contextlib import closing

    # Create a legacy pre-migration database without etag/modified/sha256 columns.
    db_path = tmp_path / "library.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            CREATE TABLE account (generation TEXT NOT NULL);
            INSERT INTO account VALUES ('account-1');
            CREATE TABLE materials (
                id TEXT PRIMARY KEY, course INTEGER, data TEXT NOT NULL,
                fetched REAL, extracted TEXT, blob TEXT, size INTEGER DEFAULT 0);
            CREATE VIRTUAL TABLE search USING fts5(material UNINDEXED, page UNINDEXED, text);
        """)
    library = Library(Paths(tmp_path), "account-1")
    root = material()
    child = Material(
        id="file:2", course_id=7, title="Child", kind="file", url="", parent_id=root.id
    )
    grandchild = Material(
        id="file:3", course_id=7, title="Grandchild", kind="file", url="", parent_id=child.id
    )
    orphan = Material(
        id="file:4", course_id=7, title="Orphan", kind="file", url="", parent_id="missing"
    )
    library.put_materials([root, child, grandchild, orphan])
    library.put_content(
        root,
        Extracted(pages=[TextPage(number=1, text="hello")]),
        b"payload",
        etag='"e1"',
        modified="Mon, 01 Jan 2026",
    )
    cached = library.cached_content(root.id)
    assert cached is not None
    assert cached.etag == '"e1"' and cached.modified == "Mon, 01 Jan 2026"
    assert len(cached.sha256) == 64 and cached.size == len(b"payload")
    assert library.children(7, root.id) == [child]
    # Replace root list: root -> child -> grandchild survive BFS, orphan is purged.
    library.put_materials([root], replace_course=7)
    assert {item.id for item in library.materials(7)} == {root.id, child.id, grandchild.id}


def test_search_across_course_boundary_past_thousand(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tum_mcp.moodle import material_search

    lib = Library(Paths(tmp_path), "one")
    for course, count in [(7, 1006), (8, 54)]:
        item = material().model_copy(update={"id": str(course), "course_id": course})
        lib.put_materials([item])
        lib.put_content(
            item, Extracted(pages=[TextPage(number=n + 1, text="target") for n in range(count)])
        )
    checked = []
    moodle = SimpleNamespace(
        require_course=checked.append,
        courses=lambda **_: ("", [SimpleNamespace(id=n) for n in (7, 8)], []),
    )
    monkeypatch.setattr(
        material_search, "Service", lambda: SimpleNamespace(library=lib, moodle=moodle)
    )
    cursor = None
    seen = []
    while True:
        result = material_search.moodle_search_materials("target", limit=50, cursor=cursor)
        seen.extend((r["material_id"], r["number"]) for r in result["hits"])
        cursor = result["next_cursor"]
        if not cursor:
            break
    assert len(set(seen)) == len(seen) == 1060
    assert checked == [7, 8] * 22


def test_folder_reconciliation_preserves_shared_links_and_partial_results(tmp_path):
    from bs4 import BeautifulSoup

    from tum_mcp.moodle.service import Service, _next_page

    service = object.__new__(Service)
    lib = service.library = Library(Paths(tmp_path), "one")
    folder = material().model_copy(update={"kind": "folder"})
    other = folder.model_copy(update={"id": "module:2"})
    lib.put_materials([folder, other])

    def listing(parent, names, partial=False):
        html = "".join(f'<a href="/pluginfile.php/{n}">{n}</a>' for n in names)
        return service._files(
            BeautifulSoup(f'<div class="foldertree">{html}</div>', "html.parser"),
            parent,
            not partial,
        )

    a, b = listing(folder, "ab")
    lib.put_content(a, Extracted(pages=[TextPage(number=1, text="obsolete")]), b"file")
    listing(other, "b")
    listing(folder, "b", True)
    assert lib.search("obsolete", 7, 1)
    listing(folder, "")
    assert not lib.search("obsolete", 7, 1)
    assert not lib.children(7, folder.id) and lib.children(7, other.id)[0].id == b.id
    assert not list(lib.files.iterdir())
    url = "https://www.moodle.tum.de/mod/forum/view.php?id=1"
    for href, expected in [
        ("?id=1&p=1", True),
        ("?id=1&page=1", True),
        ("?id=1&p=10", False),
        ("/elsewhere?id=1&p=1", False),
    ]:
        assert (
            _next_page(BeautifulSoup(f'<a href="{href}">p=1</a>', "html.parser"), url, 0)
            == expected
        )


def test_changed_blob_retries_cleanup_on_reopen(tmp_path, monkeypatch):
    lib = Library(Paths(tmp_path), "one")
    item = material()
    lib.put_materials([item])
    lib.put_content(item, Extracted(pages=[]), b"%PDF-old")
    old = lib.blob(item.id)
    with monkeypatch.context() as m:
        m.setattr(Library, "_collect", lambda self: None)
        lib.put_content(item, Extracted(pages=[]), b"new")
    assert old.read_bytes() == b"%PDF-old"
    lib = Library(Paths(tmp_path), "one")
    assert not old.exists() and lib.blob(item.id).read_bytes() == b"new"
    lib.put_content(item, Extracted(pages=[]))
    assert not list(lib.files.iterdir())

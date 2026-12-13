import hashlib
import os
import sqlite3
import time
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from tum_mcp.moodle.config import CACHE_BYTES, CACHE_DAYS, Paths, private_write
from tum_mcp.moodle.errors import ErrorCode, MoodleError
from tum_mcp.moodle.models import Extracted, Material, SearchHit
from tum_mcp.moodle.platforms import is_link


@dataclass(frozen=True, slots=True)
class CachedContent:
    extracted: Extracted
    fetched: float
    etag: str
    modified: str
    sha256: str
    size: int
    blob: Path | None


def _db_bytes(db: sqlite3.Connection) -> int:
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    free = db.execute("PRAGMA freelist_count").fetchone()[0]
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    return (pages - free) * page_size


class Library:
    def __init__(self, paths: Paths, generation: str) -> None:
        self.paths = paths
        self.database = paths.file("library.sqlite")
        self.files = paths.file("files")
        if is_link(self.files) or is_link(self.database):
            raise MoodleError(ErrorCode.SETUP_REQUIRED, "The private cache must not be a symlink.")
        self.files.mkdir(mode=0o700, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS account (generation TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS materials (
                    id TEXT PRIMARY KEY, course INTEGER, data TEXT NOT NULL,
                    fetched REAL, extracted TEXT, blob TEXT, size INTEGER DEFAULT 0,
                    etag TEXT DEFAULT '', modified TEXT DEFAULT '', sha256 TEXT DEFAULT '');
                CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
                    material UNINDEXED, page UNINDEXED, text);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(materials)").fetchall()}
            for column in ("etag", "modified", "sha256"):
                if column not in columns:
                    db.execute(f"ALTER TABLE materials ADD COLUMN {column} TEXT DEFAULT ''")
            db.executescript("""
                CREATE INDEX IF NOT EXISTS idx_materials_course ON materials(course);
                CREATE INDEX IF NOT EXISTS idx_materials_fetched
                    ON materials(fetched) WHERE fetched IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_materials_parent
                    ON materials(course, json_extract(data, '$.parent_id'));
            """)
            account = db.execute("SELECT generation FROM account").fetchone()
            if account is None or account[0] != generation:
                self._clear(db)
                db.execute("DELETE FROM account")
                db.execute("INSERT INTO account VALUES (?)", (generation,))
            self._expire(db)
        self.database.chmod(0o600)

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database, timeout=30)

    def _remove(self, db: sqlite3.Connection, identity: str) -> None:
        row = db.execute("SELECT blob FROM materials WHERE id=?", (identity,)).fetchone()
        if row and row[0]:
            (self.files / Path(row[0]).name).unlink(missing_ok=True)
        db.execute("DELETE FROM search WHERE material=?", (identity,))
        db.execute("DELETE FROM materials WHERE id=?", (identity,))

    def _clear(self, db: sqlite3.Connection) -> None:
        for (identity,) in db.execute("SELECT id FROM materials").fetchall():
            self._remove(db, identity)
        for path in self.files.iterdir():
            if path.is_junction():
                path.rmdir()
            elif path.is_file() or is_link(path):
                path.unlink()

    def clear(self) -> None:
        with closing(self.connect()) as db, db:
            self._clear(db)
            db.commit()
            db.execute("VACUUM")

    def _expire(self, db: sqlite3.Connection) -> None:
        cutoff = time.time() - CACHE_DAYS * 86400
        removed = False
        for (identity,) in db.execute(
            "SELECT id FROM materials WHERE fetched IS NOT NULL AND fetched < ?", (cutoff,)
        ).fetchall():
            self._remove(db, identity)
            removed = True
        tracked_bytes = db.execute("SELECT COALESCE(SUM(size), 0) FROM materials").fetchone()[0]
        if _db_bytes(db) + tracked_bytes > CACHE_BYTES:
            with os.scandir(self.files) as entries:
                file_bytes = sum(
                    entry.stat(follow_symlinks=False).st_size
                    for entry in entries
                    if entry.is_file(follow_symlinks=False)
                )
            for identity, blob_name in db.execute(
                "SELECT id, blob FROM materials WHERE fetched IS NOT NULL ORDER BY fetched"
            ).fetchall():
                if _db_bytes(db) + file_bytes <= CACHE_BYTES:
                    break
                if blob_name:
                    try:
                        blob_size = (self.files / Path(blob_name).name).stat().st_size
                    except OSError:
                        blob_size = 0
                    file_bytes = max(0, file_bytes - blob_size)
                self._remove(db, identity)
                removed = True
        if removed:
            db.commit()
            db.execute("VACUUM")

    def put_materials(
        self, materials: list[Material], *, replace_course: int | None = None
    ) -> None:
        with closing(self.connect()) as db, db:
            if replace_course is not None:
                ids = {material.id for material in materials}
                rows = db.execute(
                    "SELECT id, json_extract(data, '$.parent_id') FROM materials WHERE course=?",
                    (replace_course,),
                ).fetchall()
                children_by_parent: dict[str, list[str]] = {}
                for identity, parent_id in rows:
                    if parent_id:
                        children_by_parent.setdefault(parent_id, []).append(identity)
                queue = deque(ids)
                while queue:
                    current = queue.popleft()
                    for child_id in children_by_parent.get(current, ()):
                        if child_id not in ids:
                            ids.add(child_id)
                            queue.append(child_id)
                for identity, _ in rows:
                    if identity not in ids:
                        self._remove(db, identity)
            db.executemany(
                "INSERT INTO materials(id,course,data) VALUES (?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data,course=excluded.course",
                [
                    (material.id, material.course_id, material.model_dump_json())
                    for material in materials
                ],
            )

    def material(self, identity: str) -> Material:
        with closing(self.connect()) as db:
            row = db.execute("SELECT data FROM materials WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise MoodleError(ErrorCode.NOT_FOUND, "List this course's materials first.")
        return Material.model_validate_json(row[0])

    def materials(self, course_id: int) -> list[Material]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT data FROM materials WHERE course=? ORDER BY rowid", (course_id,)
            ).fetchall()
        return [Material.model_validate_json(row[0]) for row in rows]

    def children(self, course_id: int, parent_id: str, limit: int = 50) -> list[Material]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT data FROM materials WHERE course=? AND json_extract(data, '$.parent_id')=? "
                "ORDER BY rowid LIMIT ?",
                (course_id, parent_id, limit),
            ).fetchall()
        return [Material.model_validate_json(row[0]) for row in rows]

    def put_content(
        self,
        material: Material,
        extracted: Extracted,
        body: bytes = b"",
        *,
        etag: str = "",
        modified: str = "",
    ) -> None:
        blob = ""
        digest = ""
        if body:
            suffix = ".pdf" if body.startswith(b"%PDF-") else ".bin"
            blob = hashlib.sha256(material.id.encode()).hexdigest() + suffix
            digest = hashlib.sha256(body).hexdigest()
            private_write(self.files / blob, body)
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM search WHERE material=?", (material.id,))
            db.execute(
                "UPDATE materials SET fetched=?,extracted=?,blob=?,size=?,"
                "etag=?,modified=?,sha256=? WHERE id=?",
                (
                    time.time(),
                    extracted.model_dump_json(),
                    blob,
                    len(body),
                    etag,
                    modified,
                    digest,
                    material.id,
                ),
            )
            db.executemany(
                "INSERT INTO search(material,page,text) VALUES (?,?,?)",
                [(material.id, page.number, page.text) for page in extracted.pages],
            )
            self._expire(db)

    def content(self, identity: str) -> tuple[Extracted, float] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT extracted,fetched FROM materials WHERE id=?", (identity,)
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return Extracted.model_validate_json(row[0]), row[1]

    def cached_content(self, identity: str) -> CachedContent | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT extracted,fetched,etag,modified,sha256,size,blob FROM materials WHERE id=?",
                (identity,),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        blob_path = self.files / Path(row[6]).name if row[6] else None
        return CachedContent(
            extracted=Extracted.model_validate_json(row[0]),
            fetched=row[1],
            etag=row[2] or "",
            modified=row[3] or "",
            sha256=row[4] or "",
            size=row[5] or 0,
            blob=blob_path,
        )

    def blob(self, identity: str) -> Path | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT blob FROM materials WHERE id=?", (identity,)).fetchone()
        return self.files / Path(row[0]).name if row and row[0] else None

    def coverage(self, course_id: int) -> dict[str, int]:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT COUNT(*),COUNT(extracted) FROM materials WHERE course=?", (course_id,)
            ).fetchone()
        return {"discovered": row[0], "indexed": row[1], "pending": row[0] - row[1]}

    def search(self, query: str, course_id: int, limit: int) -> list[SearchHit]:
        tokens = query.split()[:20]
        if not tokens:
            return []
        expression = " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT m.data,s.page,snippet(search,2,'','', ' ... ',48) "
                "FROM search s JOIN materials m ON m.id=s.material "
                "WHERE search MATCH ? AND m.course=? "
                "AND json_extract(m.data,'$.kind') NOT LIKE 'private_%' ORDER BY rank LIMIT ?",
                (expression, course_id, limit),
            ).fetchall()
        return [
            SearchHit(
                material_id=(m := Material.model_validate_json(row[0])).id,
                title=m.title,
                url=m.url,
                number=int(row[1]),
                text=row[2],
            )
            for row in rows
        ]

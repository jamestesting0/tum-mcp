import hashlib
import json
import os
import re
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
                CREATE TABLE IF NOT EXISTS retired_blobs (name TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS account (generation TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS materials (
                    id TEXT PRIMARY KEY, course INTEGER, data TEXT NOT NULL,
                    fetched REAL, extracted TEXT, blob TEXT, size INTEGER DEFAULT 0,
                    etag TEXT DEFAULT '', modified TEXT DEFAULT '', sha256 TEXT DEFAULT '');
                CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
                    material UNINDEXED, page UNINDEXED, text);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(materials)").fetchall()}
            if "partial_text" not in columns:
                db.execute("ALTER TABLE materials ADD COLUMN partial_text INTEGER DEFAULT 0")
                db.execute("""UPDATE materials SET partial_text=1
                    WHERE instr(extracted, '"clipped":true')>0
                    OR instr(extracted, 'Text limit reached')>0""")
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
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='membership'"
            ).fetchone():
                db.execute(
                    "CREATE TABLE IF NOT EXISTS membership (parent TEXT, child TEXT, PRIMARY "
                    "KEY(parent,child))"
                )
                db.execute(
                    "INSERT OR IGNORE INTO membership SELECT "
                    "json_extract(data,'$.parent_id'),id FROM materials WHERE "
                    "json_extract(data,'$.parent_id') IS NOT NULL"
                )
            db.execute("CREATE INDEX IF NOT EXISTS membership_child ON membership(child)")
            account = db.execute("SELECT generation FROM account").fetchone()
            if account is None or account[0] != generation:
                self._clear(db)
                db.execute("DELETE FROM account")
                db.execute("INSERT INTO account VALUES (?)", (generation,))
            self._expire(db)
        self._collect()
        self.database.chmod(0o600)

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database, timeout=30)

    def _collect(self) -> None:
        # Keep the retirement record through commit. Retry a failed unlink on reopen.
        with closing(self.connect()) as db, db:
            if not db.execute("SELECT 1 FROM retired_blobs LIMIT 1").fetchone():
                return
            db.execute("BEGIN IMMEDIATE")
            live = {row[0] for row in db.execute("SELECT blob FROM materials WHERE blob <> ''")}
            for (name,) in db.execute("SELECT name FROM retired_blobs").fetchall():
                if name not in live and re.fullmatch(r"[a-f0-9]{64}\.(?:bin|pdf)", name):
                    try:
                        (self.files / name).unlink(missing_ok=True)
                    except OSError:
                        continue
                db.execute("DELETE FROM retired_blobs WHERE name=?", (name,))

    def _remove_many(self, db: sqlite3.Connection, ids: list[str]) -> None:
        if not ids:
            return
        args = (json.dumps(ids),)
        db.execute(
            """INSERT OR IGNORE INTO retired_blobs SELECT blob FROM materials
            WHERE blob <> '' AND id IN (SELECT value FROM json_each(?))""",
            args,
        )
        if len(ids) == 1:
            db.execute("DELETE FROM search WHERE material=?", (ids[0],))
        else:
            db.execute(
                "DELETE FROM search WHERE material IN (SELECT value FROM json_each(?))", args
            )
        db.execute("DELETE FROM membership WHERE child IN (SELECT value FROM json_each(?))", args)
        db.execute("DELETE FROM membership WHERE parent IN (SELECT value FROM json_each(?))", args)
        db.execute("DELETE FROM materials WHERE id IN (SELECT value FROM json_each(?))", args)

    def _clear(self, db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM search")
        db.execute("DELETE FROM membership")
        db.execute("DELETE FROM materials")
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
        expired = [
            row[0]
            for row in db.execute(
                "SELECT id FROM materials WHERE fetched IS NOT NULL AND fetched < ?", (cutoff,)
            )
        ]
        self._remove_many(db, expired)
        removed = bool(expired)
        tracked_bytes = db.execute("SELECT COALESCE(SUM(size), 0) FROM materials").fetchone()[0]
        if _db_bytes(db) + tracked_bytes > CACHE_BYTES:
            retiring = {row[0] for row in db.execute("SELECT name FROM retired_blobs")}
            with os.scandir(self.files) as entries:
                file_bytes = sum(
                    entry.stat(follow_symlinks=False).st_size
                    for entry in entries
                    if entry.is_file(follow_symlinks=False) and entry.name not in retiring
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
                self._remove_many(db, [identity])
                removed = True
        if removed:
            db.commit()
            db.execute("VACUUM")

    def put_materials(
        self,
        materials: list[Material],
        *,
        replace_course: int | None = None,
        complete_folder: Material | None = None,
    ) -> None:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany(
                "INSERT OR IGNORE INTO membership VALUES (?,?)",
                [(m.parent_id, m.id) for m in materials if m.parent_id],
            )
            if complete_folder is not None:
                db.execute(
                    "DELETE FROM membership WHERE parent=? AND child NOT IN (SELECT value "
                    "FROM json_each(?))",
                    (complete_folder.id, json.dumps([m.id for m in materials])),
                )
            course = complete_folder.course_id if complete_folder else replace_course
            if course is not None:
                rows = db.execute(
                    "SELECT id,json_extract(data,'$.parent_id') FROM materials WHERE course=?",
                    (course,),
                ).fetchall()
                ids = {m.id for m in materials}
                if complete_folder is not None:
                    ids.update(key for key, parent in rows if not parent)
                    ids.add(complete_folder.id)
                children_by_parent: dict[str, list[str]] = {}
                for parent, child in db.execute(
                    "SELECT parent,child FROM membership JOIN materials ON materials.id=child "
                    "WHERE course=?",
                    (course,),
                ):
                    children_by_parent.setdefault(parent, []).append(child)
                queue = deque(ids)
                while queue:
                    for child in children_by_parent.get(queue.popleft(), ()):
                        if child not in ids:
                            ids.add(child)
                            queue.append(child)
                if complete_folder is not None:
                    # Only this folder and its former descendants are in scope.
                    prior = {key for key, parent in rows if parent == complete_folder.id}
                    queue = deque(prior)
                    while queue:
                        for child in children_by_parent.get(queue.popleft(), ()):
                            if child not in prior:
                                prior.add(child)
                                queue.append(child)
                    rows = [row for row in rows if row[0] in prior]
                self._remove_many(db, [key for key, _ in rows if key not in ids])
                db.execute(
                    """UPDATE materials SET data=json_set(data,'$.parent_id',
                    (SELECT min(parent) FROM membership WHERE child=materials.id))
                    WHERE course=? AND json_extract(data,'$.parent_id') IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM membership WHERE child=materials.id
                        AND parent=json_extract(materials.data,'$.parent_id'))
                    AND EXISTS (SELECT 1 FROM membership WHERE child=materials.id)""",
                    (course,),
                )
            db.executemany(
                "INSERT INTO materials(id,course,data) VALUES (?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data,course=excluded.course",
                [
                    (material.id, material.course_id, material.model_dump_json())
                    for material in materials
                ],
            )

        self._collect()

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
                "SELECT data FROM materials JOIN membership ON child=id WHERE course=? "
                "AND parent=?"
                "ORDER BY materials.rowid LIMIT ?",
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
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT blob FROM materials WHERE id=?", (material.id,)).fetchone()
            if old is None:
                raise MoodleError(ErrorCode.RESOURCE_UNSUPPORTED, "Refresh the material listing.")
            if body:
                suffix = ".pdf" if body.startswith(b"%PDF-") else ".bin"
                digest = hashlib.sha256(body).hexdigest()
                blob = hashlib.sha256((material.id + ":" + digest).encode()).hexdigest() + suffix
                private_write(self.files / blob, body)
            if old[0] and old[0] != blob:
                db.execute("INSERT OR IGNORE INTO retired_blobs VALUES (?)", (old[0],))
            db.execute("DELETE FROM search WHERE material=?", (material.id,))
            db.execute(
                "UPDATE materials SET fetched=?,extracted=?,blob=?,size=?,"
                "etag=?,modified=?,sha256=?,partial_text=? WHERE id=?",
                (
                    time.time(),
                    extracted.model_dump_json(),
                    blob,
                    len(body),
                    etag,
                    modified,
                    digest,
                    extracted.partial_text,
                    material.id,
                ),
            )
            db.executemany(
                "INSERT INTO search(material,page,text) VALUES (?,?,?)",
                [(material.id, page.number, page.text) for page in extracted.pages],
            )
            self._expire(db)

        self._collect()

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
                "SELECT COUNT(*),COUNT(extracted),SUM(partial_text) FROM materials WHERE course=?",
                (course_id,),
            ).fetchone()
        result = {"discovered": row[0], "indexed": row[1], "pending": row[0] - row[1]}
        if row[2]:
            result["partial_text"] = row[2]
        return result

    @staticmethod
    def _expression(query: str) -> str:
        tokens = query.split()[:20]
        if not tokens:
            return ""
        return " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)

    def match_count(self, query: str, course_id: int) -> int:
        expression = self._expression(query)
        if not expression:
            return 0
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT count(*) FROM search s JOIN materials m ON m.id=s.material WHERE "
                "search MATCH ? AND m.course=? AND json_extract(m.data,'$.kind') NOT LIKE "
                "'private_%'",
                (expression, course_id),
            ).fetchone()[0]

    def search(self, query: str, course_id: int, limit: int, offset: int = 0) -> list[SearchHit]:
        expression = self._expression(query)
        if not expression:
            return []
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT m.data,s.page,snippet(search,2,'','', ' ... ',48) "
                "FROM search s JOIN materials m ON m.id=s.material "
                "WHERE search MATCH ? AND m.course=? "
                "AND json_extract(m.data,'$.kind') NOT LIKE 'private_%' ORDER BY rank, "
                "s.rowid LIMIT ? OFFSET ?",
                (expression, course_id, limit, offset),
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

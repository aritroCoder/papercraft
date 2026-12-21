"""SQLite persistence. Each operation owns its connection, including worker calls."""

import re
import sqlite3
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Tag:
    id: int
    name: str
    color: str


@dataclass(frozen=True)
class Paper:
    path: str
    title: str
    authors: str = ""
    year: str = ""
    abstract: str = ""
    pages: int = 0
    size: int = 0
    mtime_ns: int = 0
    status: str = "ready"
    detail: str = ""
    bookmarked: bool = False
    notes: str = ""
    page: int = 0
    tags: tuple[Tag, ...] = ()
    doi: str = ""
    # Shelf within the folder: seeds are mapped in Explore, others are kept for a survey.
    seed: bool = False


@dataclass(frozen=True)
class Note:
    """A notebook page. Pages belong to a library folder, not to a single paper."""

    id: int
    root: str
    section: str
    title: str
    body: str = ""
    ink: str = "[]"
    updated: float = 0.0


class Library:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS papers (
                    path TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    authors TEXT NOT NULL DEFAULT '',
                    year TEXT NOT NULL DEFAULT '',
                    abstract TEXT NOT NULL DEFAULT '',
                    pages INTEGER NOT NULL DEFAULT 0,
                    size INTEGER NOT NULL DEFAULT 0,
                    mtime_ns INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ready',
                    detail TEXT NOT NULL DEFAULT '',
                    bookmarked INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    page INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS library_files (
                    root TEXT NOT NULL,
                    path TEXT NOT NULL REFERENCES papers(path),
                    seed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (root, path)
                );
                CREATE TABLE IF NOT EXISTS paper_text (
                    path TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    page INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    ocr INTEGER NOT NULL,
                    PRIMARY KEY (path, page)
                );
                CREATE TABLE IF NOT EXISTS tags (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,
                    color TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_tags (
                    path TEXT NOT NULL REFERENCES papers(path) ON DELETE CASCADE,
                    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
                    PRIMARY KEY (path, tag_id)
                );
                CREATE INDEX IF NOT EXISTS paper_tags_by_tag ON paper_tags(tag_id);
                CREATE TABLE IF NOT EXISTS metadata_checks (
                    path TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL,
                    retry_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    root TEXT NOT NULL,
                    section TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    ink TEXT NOT NULL DEFAULT '[]',
                    updated REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS notes_by_root ON notes(root);
            """)
            if "progress" not in {row[1] for row in db.execute("PRAGMA table_info(tags)")}:
                db.execute("ALTER TABLE tags ADD COLUMN progress INTEGER NOT NULL DEFAULT 0")
            if "doi" not in {row[1] for row in db.execute("PRAGMA table_info(papers)")}:
                db.execute("ALTER TABLE papers ADD COLUMN doi TEXT NOT NULL DEFAULT ''")
            if "seed" not in {row[1] for row in db.execute("PRAGMA table_info(library_files)")}:
                db.execute("ALTER TABLE library_files ADD COLUMN seed INTEGER NOT NULL DEFAULT 0")
                # Seeds used to live only in saved maps; keep each folder's latest selection.
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='reference_maps'").fetchone():
                    db.execute("""
                        UPDATE library_files SET seed=1 WHERE path IN (
                            SELECT s.value FROM reference_maps m, json_each(m.payload,'$.seeds') s
                            WHERE m.rowid=(SELECT rowid FROM reference_maps
                                WHERE root=library_files.root AND json_valid(payload)
                                ORDER BY used DESC LIMIT 1))
                    """)
            db.execute("PRAGMA user_version=4")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, path: str) -> Paper | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM papers WHERE path=?", (path,)).fetchone()
            tags = (
                db.execute(
                    "SELECT t.id,t.name,t.color FROM tags t JOIN paper_tags pt ON t.id=pt.tag_id "
                    "WHERE pt.path=? ORDER BY t.name_key",
                    (path,),
                ).fetchall()
                if row
                else []
            )
        return Paper(**dict(row), tags=tuple(Tag(**dict(t)) for t in tags)) if row else None

    def papers(self, root: str) -> list[Paper]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT p.*, f.seed FROM papers p JOIN library_files f ON p.path=f.path
                WHERE f.root=? ORDER BY p.title COLLATE NOCASE, p.path
            """,
                (root,),
            ).fetchall()
            tagged = db.execute(
                "SELECT pt.path,t.id,t.name,t.color FROM tags t "
                "JOIN paper_tags pt ON t.id=pt.tag_id "
                "JOIN library_files f ON f.path=pt.path "
                "WHERE f.root=? ORDER BY t.name_key",
                (root,),
            ).fetchall()
        assignments: dict[str, list[Tag]] = {}
        for item in tagged:
            assignments.setdefault(item["path"], []).append(
                Tag(item["id"], item["name"], item["color"])
            )
        return [
            Paper(
                **{**dict(row), "seed": bool(row["seed"])},
                tags=tuple(assignments.get(row["path"], ())),
            )
            for row in rows
        ]

    def tags(self) -> list[Tag]:
        with self.connect() as db:
            rows = db.execute("SELECT id,name,color FROM tags ORDER BY name_key").fetchall()
        return [Tag(**dict(row)) for row in rows]

    def save_tag(self, name: str, color: str, tag_id: int | None = None) -> Tag:
        name = name.strip()
        if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
            raise ValueError("Use a tag name of 1–80 characters without line breaks.")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Choose a color in #RRGGBB format.")
        color = color.lower()
        with self.connect() as db:
            try:
                if tag_id is None:
                    result = db.execute(
                        "INSERT INTO tags(name,name_key,color) VALUES (?,?,?)",
                        (name, name.casefold(), color),
                    )
                    tag_id = result.lastrowid
                else:
                    result = db.execute(
                        "UPDATE tags SET name=?,name_key=?,color=? WHERE id=?",
                        (name, name.casefold(), color, tag_id),
                    )
                    if not result.rowcount:
                        raise ValueError("This tag no longer exists.")
            except sqlite3.IntegrityError as error:
                raise ValueError("A tag with this name already exists.") from error
        return Tag(tag_id, name, color)

    def progress_tags(self) -> set[int]:
        """Reading-progress tags; every other tag describes a paper's topic."""
        with self.connect() as db:
            return {row[0] for row in db.execute("SELECT id FROM tags WHERE progress=1")}

    def set_tag_progress(self, tag_id: int, progress: bool):
        with self.connect() as db:
            db.execute("UPDATE tags SET progress=? WHERE id=?", (int(progress), tag_id))

    def delete_tag(self, tag_id: int):
        with self.connect() as db:
            db.execute("DELETE FROM tags WHERE id=?", (tag_id,))

    def set_paper_tags(self, path: str, tag_ids):
        # One transaction: a stale tag ID must not discard existing assignments.
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM papers WHERE path=?", (path,)).fetchone():
                raise ValueError("This paper is no longer in the library.")
            db.execute("DELETE FROM paper_tags WHERE path=?", (path,))
            try:
                db.executemany(
                    "INSERT INTO paper_tags(path,tag_id) VALUES (?,?)",
                    [(path, tag_id) for tag_id in set(tag_ids)],
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("One of these tags no longer exists.") from error

    def upsert(self, root: str, paper: Paper, *, connection=None):
        # Imports can register the DOI and PDF in one transaction. Other callers
        # still own one connection per operation.
        # Reindexing metadata must never overwrite a reader's own state.
        with self.connect() if connection is None else nullcontext(connection) as db:
            db.execute(
                """
                INSERT INTO papers
                    (path,title,authors,year,abstract,pages,size,mtime_ns,status,detail,doi)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title,authors=excluded.authors,year=excluded.year,
                    abstract=excluded.abstract,pages=excluded.pages,size=excluded.size,
                    mtime_ns=excluded.mtime_ns,status=excluded.status,detail=excluded.detail,
                    doi=excluded.doi
            """,
                (
                    paper.path,
                    paper.title,
                    paper.authors,
                    paper.year,
                    paper.abstract,
                    paper.pages,
                    paper.size,
                    paper.mtime_ns,
                    paper.status,
                    paper.detail,
                    paper.doi,
                ),
            )
            db.execute(
                "INSERT OR IGNORE INTO library_files(root,path) VALUES (?,?)", (root, paper.path)
            )
            db.execute("DELETE FROM metadata_checks WHERE path=?", (paper.path,))

    def metadata_due(self, path: str, stamp: str) -> bool:
        with self.connect() as db:
            row = db.execute(
                "SELECT fingerprint,retry_at FROM metadata_checks WHERE path=?", (path,)
            ).fetchone()
        return not row or row["fingerprint"] != stamp or row["retry_at"] <= time.time()

    def save_metadata(self, paper: Paper, stamp: str, retry_after=86400):
        """Update bibliographic fields without touching reader state or folder membership."""
        with self.connect() as db:
            result = db.execute(
                "UPDATE papers SET title=?,authors=?,year=?,abstract=?,doi=?,status=?,detail=? "
                "WHERE path=? AND size=? AND mtime_ns=?",
                (
                    paper.title,
                    paper.authors,
                    paper.year,
                    paper.abstract,
                    paper.doi,
                    paper.status,
                    paper.detail,
                    paper.path,
                    paper.size,
                    paper.mtime_ns,
                ),
            )
            if result.rowcount:
                db.execute(
                    "INSERT OR REPLACE INTO metadata_checks VALUES (?,?,?)",
                    (paper.path, stamp, time.time() + retry_after),
                )

    def attach(self, root: str, path: str):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO library_files(root,path) VALUES (?,?)", (root, path))

    def set_seed(self, root: str, path: str, seed: bool, *, connection=None):
        with self.connect() if connection is None else nullcontext(connection) as db:
            db.execute(
                "UPDATE library_files SET seed=? WHERE root=? AND path=?", (int(seed), root, path)
            )

    def detach(self, root: str, path: str):
        with self.connect() as db:
            db.execute("DELETE FROM library_files WHERE root=? AND path=?", (root, path))

    def reconcile(self, root: str, seen: set[str]):
        """Remove stale folder membership, keeping notes if a file returns later.

        Papers added without a PDF ("missing") stay until their PDF is chosen or removed.
        """
        with self.connect() as db:
            existing = db.execute(
                "SELECT f.path FROM library_files f JOIN papers p ON p.path=f.path "
                "WHERE f.root=? AND p.status!='missing'",
                (root,),
            ).fetchall()
            db.executemany(
                "DELETE FROM library_files WHERE root=? AND path=?",
                [(root, row[0]) for row in existing if row[0] not in seen],
            )

    def set_reader_state(self, path: str, **values):
        if not values or not values.keys() <= {"bookmarked", "notes", "page"}:
            raise ValueError("Only reader state can be updated")
        columns = ",".join(f"{key}=?" for key in values)
        with self.connect() as db:
            db.execute(f"UPDATE papers SET {columns} WHERE path=?", (*values.values(), path))

    def notes(self, root: str) -> list[Note]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM notes WHERE root=? ORDER BY section COLLATE NOCASE, updated DESC",
                (root,),
            ).fetchall()
        return [Note(**dict(row)) for row in rows]

    def note(self, note_id: int) -> Note | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        return Note(**dict(row)) if row else None

    def create_note(self, root: str, section: str, title: str, body: str = "") -> Note:
        now = time.time()
        with self.connect() as db:
            note_id = db.execute(
                "INSERT INTO notes(root,section,title,body,updated) VALUES (?,?,?,?,?)",
                (root, section, title, body, now),
            ).lastrowid
        return Note(note_id, root, section, title, body, "[]", now)

    def save_note(self, note_id: int, *, connection=None, **values) -> bool:
        if not values or not values.keys() <= {"section", "title", "body", "ink"}:
            raise ValueError("Only note content can be updated")
        columns = ",".join(f"{key}=?" for key in values)
        with self.connect() if connection is None else nullcontext(connection) as db:
            result = db.execute(
                f"UPDATE notes SET {columns},updated=? WHERE id=?",
                (*values.values(), time.time(), note_id),
            )
        return bool(result.rowcount)

    def delete_note(self, note_id: int):
        with self.connect() as db:
            db.execute("DELETE FROM notes WHERE id=?", (note_id,))

    def rename_section(self, root: str, old: str, new: str):
        with self.connect() as db:
            db.execute("UPDATE notes SET section=? WHERE root=? AND section=?", (new, root, old))

    def adopt_paper_notes(self, root: str, path: str, title: str, body: str):
        """Move a paper's legacy plain-text notes into a notebook page in one transaction."""
        with self.connect() as db:
            db.execute(
                "INSERT INTO notes(root,section,title,body,updated) VALUES (?,?,?,?,?)",
                (root, "Paper notes", title, body, time.time()),
            )
            db.execute("UPDATE papers SET notes='' WHERE path=?", (path,))

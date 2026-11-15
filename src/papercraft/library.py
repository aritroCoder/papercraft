"""SQLite persistence. Each operation owns its connection, including worker calls."""

import sqlite3
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path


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
                PRAGMA user_version=1;
            """)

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
        return Paper(**dict(row)) if row else None

    def papers(self, root: str) -> list[Paper]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT p.* FROM papers p JOIN library_files f ON p.path=f.path
                WHERE f.root=? ORDER BY p.title COLLATE NOCASE, p.path
            """,
                (root,),
            ).fetchall()
        return [Paper(**dict(row)) for row in rows]

    def upsert(self, root: str, paper: Paper, *, connection=None):
        # Imports can register the DOI and PDF in one transaction. Other callers
        # still own one connection per operation.
        # Reindexing metadata must never overwrite a reader's own state.
        with self.connect() if connection is None else nullcontext(connection) as db:
            db.execute(
                """
                INSERT INTO papers
                    (path,title,authors,year,abstract,pages,size,mtime_ns,status,detail)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title,authors=excluded.authors,year=excluded.year,
                    abstract=excluded.abstract,pages=excluded.pages,size=excluded.size,
                    mtime_ns=excluded.mtime_ns,status=excluded.status,detail=excluded.detail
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
                ),
            )
            db.execute("INSERT OR IGNORE INTO library_files VALUES (?,?)", (root, paper.path))

    def attach(self, root: str, path: str):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO library_files VALUES (?,?)", (root, path))

    def reconcile(self, root: str, seen: set[str]):
        """Remove stale folder membership, keeping notes if a file returns later."""
        with self.connect() as db:
            existing = db.execute("SELECT path FROM library_files WHERE root=?", (root,)).fetchall()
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

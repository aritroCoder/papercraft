"""Folder-scoped reviews. Sources are shared, decisions and bibliography membership are not."""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, replace

from papercraft.incoming_citations import paper_identities
from papercraft.reference_maps import folder_key
from papercraft.references import ReferencePaper

DECISIONS = ("Unreviewed", "Included", "Maybe", "Excluded")


@dataclass
class Entry:
    decision: str = "Unreviewed"
    note: str = ""
    cited: bool = False


def local_source(paper):
    return ReferencePaper(
        "local:" + paper.path,
        paper.title,
        paper.authors,
        paper.year,
        paper.abstract,
        doi=paper.doi,
        local_paths=(paper.path,),
    )


def identities(paper):
    # Never infer sameness from a title. Preprints and published versions can differ.
    return (*paper_identities(paper), *("local:" + p for p in paper.local_paths), paper.id)


def citation_stem(paper):
    author = re.split(r";| and ", paper.authors)[0].split(",")[0].split()
    word = next((w for w in paper.title.split() if len(w) > 3), "")
    year = paper.year if paper.year.isdecimal() else ""
    value = (author[-1] if author else "paper") + year + word
    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]", "", ascii_text.lower())[:55] or "paper"


def merged(old, new):
    """Retain richer metadata and local links when a provider returns a sparse result."""
    values = {k: v for k, v in asdict(new).items() if v and k != "id"}
    values["local_paths"] = tuple(dict.fromkeys(old.local_paths + new.local_paths))
    return replace(old, **values)


class ReviewStore:
    def __init__(self, library):
        self.library = library
        self.root = ""
        self.current = None
        self.default = None
        self.members = {}
        self.sources = {}
        self.keys = {}
        self.aliases = {}
        self.paths = set()
        self.settings = {}
        with library.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY, root TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
                    settings TEXT NOT NULL DEFAULT '{}', active INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(root,name)
                );
                CREATE TABLE IF NOT EXISTS discoveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    review INTEGER NOT NULL REFERENCES reviews ON DELETE CASCADE,
                    created INTEGER NOT NULL DEFAULT (unixepoch()),
                    search TEXT NOT NULL, results TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS review_sources (
                    id INTEGER PRIMARY KEY, root TEXT NOT NULL, metadata TEXT NOT NULL,
                    citekey TEXT NOT NULL, UNIQUE(root,citekey)
                );
                CREATE TABLE IF NOT EXISTS review_aliases (
                    root TEXT NOT NULL, identity TEXT NOT NULL,
                    source INTEGER NOT NULL REFERENCES review_sources ON DELETE CASCADE,
                    PRIMARY KEY(root,identity)
                );
                CREATE TABLE IF NOT EXISTS review_entries (
                    review INTEGER NOT NULL REFERENCES reviews ON DELETE CASCADE,
                    source INTEGER NOT NULL REFERENCES review_sources ON DELETE CASCADE,
                    decision TEXT NOT NULL DEFAULT 'Unreviewed', note TEXT NOT NULL DEFAULT '',
                    cited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(review,source)
                );
            """)

    def open(self, root, papers):
        self.root = folder_key(root) if root else ""
        self.current = self.default = None
        self.sources.clear()
        self.aliases.clear()
        self.keys.clear()
        self.members.clear()
        self.settings.clear()
        self.paths = set()
        self.local = {}
        if not root:
            return
        with self.library.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO reviews(root,name) VALUES(?,?)",
                (self.root, "Default review"),
            )
            rows = db.execute(
                "SELECT id,active FROM reviews WHERE root=? ORDER BY id", (self.root,)
            ).fetchall()
            self.default = rows[0]["id"]
            current = next((row["id"] for row in rows if row["active"]), self.default)
            for row in db.execute("SELECT * FROM review_sources WHERE root=?", (self.root,)):
                data = json.loads(row["metadata"])
                data["local_paths"] = tuple(data["local_paths"])
                self.sources[row["id"]] = ReferencePaper(**data)
                self.keys[row["id"]] = row["citekey"]
            self.aliases.update(
                db.execute("SELECT identity,source FROM review_aliases WHERE root=?", (self.root,))
            )
        self.sync_library(papers)
        self.select(current)

    def sync_library(self, papers):
        self.paths = {p.path for p in papers}
        if not self.default:
            return
        changed = [p for p in papers if p != self.local.get(p.path)]
        if changed:
            self.add([local_source(p) for p in changed], review=self.default)
        self.local = {p.path: p for p in papers}

    def reviews(self):
        with self.library.connect() as db:
            return db.execute(
                """
                SELECT r.id,r.name,count(e.source) AS total,
                       count(CASE WHEN e.decision != 'Unreviewed' THEN 1 END) AS reviewed
                FROM reviews r LEFT JOIN review_entries e ON r.id=e.review
                WHERE r.root=? GROUP BY r.id ORDER BY r.id
            """,
                (self.root,),
            ).fetchall()

    def create(self, name, papers=()):
        name = name.strip()
        if not name or any(row["name"].casefold() == name.casefold() for row in self.reviews()):
            raise ValueError("Enter a unique review name.")
        with self.library.connect() as db:
            row = db.execute("INSERT INTO reviews(root,name) VALUES(?,?)", (self.root, name))
        self.select(row.lastrowid)
        self.add(papers)

    def select(self, review):
        with self.library.connect() as db:
            row = db.execute(
                "SELECT settings FROM reviews WHERE root=? AND id=?", (self.root, review)
            ).fetchone()
            if not row:
                raise ValueError("Review does not belong to this folder.")
            db.execute("UPDATE reviews SET active=(id=?) WHERE root=?", (review, self.root))
            self.settings = json.loads(row[0])
            self.current = review
            self.members = {
                r["source"]: Entry(r["decision"], r["note"], bool(r["cited"]))
                for r in db.execute(
                    "SELECT * FROM review_entries WHERE review=? ORDER BY rowid", (review,)
                )
            }

    def configure(self, **changes):
        if not self.current or all(self.settings.get(k) == v for k, v in changes.items()):
            return
        updated = self.settings | changes
        with self.library.connect() as db:
            db.execute(
                "UPDATE reviews SET settings=? WHERE id=?", (json.dumps(updated), self.current)
            )
        self.settings = updated

    def find(self, paper):
        if paper:
            for alias in identities(paper):
                if alias in self.aliases:
                    return self.aliases[alias]
        return None

    def paper(self, source):
        paper = self.sources[source]
        return replace(paper, local_paths=tuple(p for p in paper.local_paths if p in self.paths))

    def add(self, papers, *, review=None):
        """Snapshot metadata without importing a PDF. Re-adding preserves all review work."""
        ids = self.register(papers)
        self.enroll(ids, review)
        return ids

    def enroll(self, ids, review=None):
        review = review or self.current
        if not review or not ids:
            return
        with self.library.connect() as db:
            db.executemany(
                "INSERT OR IGNORE INTO review_entries(review,source) VALUES(?,?)",
                [(review, i) for i in ids],
            )
        if self.current == review:
            for i in ids:
                self.members.setdefault(i, Entry())

    def register(self, papers, aliases=None):
        """Resolve shared keys without changing a review when previewing citations."""
        if not self.root or not papers:
            return []
        aliases = aliases or {}
        ids = []
        used = {key.casefold() for key in self.keys.values()}
        with self.library.connect() as db:
            for paper in papers:
                linked = aliases.get(paper.id, ())
                source = self.find(paper) or next(
                    (self.aliases[a] for a in linked if a in self.aliases), None
                )
                clean = replace(paper, references_status="", lookup_status="", detail="")
                if source is None:
                    stem = citation_stem(clean)
                    key = stem
                    suffix = 2
                    while key in used:
                        key = f"{stem}{suffix}"
                        suffix += 1
                    used.add(key)
                    source = db.execute(
                        "INSERT INTO review_sources(root,metadata,citekey) VALUES(?,?,?)",
                        (self.root, json.dumps(asdict(clean)), key),
                    ).lastrowid
                    self.keys[source] = key
                    self.sources[source] = clean
                else:
                    old = self.sources[source]
                    updated = merged(old, clean)
                    if clean.id.startswith("local:") and old.source:
                        # A local PDF often has less reliable title and author metadata.
                        updated = merged(clean, old)
                        updated = replace(updated, id=old.id)
                    if updated != self.sources[source]:
                        db.execute(
                            "UPDATE review_sources SET metadata=? WHERE id=?",
                            (json.dumps(asdict(updated)), source),
                        )
                        self.sources[source] = updated
                for alias in (*identities(paper), *linked):
                    if alias not in self.aliases:
                        db.execute(
                            "INSERT INTO review_aliases VALUES(?,?,?)", (self.root, alias, source)
                        )
                        self.aliases[alias] = source
                ids.append(source)
        return list(dict.fromkeys(ids))

    def remove(self, ids):
        """Drop entries from the current review. Shared sources keep their citation keys."""
        with self.library.connect() as db:
            db.executemany(
                "DELETE FROM review_entries WHERE review=? AND source=?",
                [(self.current, i) for i in ids],
            )
        for i in ids:
            self.members.pop(i, None)

    def update(self, ids, **changes):
        self.save_entries({i: replace(self.members[i], **changes) for i in ids})

    def save_entries(self, entries):
        with self.library.connect() as db:
            db.executemany(
                """UPDATE review_entries SET decision=?,note=?,cited=?
                              WHERE review=? AND source=?""",
                [(e.decision, e.note, e.cited, self.current, i) for i, e in entries.items()],
            )
        self.members.update(entries)

    def rename_key(self, source, key):
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]+", key):
            raise ValueError("Use letters, numbers, dots, dashes, colons or underscores.")
        if any(k.casefold() == key.casefold() and i != source for i, k in self.keys.items()):
            raise ValueError("This citation key is already used in this library.")
        with self.library.connect() as db:
            db.execute("UPDATE review_sources SET citekey=? WHERE id=?", (key, source))
        self.keys[source] = key

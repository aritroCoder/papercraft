"""Persistent citation relationships shared by all Explore maps in a library."""

import hashlib
import json
import time
from dataclasses import asdict

from papercraft.doi_matching import title_key
from papercraft.metadata_providers import doi_value
from papercraft.openalex import work_id

REFRESH_SECONDS = 7 * 24 * 3600


def reference_identity(ref):
    doi = doi_value(ref.get("DOI"))
    identifier = work_id(ref.get("_openalex_id"))
    if doi:
        return "doi:" + doi
    if identifier:
        return "openalex:" + identifier
    if ref.get("_entry_id"):
        return ref["_entry_id"]
    text = title_key(ref.get("unstructured") or "")
    if not text and ref.get("article-title"):
        text = "|".join(
            title_key(ref.get(field) or "") for field in ("article-title", "author", "year")
        )
    if not text:
        text = json.dumps(ref, sort_keys=True)
    return "entry:" + hashlib.sha256(text.encode()).hexdigest()[:24]


def pdf_identity(paper):
    return f"pdf:v2:{paper.size}:{paper.mtime_ns}:{paper.path}"


def merge_references(first, second):
    records = {reference_identity(ref): ref for ref in first}
    for ref in second:
        key = reference_identity(ref)
        records[key] = {
            **records.get(key, {}),
            **{field: value for field, value in ref.items() if value},
        }
    return list(records.values())


class CitationIndex:
    def __init__(self, library):
        self.library = library
        with library.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS citation_bibliographies (
                    identity TEXT PRIMARY KEY, payload TEXT NOT NULL, checked REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS citation_papers (
                    identity TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS citation_incoming (
                    identity TEXT PRIMARY KEY, payload TEXT NOT NULL, checked REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS citation_migrations (
                    root TEXT PRIMARY KEY
                );
            """)

    def bibliography(self, identity):
        return self.bibliographies([identity]).get(identity, ([], None))

    def bibliographies(self, identities):
        return {
            row["identity"]: (json.loads(row["payload"]), row["checked"])
            for row in self._records("citation_bibliographies", identities)
        }

    def _records(self, table, identities):
        identities = list(dict.fromkeys(identities))
        if not identities:
            return
        with self.library.connect() as db:
            for offset in range(0, len(identities), 500):
                batch = identities[offset : offset + 500]
                placeholders = ", ".join("?" for _ in batch)
                # Table names come only from citation-index readers.
                yield from db.execute(
                    f"SELECT * FROM {table} WHERE identity IN ({placeholders})", batch
                )

    def save_bibliography(self, identity, references, *, checked=False):
        with self.library.connect() as db:
            # Serialize read/merge/write with other writers using this library.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload, checked FROM citation_bibliographies WHERE identity=?",
                (identity,),
            ).fetchone()
            previous, last = (json.loads(row["payload"]), row["checked"]) if row else ([], 0)
            db.execute(
                "INSERT OR REPLACE INTO citation_bibliographies VALUES (?,?,?)",
                (
                    identity,
                    json.dumps(merge_references(previous, references)),
                    time.time() if checked else last,
                ),
            )

    def papers(self, identities):
        from papercraft.references import ReferencePaper

        result = {}
        for row in self._records("citation_papers", identities):
            payload = json.loads(row["payload"])
            payload["local_paths"] = tuple(payload["local_paths"])
            result[row["identity"]] = ReferencePaper(**payload)
        return result

    def citing_works(self, identities):
        cutoff = time.time() - REFRESH_SECONDS
        return {
            row["identity"]: json.loads(row["payload"])
            for row in self._records("citation_incoming", identities)
            if row["checked"] >= cutoff
        }

    def save_citing_works(self, results):
        if not results:
            return
        checked = time.time()
        with self.library.connect() as db:
            db.executemany(
                "INSERT OR REPLACE INTO citation_incoming VALUES (?,?,?)",
                [(key, json.dumps(works), checked) for key, works in results.items()],
            )

    def save_paper(self, paper, alias=None):
        payload = asdict(paper)
        payload.update(
            local_paths=(), detail="", lookup_status="", references_status="", needs_doi=False
        )
        with self.library.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM citation_papers WHERE identity=?", (paper.id,)
            ).fetchone()
            if row:
                old = json.loads(row["payload"])
                for field in (
                    "abstract",
                    "authors",
                    "year",
                    "venue",
                    "publication_type",
                    "publisher",
                    "volume",
                    "issue",
                    "pages",
                    "preview_url",
                    "landing_url",
                    "openalex_id",
                    "semantic_id",
                    "europe_pmc_id",
                    "pdf_url",
                    "citation",
                    "source",
                ):
                    if not payload[field]:
                        payload[field] = old.get(field, "")
            db.executemany(
                "INSERT OR REPLACE INTO citation_papers VALUES (?,?)",
                [(key, json.dumps(payload)) for key in dict.fromkeys((paper.id, alias)) if key],
            )

    def import_legacy_maps(self, root, maps, papers):
        with self.library.connect() as db:
            if db.execute("SELECT 1 FROM citation_migrations WHERE root=?", (root,)).fetchone():
                return
        for graph in maps.legacy_maps(root, papers):
            self.import_map(graph, papers)
        with self.library.connect() as db:
            db.execute("INSERT OR IGNORE INTO citation_migrations VALUES (?)", (root,))

    def import_map(self, graph, papers):
        """Reuse discoverable edges from an older map without treating its caps as coverage."""
        if not graph:
            return
        local = {paper.path: paper for paper in papers}
        adjacency = {}
        order = {identity: i for i, identity in enumerate(graph.nodes)}
        for source, target in sorted(
            graph.edges, key=lambda edge: (order[edge[0]], order[edge[1]])
        ):
            node = graph.nodes[target]
            ref = {
                "_entry_id": node.id,
                "_pdf": bool(node.citation),
                "DOI": node.doi,
                "_openalex_id": node.openalex_id,
                "article-title": node.title,
                "author": node.authors,
                "year": node.year,
                "unstructured": node.citation,
            }
            adjacency.setdefault(source, []).append(ref)
        for identity, references in adjacency.items():
            node = graph.nodes[identity]
            if node.doi or node.openalex_id:
                self.save_bibliography(identity, references)
            for path in node.local_paths:
                if path in local:
                    self.save_bibliography(pdf_identity(local[path]), references)

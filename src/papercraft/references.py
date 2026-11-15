"""Bounded citation discovery from Crossref metadata, with a persistent response cache.

Only titles and DOI identifiers leave the device. PDFs are never uploaded.
"""

import hashlib
import html
import json
import re
import time
import unicodedata
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from threading import Event
from urllib.parse import quote

import httpx

from papercraft.library import Library, Paper


class DiscoveryError(Exception):
    """An actionable, credential-free error for the Explore UI."""


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event):
    if cancel.is_set():
        raise Cancelled()


def title_key(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def normalize_doi(value: str) -> str:
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/|^doi:\s*", "", value.strip(), flags=re.I)
    if not re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", value, flags=re.I) or len(value) > 500:
        raise DiscoveryError("Enter a DOI such as 10.1234/example, or its doi.org URL.")
    return value.casefold()


def plain(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


@dataclass(frozen=True)
class ReferencePaper:
    id: str
    title: str
    authors: str = ""
    year: str = ""
    abstract: str = ""
    doi: str = ""
    pdf_url: str = ""
    local_paths: tuple[str, ...] = ()
    detail: str = ""


@dataclass
class ReferenceGraph:
    nodes: dict[str, ReferencePaper] = field(default_factory=dict)
    edges: set[tuple[str, str]] = field(default_factory=set)
    levels: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    depth: int = 1
    complete: bool = False
    truncated: bool = False

    def snapshot(self):
        return ReferenceGraph(
            dict(self.nodes),
            set(self.edges),
            dict(self.levels),
            list(self.warnings),
            self.depth,
            self.complete,
            self.truncated,
        )

    def parents(self, identity):
        return sorted(a for a, b in self.edges if b == identity and a != b)

    def warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)


class ReferenceStore:
    """Independent tables: folder membership remains owned by the PDF indexer."""

    def __init__(self, library: Library):
        self.library = library
        with library.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reference_cache (
                    key TEXT PRIMARY KEY, payload TEXT NOT NULL, saved REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reference_links (
                    path TEXT PRIMARY KEY, doi TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL
                );
            """)

    def cached(self, key):
        with self.library.connect() as db:
            row = db.execute("SELECT * FROM reference_cache WHERE key=?", (key,)).fetchone()
        if row and time.time() - row["saved"] < 7 * 24 * 3600:
            try:
                return json.loads(row["payload"])
            except ValueError:
                pass
        return None

    def cache(self, key, payload):
        with self.library.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO reference_cache VALUES (?,?,?)",
                (key, json.dumps(payload), time.time()),
            )

    def register_import(self, root: str, paper: Paper, doi: str):
        with self.library.connect() as db:
            self.library.upsert(root, paper, connection=db)
            if doi:
                self.link(paper, doi, connection=db)

    def link(self, paper: Paper, doi: str, *, connection=None):
        with self.library.connect() if connection is None else nullcontext(connection) as db:
            db.execute(
                "INSERT OR REPLACE INTO reference_links VALUES (?,?,?,?)",
                (paper.path, normalize_doi(doi), paper.size, paper.mtime_ns),
            )

    def linked_doi(self, paper: Paper):
        with self.library.connect() as db:
            row = db.execute(
                "SELECT doi FROM reference_links WHERE path=? AND size=? AND mtime_ns=?",
                (paper.path, paper.size, paper.mtime_ns),
            ).fetchone()
        return row["doi"] if row else ""


class CrossrefClient:
    base_url = "https://api.crossref.org"

    def __init__(self, store: ReferenceStore, cancel: Event, client=None, interval=1.0):
        self.store = store
        self.cancel = cancel
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(20, connect=8),
            follow_redirects=False,
            headers={"User-Agent": "Papercraft/Explore (desktop citation explorer)"},
        )
        self.interval = interval
        self.last_request = 0.0

    def close(self):
        self.client.close()

    def request(self, path, params=None):
        check_cancel(self.cancel)
        key = path + json.dumps(params or {}, sort_keys=True)
        cached = self.store.cached(key)
        if cached is not None:
            return cached
        for attempt in range(3):
            delay = max(0, self.last_request + self.interval - time.monotonic())
            if self.cancel.wait(delay):
                raise Cancelled()
            try:
                self.last_request = time.monotonic()
                response = self.client.get(self.base_url + path, params=params)
                check_cancel(self.cancel)
                if response.status_code == 404:
                    return None
                if response.status_code in {429, 502, 503, 504}:
                    if attempt == 2:
                        raise DiscoveryError(
                            "Crossref is busy or rate-limited. Try Build map later."
                        )
                    try:
                        wait = min(10, max(1, float(response.headers.get("Retry-After", 2))))
                    except ValueError:
                        wait = 2
                    if self.cancel.wait(wait):
                        raise Cancelled()
                    continue
                response.raise_for_status()
                payload = response.json()["message"]
                if not isinstance(payload, dict):
                    raise ValueError()
                self.store.cache(key, payload)
                return payload
            except (httpx.HTTPError, ValueError, KeyError) as error:
                raise DiscoveryError(
                    "Could not read Crossref metadata. Check your connection and retry."
                ) from error
        return None

    def work(self, doi):
        return self.request("/works/" + quote(normalize_doi(doi), safe=""))

    def resolve(self, paper: Paper):
        linked = self.store.linked_doi(paper)
        if linked:
            return self.work(linked)
        if len(title_key(paper.title)) < 10:
            return None
        response = self.request("/works", {"query.bibliographic": paper.title[:500], "rows": 10})
        candidates = []
        for item in (response or {}).get("items", []):
            titles = item.get("title") or []
            if titles and title_key(plain(titles[0])) == title_key(paper.title):
                candidate = parse_work(item)
                if paper.year and candidate.year and paper.year != candidate.year:
                    continue
                candidates.append(item)
        # Ambiguous titles require a user-supplied DOI, not a best-score guess.
        unique = {normalize_doi(item["DOI"]): item for item in candidates if item.get("DOI")}
        if len(unique) == 1:
            item = next(iter(unique.values()))
            doi = normalize_doi(item["DOI"])
            # Title search includes the whole work record. Reuse it for subsequent
            # DOI lookups, including a rebuild without a network connection.
            self.store.cache("/works/" + quote(doi, safe="") + "{}", item)
            self.store.link(paper, doi)
            return item
        return None


def parse_work(item: dict) -> ReferencePaper:
    doi = normalize_doi(item["DOI"])
    titles = item.get("title") or [doi]
    authors = "; ".join(
        " ".join(filter(None, [a.get("given"), a.get("family")])) or a.get("name", "")
        for a in (item.get("author") or [])[:30]
    )
    dates = (item.get("published") or item.get("issued") or {}).get("date-parts") or [[]]
    year = str(dates[0][0]) if dates[0] else ""
    # A PDF link alone is not evidence of open access. Require an explicit CC license.
    open_license = any(
        re.match(
            r"https?://creativecommons\.org/(?:licenses|publicdomain)/", license.get("URL", "")
        )
        and (license.get("delay-in-days") or 0) == 0
        for license in (item.get("license") or [])
    )
    pdf_url = next(
        (
            link.get("URL", "")
            for link in item.get("link", [])
            if link.get("content-type") == "application/pdf" and open_license
        ),
        "",
    )
    return ReferencePaper(
        "doi:" + doi,
        plain(titles[0])[:1000],
        authors[:2000],
        year,
        plain(item.get("abstract") or "")[:20000],
        doi,
        pdf_url,
    )


def reference_stub(item, parent, index):
    doi = ""
    if item.get("DOI"):
        try:
            doi = normalize_doi(item["DOI"])
        except DiscoveryError:
            pass
    identity = (
        "doi:" + doi
        if doi
        else "entry:"
        + hashlib.sha256(
            f"{parent}:{index}:{json.dumps(item, sort_keys=True)}".encode()
        ).hexdigest()[:24]
    )
    title = item.get("article-title") or item.get("unstructured") or doi or "Unresolved reference"
    return ReferencePaper(
        identity,
        plain(title)[:1000],
        plain(item.get("author") or ""),
        str(item.get("year") or ""),
        doi=doi,
        detail="" if doi else "No DOI in the deposited bibliography; this branch cannot expand.",
    )


def build_graph(papers, depth, client, cancel, progress=None, max_nodes=200, max_references=50):
    if not 1 <= depth <= 4:
        raise ValueError("Reference depth must be between 1 and 4.")
    graph = ReferenceGraph(depth=depth)
    papers = list(papers)
    if len(papers) > max_nodes:
        papers = papers[:max_nodes]
        graph.truncated = True
        graph.warn(f"Only the first {max_nodes} seeds are shown. Select fewer seeds to see others.")
    documents = {}
    frontier = deque()
    # Add every local seed before traversing so a seed reached by a citation stays level 0.
    for paper in papers:
        identity = "local:" + paper.path
        graph.nodes[identity] = ReferencePaper(
            identity,
            paper.title,
            paper.authors,
            paper.year,
            paper.abstract,
            local_paths=(paper.path,),
            detail="Not resolved yet.",
        )
        graph.levels[identity] = 0
    try:
        for paper in papers:
            check_cancel(cancel)
            local_id = "local:" + paper.path
            if progress:
                progress(graph.snapshot(), "Matching " + paper.title)
            item = client.resolve(paper)
            if not item:
                graph.nodes[local_id] = replace(
                    graph.nodes[local_id],
                    detail="No exact title match in Crossref. Link a DOI to resolve this seed.",
                )
                graph.warn("Some seeds could not be matched. Select them and use Link DOI.")
                continue
            work = parse_work(item)
            previous = graph.nodes.get(work.id)
            paths = (*previous.local_paths, paper.path) if previous else (paper.path,)
            graph.nodes.pop(local_id)
            graph.levels.pop(local_id)
            graph.nodes[work.id] = replace(work, local_paths=paths)
            graph.levels[work.id] = 0
            documents[work.id] = item
            if not previous:
                frontier.append(work.id)
        visited = set()
        while frontier:
            check_cancel(cancel)
            identity = frontier.popleft()
            if identity in visited:
                continue
            visited.add(identity)
            node = graph.nodes[identity]
            level = graph.levels[identity]
            if progress:
                progress(graph.snapshot(), f"Level {level} · {node.title}")
            item = documents.get(identity)
            if item is None and node.doi:
                item = client.work(node.doi)
                if item:
                    graph.nodes[identity] = replace(parse_work(item), local_paths=node.local_paths)
                else:
                    graph.nodes[identity] = replace(
                        node,
                        detail="This DOI is not available in Crossref. Branch not expanded.",
                    )
                    graph.warn("Some referenced DOIs are unavailable in Crossref.")
            if item is None or level >= depth:
                continue
            references = item.get("reference") or []
            if not references:
                graph.nodes[identity] = replace(
                    graph.nodes[identity],
                    detail="No references deposited with Crossref.",
                )
            if len(references) > max_references:
                graph.truncated = True
            for index, ref in enumerate(references[:max_references]):
                child = reference_stub(ref, identity, index)
                if child.id == identity:
                    continue
                if child.id not in graph.nodes:
                    if len(graph.nodes) >= max_nodes:
                        graph.truncated = True
                        continue
                    graph.nodes[child.id] = child
                    graph.levels[child.id] = level + 1
                    if child.doi:
                        frontier.append(child.id)
                graph.edges.add((identity, child.id))
                if not child.doi:
                    graph.warn(
                        "References without a DOI appear as unexpanded bibliographic entries."
                    )
        graph.complete = True
    except Cancelled:
        graph.warn("Discovery cancelled. The partial map is preserved.")
    except DiscoveryError as error:
        graph.warn(str(error))
    if graph.truncated:
        graph.warn(
            f"Partial map: {max_nodes} paper limit, {max_references} references per paper. "
            "Select fewer seeds to explore another branch."
        )
    return graph

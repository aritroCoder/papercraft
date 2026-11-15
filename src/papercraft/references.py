"""Bounded citation discovery from scholarly metadata sources, with a persistent response cache.

Only bibliographic metadata leaves the device. PDFs are never uploaded.
"""

import hashlib
import html
import json
import re
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from threading import Event
from urllib.parse import quote

import httpx

from papercraft.doi_matching import (
    arxiv_dois,
    author_agrees,
    bibliographic_match,
    corroborates_pdf,
    extract_dois,
    frontmatter_match,
    frontmatter_queries,
    frontmatter_text,
    pdf_evidence,
    title_key,
    words,
    years,
)
from papercraft.library import Library, Paper
from papercraft.openalex import normalize_work as openalex_work
from papercraft.openalex import work_id as openalex_id


class DiscoveryError(Exception):
    """An actionable, credential-free error for the Explore UI."""


class LookupIncomplete(DiscoveryError):
    pass


class ProviderError(DiscoveryError):
    """A provider failure that another independent source may recover from."""


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event):
    if cancel.is_set():
        raise Cancelled()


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
    needs_doi: bool = False
    source: str = ""
    openalex_id: str = ""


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
                CREATE TABLE IF NOT EXISTS reference_overrides (
                    entry TEXT PRIMARY KEY, doi TEXT NOT NULL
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

    def reference_doi(self, identity):
        with self.library.connect() as db:
            row = db.execute(
                "SELECT doi FROM reference_overrides WHERE entry=?",
                (identity,),
            ).fetchone()
        return row["doi"] if row else ""

    def link_reference(self, identity, doi):
        with self.library.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO reference_overrides VALUES (?,?)",
                (identity, normalize_doi(doi)),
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
        self.network_requests = 0
        self.reference_matches = {}
        self.missing_works = set()
        self.provider_errors = {}
        self.notices = []
        self.ambiguous = False
        self.progress = lambda _message: None

    def close(self):
        self.client.close()

    def request(self, path, params=None, provider="crossref"):
        check_cancel(self.cancel)
        base_url, name = {
            "crossref": (self.base_url, "Crossref"),
            "datacite": ("https://api.datacite.org", "DataCite"),
            "openalex": ("https://api.openalex.org", "OpenAlex"),
        }[provider]
        key = (provider + ":" if provider != "crossref" else "") + path
        key += json.dumps(params or {}, sort_keys=True)
        cached = self.store.cached(key)
        if cached is not None:
            return cached
        if provider in self.provider_errors:
            raise ProviderError(self.provider_errors[provider])
        for attempt in range(3):
            delay = max(0, self.last_request + self.interval - time.monotonic())
            if self.cancel.wait(delay):
                raise Cancelled()
            try:
                if self.network_requests >= 400:
                    raise DiscoveryError(
                        "Automatic lookup reached its request limit. Select fewer seeds and retry."
                    )
                self.network_requests += 1
                self.last_request = time.monotonic()
                response = self.client.get(base_url + path, params=params)
                check_cancel(self.cancel)
                if response.status_code == 404:
                    return None
                if response.status_code in {429, 502, 503, 504}:
                    if attempt == 2:
                        raise ProviderError(f"{name} is busy or rate-limited. Try Build map later.")
                    try:
                        wait = min(10, max(1, float(response.headers.get("Retry-After", 2))))
                    except ValueError:
                        wait = 2
                    if self.cancel.wait(wait):
                        raise Cancelled()
                    continue
                response.raise_for_status()
                payload = response.json()
                if provider != "openalex":
                    payload = payload["message" if provider == "crossref" else "data"]
                if not isinstance(payload, (dict, list) if provider == "datacite" else dict):
                    raise ValueError()
                self.store.cache(key, payload)
                return payload
            except (httpx.HTTPError, ValueError, KeyError) as error:
                raise ProviderError(
                    f"Could not read {name} metadata. Check your connection and retry."
                ) from error
        return None

    def optional_request(self, path, params=None, provider="crossref"):
        try:
            return self.request(path, params, provider)
        except ProviderError as error:
            self.provider_errors[provider] = str(error)
            if str(error) not in self.notices:
                self.notices.append(str(error))
            return None

    def incomplete_lookup(self):
        if self.provider_errors:
            raise LookupIncomplete(
                "Automatic lookup is incomplete because a metadata service is unavailable. "
                "Try Build map later; manual linking is not required yet."
            )

    def openalex_work(self, identity):
        identifier = openalex_id(identity)
        path = identifier or "https://doi.org/" + normalize_doi(identity)
        record = self.optional_request("/works/" + quote(path, safe=""), provider="openalex")
        item = openalex_work(record) if record else None
        # A DOI lookup must never attach metadata for a different DOI.
        if item and not identifier and item["DOI"] != normalize_doi(identity):
            return None
        return item

    def enrich(self, item):
        if item.get("_openalex_checked") or item.get("_registry") == "OpenAlex":
            return item
        if item.get("abstract") and item.get("reference"):
            return item
        extra = self.openalex_work(item["DOI"])
        if not extra:
            if "openalex" not in self.provider_errors:
                return self.remember_work({**item, "_openalex_checked": True})
            return item
        merged = {**item, "_openalex_checked": True, "_openalex_id": extra["_openalex_id"]}
        added = False
        for attribute in ("abstract", "reference"):
            if not merged.get(attribute) and extra.get(attribute):
                merged[attribute] = extra[attribute]
                added = True
        if added:
            merged["_registry"] = item.get("_registry", "Crossref") + " + OpenAlex"
        return self.remember_work(merged)

    def work(self, doi):
        if openalex_id(doi):
            item = self.openalex_work(doi)
            if item:
                return self.remember_work(item)
            self.incomplete_lookup()
            return None
        doi = normalize_doi(doi)
        if doi in self.missing_works:
            return None
        item = self.optional_request("/works/" + quote(doi, safe=""))
        if item is None:
            record = self.optional_request("/dois/" + quote(doi, safe=""), provider="datacite")
            item = datacite_work(record) if record else None
        if item is None:
            item = self.openalex_work(doi)
        if item:
            return self.remember_work(self.enrich(item))
        self.incomplete_lookup()
        self.missing_works.add(doi)
        return None

    def remember_work(self, item):
        if item.get("DOI"):
            doi = normalize_doi(item["DOI"])
            self.store.cache("/works/" + quote(doi, safe="") + "{}", item)
        return item

    def openalex_search(self, query, matches):
        response = self.optional_request(
            "/works", {"search": query[:500], "per-page": 20}, provider="openalex"
        )
        found = {}
        for record in (response or {}).get("results", []):
            if record.get("is_retracted") or record.get("is_paratext"):
                continue
            item = openalex_work(record)
            if item and matches(item):
                identity = item.get("DOI") or item["_openalex_id"]
                found[identity] = item
        return found

    def search_match(self, title="", authors="", year="", citation="", reference=None):
        self.ambiguous = False
        query = " ".join(filter(None, [title, authors, str(year)])) if title else citation
        if len(title_key(query)) < 10:
            return None
        response = self.optional_request(
            "/works", {"query.bibliographic": query[:1000], "rows": 20}
        )

        def collect(items):
            matches = {}
            for item in items:
                if not item.get("DOI"):
                    continue
                matched = bibliographic_match(item, title, authors, str(year), citation)
                if not matched and reference and not title:
                    # All journal coordinates must agree when no article title is available.
                    journal = reference.get("journal-title", "")
                    volume = str(reference.get("volume") or "")
                    page = str(reference.get("first-page") or "")
                    matched = bool(
                        journal
                        and volume
                        and page
                        and year
                        and author_agrees(item, authors)
                        and str(year) in years(item)
                        and any(
                            title_key(journal) == title_key(j)
                            for j in item.get("container-title", [])
                        )
                        and volume == str(item.get("volume") or "")
                        and page == re.split(r"[-–]", str(item.get("page") or ""))[0]
                    )
                if matched:
                    try:
                        matches[normalize_doi(item["DOI"])] = item
                    except DiscoveryError:
                        continue
            return matches

        matches = collect((response or {}).get("items", []))
        if not matches:
            records = (
                self.optional_request(
                    "/dois",
                    {
                        "query": " ".join(words(query)),
                        "page[size]": 20,
                    },
                    provider="datacite",
                )
                or []
            )
            records = [
                r
                for r in records
                if (r.get("attributes", {}).get("types") or {}).get("resourceTypeGeneral")
                in {"Text", "Preprint", "JournalArticle", "ConferencePaper", "Book", "BookChapter"}
            ]
            matches = collect(datacite_work(record) for record in records)
        if not matches:
            matches = self.openalex_search(
                title or query,
                lambda item: (
                    bool(collect([item]))
                    or (
                        not item.get("DOI")
                        and bibliographic_match(item, title, authors, str(year), citation)
                    )
                ),
            )
        # Provider relevance is not identity evidence: competing works remain unresolved.
        if len(matches) == 1:
            return self.remember_work(self.enrich(next(iter(matches.values()))))
        self.ambiguous = len(matches) > 1
        self.incomplete_lookup()
        return None

    def resolve(self, paper: Paper):
        check_cancel(self.cancel)
        linked = self.store.linked_doi(paper)
        if linked:
            item = self.work(linked)
            if item:
                return item
        evidence = pdf_evidence(paper.path, self.cancel)
        local_abstract = paper.abstract
        ocr_error = None
        if evidence.needs_ocr:
            from papercraft.ai import ChatError
            from papercraft.ocr import prepare_text

            try:
                prepared = prepare_text(
                    self.store.library, paper.path, "", self.cancel, self.progress, max_pages=2
                )
                text = "\n".join(prepared.pages)
                from papercraft.indexing import extract_abstract

                local_abstract = local_abstract or extract_abstract(text)
                evidence.frontmatter = frontmatter_text(prepared.pages[0] if prepared.pages else "")
                identifiers = extract_dois(frontmatter_text(text)) + arxiv_dois(
                    frontmatter_text(text)
                )
                evidence.identifiers = list(dict.fromkeys(evidence.identifiers + identifiers))[:6]
            except ChatError as error:
                check_cancel(self.cancel)
                ocr_error = error
        check_cancel(self.cancel)
        matches = {}
        for doi in evidence.identifiers:
            try:
                item = self.work(doi)
            except LookupIncomplete:
                continue
            if item and corroborates_pdf(item, paper.title, evidence, doi):
                matches[normalize_doi(item["DOI"])] = item
        if len(matches) == 1:
            item = next(iter(matches.values()))
        else:
            lookup_error = None
            try:
                item = self.search_match(paper.title, paper.authors, paper.year)
            except LookupIncomplete as error:
                lookup_error = error
                item = None
            if not item and evidence.frontmatter and not self.ambiguous:
                found = {}
                for query in frontmatter_queries(evidence.frontmatter):
                    found.update(
                        self.openalex_search(
                            query,
                            lambda candidate: frontmatter_match(
                                candidate, evidence.frontmatter, paper.year
                            ),
                        )
                    )
                if len(found) == 1:
                    item = self.remember_work(next(iter(found.values())))
            if not item and lookup_error:
                raise lookup_error
        if item and item.get("DOI"):
            self.store.link(paper, item["DOI"])
        if not item:
            if ocr_error:
                raise DiscoveryError(
                    "Local title recognition failed. Open the paper and retry."
                ) from ocr_error
            self.incomplete_lookup()
        elif not item.get("abstract") and local_abstract:
            item = {
                **item,
                "abstract": local_abstract,
                "_registry": item.get("_registry", "Crossref") + " + local PDF abstract",
            }
        return item

    def resolve_reference(self, reference, identity):
        check_cancel(self.cancel)
        manual = self.store.reference_doi(identity)
        if manual:
            return self.work(manual)
        if openalex_id(reference.get("_openalex_id")):
            return self.work(reference["_openalex_id"])
        key = json.dumps(reference, sort_keys=True)
        if key in self.reference_matches:
            return self.reference_matches[key]
        title = plain(reference.get("article-title") or "")
        authors = plain(reference.get("author") or "")
        year = str(reference.get("year") or "")
        citation = plain(reference.get("unstructured") or "")
        candidates = list(dict.fromkeys([*extract_dois(citation), *arxiv_dois(citation)]))
        resolved = None
        if len(candidates) == 1:
            item = self.work(candidates[0])
            if item and (not title or bibliographic_match(item, title, authors, year)):
                resolved = item
        if resolved is None:
            if not citation:
                citation = " ".join(
                    str(reference.get(field) or "")
                    for field in (
                        "author",
                        "journal-title",
                        "year",
                        "volume",
                        "first-page",
                    )
                ).strip()
            if title or len(words(citation)) >= 5:
                resolved = self.search_match(title, authors, year, citation, reference)
        self.reference_matches[key] = resolved
        return resolved


def datacite_work(record):
    """Normalize a DataCite work, preserving reference direction and registry provenance."""
    data = record.get("attributes") or {}
    authors = []
    for creator in data.get("creators") or []:
        authors.append(
            {
                "given": creator.get("givenName", ""),
                "family": creator.get("familyName", ""),
                "name": creator.get("name", ""),
            }
        )
    references = []
    for relation in data.get("relatedIdentifiers") or []:
        if relation.get("relationType") not in {"References", "Cites"}:
            continue
        value = relation.get("relatedIdentifier", "")
        if relation.get("relatedIdentifierType", "").upper() == "DOI":
            references.append({"DOI": value})
        elif value:
            references.append({"unstructured": value})
    year = data.get("publicationYear")
    return {
        "DOI": data.get("doi") or record["id"],
        "title": [t["title"] for t in data.get("titles", []) if t.get("title")],
        "author": authors,
        "published": {"date-parts": [[year]] if year else []},
        "abstract": next(
            (
                d.get("description", "")
                for d in data.get("descriptions", [])
                if d.get("descriptionType") == "Abstract"
            ),
            "",
        ),
        "reference": references,
        "_registry": "DataCite",
    }


def parse_work(item: dict) -> ReferencePaper:
    doi = normalize_doi(item["DOI"]) if item.get("DOI") else ""
    identifier = openalex_id(item.get("_openalex_id"))
    if not doi and not identifier:
        raise DiscoveryError("The metadata record has no stable paper identifier.")
    titles = item.get("title") or [doi or identifier]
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
        "doi:" + doi if doi else "openalex:" + identifier,
        plain(titles[0])[:1000],
        authors[:2000],
        year,
        plain(item.get("abstract") or "")[:20000],
        doi,
        pdf_url,
        source=item.get("_registry", "Crossref"),
        openalex_id=identifier,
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
        detail="" if doi else "Looking for a DOI automatically…",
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
    if progress and hasattr(client, "progress"):
        client.progress = lambda message: progress(graph.snapshot(), message)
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
                    detail=(
                        "Automatic DOI lookup found no unique match. "
                        "If this paper has a DOI, use Link DOI to supply it."
                    ),
                    needs_doi=True,
                )
                graph.warn(
                    "Automatic matching needs help for seeds marked !. Select one to use Link DOI."
                )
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
            if item is None and (node.doi or node.openalex_id):
                item = client.work(node.doi or node.openalex_id)
                if item:
                    graph.nodes[identity] = replace(parse_work(item), local_paths=node.local_paths)
                else:
                    graph.nodes[identity] = replace(
                        node,
                        detail=(
                            "This paper is unavailable from the metadata sources. "
                            "Branch not expanded."
                        ),
                    )
                    graph.warn("Some referenced papers are unavailable from the metadata sources.")
            if item is None or level >= depth:
                continue
            references = item.get("reference") or []
            if not references:
                source = graph.nodes[identity].source or "the metadata sources"
                graph.nodes[identity] = replace(
                    graph.nodes[identity], detail=f"No references available from {source}."
                )
            if len(references) > max_references:
                graph.truncated = True
            for index, ref in enumerate(references[:max_references]):
                check_cancel(cancel)
                child = reference_stub(ref, identity, index)
                if not child.doi:
                    if child.id not in graph.nodes and len(graph.nodes) >= max_nodes:
                        graph.truncated = True
                        continue
                    if progress:
                        progress(graph.snapshot(), "Finding reference · " + child.title)
                    resolved = client.resolve_reference(ref, child.id)
                    if resolved:
                        child = parse_work(resolved)
                        documents[child.id] = resolved
                    else:
                        child = replace(
                            child,
                            needs_doi=True,
                            detail=(
                                "Automatic bibliography lookup found no unique DOI. "
                                "If this paper has a DOI, use Link DOI to expand it."
                            ),
                        )
                if child.id == identity:
                    continue
                if child.id not in graph.nodes:
                    if len(graph.nodes) >= max_nodes:
                        graph.truncated = True
                        continue
                    graph.nodes[child.id] = child
                    graph.levels[child.id] = level + 1
                    if child.doi or child.openalex_id:
                        frontier.append(child.id)
                graph.edges.add((identity, child.id))
                if child.needs_doi:
                    graph.warn(
                        "References still without a DOI are marked ! after automatic lookup. "
                        "Select a marked paper to link it manually."
                    )
        graph.complete = True
    except Cancelled:
        graph.warn("Discovery cancelled. The partial map is preserved.")
    except DiscoveryError as error:
        graph.warn(str(error))
    for notice in getattr(client, "notices", []):
        graph.warn(notice)
    if graph.truncated:
        graph.warn(
            f"Partial map: {max_nodes} paper limit, {max_references} references per paper. "
            "Select fewer seeds to explore another branch."
        )
    return graph

"""Bounded citation discovery from scholarly metadata sources, with a persistent response cache.

Only bibliographic metadata leaves the device. PDFs are never uploaded.
"""

import hashlib
import html
import json
import re
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from queue import Empty, SimpleQueue
from threading import Condition, Event, Lock, local
from urllib.parse import quote

import httpx

from papercraft.abstracts import abstract_markdown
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
from papercraft.reference_maps import MapStore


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
    preview_url: str = ""
    landing_url: str = ""
    venue: str = ""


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
        self.maps = MapStore(library)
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

    def __init__(self, store: ReferenceStore, cancel: Event, client=None, interval=None):
        self.store = store
        self.cancel = cancel
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(20, connect=8),
            follow_redirects=False,
            headers={"User-Agent": "Papercraft/Explore (desktop citation explorer)"},
        )
        self.interval = interval
        self.last_request = 0.0
        self._state_lock = Lock()
        self._slots = Condition(self._state_lock)
        self._active = {}
        self._concurrency = {"crossref": 1, "datacite": 4, "openalex": 4}
        self._blocked_until = {}
        self._request_locks = {}
        self._local = local()
        self._next_request = {}
        self._provider_interval = {}
        self.refresh_cache = False
        self._memory = {}
        self.network_requests = 0
        self.reference_matches = {}
        self.missing_works = set()
        self.provider_errors = {}
        self.notices = []
        self.ambiguous = False
        self.progress = lambda _message: None

    @property
    def ambiguous(self):
        return getattr(self._local, "ambiguous", False)

    @ambiguous.setter
    def ambiguous(self, value):
        self._local.ambiguous = value

    def close(self):
        self.client.close()

    def cache_key(self, path, params=None, provider="crossref"):
        return (
            (provider + ":" if provider != "crossref" else "")
            + path
            + json.dumps(params or {}, sort_keys=True)
        )

    def cached(self, key):
        if key in self._memory:
            return self._memory[key]
        if self.refresh_cache:
            return None
        payload = self.store.cached(key)
        if payload is not None:
            self._memory[key] = payload
        return payload

    def cache(self, key, payload):
        self._memory[key] = payload
        self.store.cache(key, payload)

    def request(self, path, params=None, provider="crossref"):
        # One request per cache key, even when multiple seeds cite the same work.
        key = self.cache_key(path, params, provider)
        with self._state_lock:
            lock = self._request_locks.setdefault(key, Lock())
        while not lock.acquire(timeout=0.1):
            check_cancel(self.cancel)
        try:
            return self._request(path, params, provider)
        finally:
            lock.release()

    @contextmanager
    def provider_slot(self, provider):
        with self._slots:
            while self._active.get(provider, 0) >= self._concurrency[provider]:
                check_cancel(self.cancel)
                self._slots.wait(0.1)
            self._active[provider] = self._active.get(provider, 0) + 1
        try:
            yield
        finally:
            with self._slots:
                self._active[provider] -= 1
                self._slots.notify_all()

    def provider_interval(self, provider):
        default = 0.15 if provider == "openalex" else 1.0
        return self._provider_interval.get(
            provider, default if self.interval is None else self.interval
        )

    def provider_limits(self, provider, response):
        # Crossref advertises both request rate and in-flight concurrency limits.
        with self._slots:
            try:
                limit = int(response.headers["x-concurrency-limit"])
                self._concurrency[provider] = max(1, min(4, limit))
                self._slots.notify_all()
            except (KeyError, ValueError):
                pass
            try:
                period = float(response.headers["x-rate-limit-interval"].removesuffix("s"))
                limit = float(response.headers["x-rate-limit-limit"])
                if period > 0 and limit > 0:
                    self._provider_interval[provider] = max(
                        self._provider_interval.get(provider, 0), 0.1, period / limit
                    )
            except (KeyError, ValueError):
                pass

    def _request(self, path, params=None, provider="crossref"):
        check_cancel(self.cancel)
        base_url, name = {
            "crossref": (self.base_url, "Crossref"),
            "datacite": ("https://api.datacite.org", "DataCite"),
            "openalex": ("https://api.openalex.org", "OpenAlex"),
        }[provider]
        key = self.cache_key(path, params, provider)
        cached = self.cached(key)
        if cached is not None:
            return None if cached == {"_not_found": True} else cached
        if provider in self.provider_errors:
            raise ProviderError(self.provider_errors[provider])
        for attempt in range(3):
            try:
                with self.provider_slot(provider):
                    # Services have independent pacing; one slow provider cannot stall the rest.
                    with self._state_lock:
                        if self.network_requests >= 400:
                            raise DiscoveryError(
                                "Automatic lookup reached its request limit. "
                                "Select fewer seeds and retry."
                            )
                        self.network_requests += 1
                        now = time.monotonic()
                        start = max(now, self._next_request.get(provider, 0))
                        self._next_request[provider] = start + self.provider_interval(provider)
                    while True:
                        if self.cancel.wait(max(0, start - time.monotonic())):
                            raise Cancelled()
                        # Re-reserve after a concurrent backoff instead of releasing a burst.
                        with self._state_lock:
                            blocked = self._blocked_until.get(provider, 0)
                            if start >= blocked:
                                break
                            start = max(blocked, self._next_request.get(provider, 0))
                            self._next_request[provider] = start + self.provider_interval(provider)
                    if provider in self.provider_errors:
                        raise ProviderError(self.provider_errors[provider])
                    self.last_request = time.monotonic()
                    response = self.client.get(base_url + path, params=params)
                    self.provider_limits(provider, response)
                check_cancel(self.cancel)
                if response.status_code == 404:
                    self.cache(key, {"_not_found": True})
                    return None
                if response.status_code in {429, 502, 503, 504}:
                    if attempt == 2:
                        raise ProviderError(f"{name} is busy or rate-limited. Try Build map later.")
                    try:
                        wait = min(10, max(1, float(response.headers.get("Retry-After", 2))))
                    except ValueError:
                        wait = 2
                    with self._state_lock:
                        self._next_request[provider] = max(
                            self._next_request.get(provider, 0), time.monotonic() + wait
                        )
                        self._blocked_until[provider] = time.monotonic() + wait
                        self._provider_interval[provider] = max(
                            self.provider_interval(provider), wait
                        )
                    if self.cancel.wait(wait):
                        raise Cancelled()
                    continue
                response.raise_for_status()
                payload = response.json()
                if provider != "openalex":
                    payload = payload["message" if provider == "crossref" else "data"]
                if not isinstance(payload, (dict, list) if provider == "datacite" else dict):
                    raise ValueError()
                self.cache(key, payload)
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
            with self._state_lock:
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
        if item.get("_registry") == "OpenAlex" or (
            item.get("_openalex_checked") and item.get("author") and item.get("published")
        ):
            return item
        if all(item.get(field) for field in ("abstract", "reference", "author", "published")):
            return item
        extra = self.openalex_work(item["DOI"])
        if not extra:
            if "openalex" not in self.provider_errors:
                return self.remember_work({**item, "_openalex_checked": True})
            return item
        merged = {**item, "_openalex_checked": True, "_openalex_id": extra["_openalex_id"]}
        added = False
        for attribute in (
            "author",
            "published",
            "abstract",
            "reference",
            "container-title",
            "_preview_url",
            "_landing_url",
        ):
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

    def cached_work(self, doi):
        """Read prefetched titles without starting or waiting for another request."""
        item = self.cached(self.cache_key("/works/" + quote(normalize_doi(doi), safe="")))
        return item if item and item.get("DOI") else None

    def remember_work(self, item):
        if not item.get("DOI"):
            return item
        doi = normalize_doi(item["DOI"])
        key = self.cache_key("/works/" + quote(doi, safe=""))
        with self._state_lock:
            previous = self.cached(key)
            if (
                item.get("_registry") == "OpenAlex"
                and previous
                and previous.get("DOI")
                and previous.get("_registry") != "OpenAlex"
            ):
                merged = {
                    **previous,
                    "_openalex_id": item["_openalex_id"],
                    "_openalex_checked": True,
                }
                added = False
                for attribute in (
                    "author",
                    "published",
                    "abstract",
                    "reference",
                    "container-title",
                    "_preview_url",
                    "_landing_url",
                ):
                    if not merged.get(attribute) and item.get(attribute):
                        merged[attribute] = item[attribute]
                        added = True
                if added:
                    merged["_registry"] = previous.get("_registry", "Crossref") + " + OpenAlex"
                item = merged
            self.cache(key, item)
        return item

    def prefetch_references(self, references):
        """Resolve known reference identifiers in batches before individual fallbacks."""
        identifiers, dois = [], []
        for ref in references:
            identifier = openalex_id(ref.get("_openalex_id"))
            if identifier and identifier not in identifiers:
                identifiers.append(identifier)
            if ref.get("DOI"):
                try:
                    doi = normalize_doi(ref["DOI"])
                except DiscoveryError:
                    continue
                if doi not in dois:
                    dois.append(doi)
        missing_ids = [
            identity
            for identity in identifiers
            if self.cached(self.cache_key("/works/" + identity, provider="openalex")) is None
        ]
        missing_dois = [
            doi
            for doi in dois
            if self.cached(self.cache_key("/works/" + quote(doi, safe=""))) is None
        ]
        for identifier_type, values in (("openalex", missing_ids), ("doi", missing_dois)):
            if len(values) < 2:
                continue
            for offset in range(0, len(values), 50):
                batch = values[offset : offset + 50]
                response = self.optional_request(
                    "/works",
                    {"filter": identifier_type + ":" + "|".join(batch), "per-page": 50},
                    provider="openalex",
                )
                for record in (response or {}).get("results", []):
                    item = openalex_work(record)
                    if not item:
                        continue
                    key = item["_openalex_id"] if identifier_type == "openalex" else item["DOI"]
                    if key in batch:
                        self.cache(
                            self.cache_key("/works/" + item["_openalex_id"], provider="openalex"),
                            record,
                        )
                        self.remember_work(item)

        # OpenAlex does not index every publisher DOI. Resolve the remainder with
        # Crossref's repeated DOI filters (OR semantics), rather than N paced GETs.
        # Omitted records still use the existing individual/provider fallbacks.
        remaining = [
            doi
            for doi in missing_dois
            if self.cached(self.cache_key("/works/" + quote(doi, safe=""))) is None
            and "," not in doi  # A literal comma would introduce another filter.
        ]
        for offset in range(0, len(remaining), 50):
            batch = remaining[offset : offset + 50]
            if len(batch) < 2:
                continue
            self.progress(f"Loading publisher metadata · {len(batch)} papers in one request")
            response = self.optional_request(
                "/works", {"filter": ",".join("doi:" + doi for doi in batch), "rows": len(batch)}
            )
            for item in (response or {}).get("items", []):
                try:
                    doi = normalize_doi(item.get("DOI", ""))
                except DiscoveryError:
                    continue
                if doi in batch:
                    self.remember_work(item)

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

    def search_match(
        self, title="", authors="", year="", citation="", reference=None, frontmatter=""
    ):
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
                matched = (
                    frontmatter_match(item, frontmatter, str(year))
                    if frontmatter
                    else bibliographic_match(item, title, authors, str(year), citation)
                )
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
                        and (
                            frontmatter_match(item, frontmatter, str(year))
                            if frontmatter
                            else bibliographic_match(item, title, authors, str(year), citation)
                        )
                    )
                ),
            )
        # Provider relevance is not identity evidence: competing works remain unresolved.
        if len(matches) == 1:
            return self.remember_work(self.enrich(next(iter(matches.values()))))
        self.ambiguous = len(matches) > 1
        self.incomplete_lookup()
        return None

    def resolve(self, paper: Paper, *, text: str | None = None):
        """Resolve a local paper, optionally reusing text already prepared by the reader."""
        check_cancel(self.cancel)
        linked = self.store.linked_doi(paper) or paper.doi
        if linked:
            item = self.work(linked)
            if item:
                return item
        evidence = pdf_evidence(paper.path, self.cancel)
        local_abstract = paper.abstract
        ocr_error = None
        if evidence.needs_ocr and text is None:
            from papercraft.ai import ChatError
            from papercraft.ocr import prepare_text

            try:
                prepared = prepare_text(
                    self.store.library, paper.path, "", self.cancel, self.progress, max_pages=2
                )
                text = "\f".join(prepared.pages)
            except ChatError as error:
                check_cancel(self.cancel)
                ocr_error = error
        if text:
            from papercraft.indexing import extract_abstract

            local_abstract = local_abstract or extract_abstract(text.replace("\f", "\n"))
            evidence.frontmatter = frontmatter_text(text.split("\f")[0])
            identifiers = extract_dois(evidence.frontmatter) + arxiv_dois(evidence.frontmatter)
            evidence.identifiers = list(dict.fromkeys(evidence.identifiers + identifiers))[:6]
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
                    try:
                        candidate = self.search_match(
                            query, year=paper.year, frontmatter=evidence.frontmatter
                        )
                    except LookupIncomplete as error:
                        lookup_error = error
                        continue
                    if self.ambiguous:
                        found = {}
                        break
                    if candidate:
                        identity = candidate.get("DOI") or candidate["_openalex_id"]
                        found[identity] = candidate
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
        "container-title": [(data.get("container") or {}).get("title", "")],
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
    dates = next(
        (
            item[field]["date-parts"]
            for field in ("published-print", "published-online", "published", "issued")
            if (item.get(field) or {}).get("date-parts")
        ),
        [[]],
    )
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
        re.sub(r"(?i)^abstract\b[\s:—–-]*", "", abstract_markdown(item.get("abstract") or ""))[
            :20000
        ],
        doi,
        pdf_url,
        venue=plain("; ".join(filter(None, item.get("container-title") or [])))[:1000],
        source=item.get("_registry", "Crossref"),
        openalex_id=identifier,
        preview_url=item.get("_preview_url")
        or next(
            (
                link.get("URL", "")
                for link in item.get("link", [])
                if link.get("content-type") == "application/pdf"
            ),
            "",
        ),
        landing_url=item.get("_landing_url") or ("https://doi.org/" + doi if doi else ""),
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
        venue=plain(item.get("journal-title") or item.get("conference-name") or "")[:1000],
    )


def build_graph(
    papers, depth, client, cancel, progress=None, max_nodes=200, max_references=50, workers=4
):
    if not 1 <= depth <= 4:
        raise ValueError("Reference depth must be between 1 and 4.")
    graph = ReferenceGraph(depth=depth)
    papers = list(papers)
    if len(papers) > max_nodes:
        papers = papers[:max_nodes]
        graph.truncated = True
        graph.warn(f"Only the first {max_nodes} seeds are shown. Select fewer seeds to see others.")
    documents, frontier = {}, deque()
    depth_limited = False
    messages = SimpleQueue()
    last_progress = 0.0

    def report(message, force=False):
        nonlocal last_progress
        now = time.monotonic()
        if progress and (force or now - last_progress >= 0.2):
            last_progress = now
            progress(graph.snapshot(), message)

    if hasattr(client, "progress"):
        client.progress = messages.put  # Workers never read or mutate the graph.
    workers = max(1, min(4, workers))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="paper-lookup")
    stopped = Event()

    def parallel(function, values):
        """Refill on completion; apply in input order for stable graphs and caps."""

        def invoke(value):
            check_cancel(cancel)
            if stopped.is_set():
                raise Cancelled()
            return function(value)

        iterator = iter(enumerate(values))
        pending, ready = {}, {}
        next_result = 0

        def submit_next():
            entry = next(iterator, None)
            if entry is not None:
                index, value = entry
                pending[pool.submit(invoke, value)] = (index, value)

        for _ in range(workers):
            submit_next()
        while pending or ready:
            check_cancel(cancel)
            done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in done:
                index, value = pending.pop(future)
                ready[index] = (value, future)
                submit_next()
            try:
                report(messages.get_nowait())
            except Empty:
                pass
            while next_result in ready:
                value, future = ready.pop(next_result)
                check_cancel(cancel)
                yield value, future.result()
                next_result += 1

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
        report(f"Matching {len(papers)} seeds · up to {workers} parallel lookups", force=True)
        for matched, (paper, item) in enumerate(parallel(client.resolve, papers), 1):
            local_id = "local:" + paper.path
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
                report(f"Matching seeds · {matched}/{len(papers)} checked")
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
            report(f"Matching seeds · {matched}/{len(papers)} checked · {paper.title}")
        visited = set()
        while frontier:
            check_cancel(cancel)
            layer = [identity for identity in frontier if identity not in visited]
            frontier.clear()
            if not layer:
                break
            level = graph.levels[layer[0]]
            report(f"Level {level} · resolving {len(layer)} papers", force=True)
            check_cancel(cancel)

            missing = [identity for identity in layer if identity not in documents]
            # Snapshot identifiers for worker reads; only this coordinator mutates the graph.
            identities = {identity: graph.nodes[identity] for identity in missing}

            def fetch(identity, identities=identities):
                node = identities[identity]
                return client.work(node.doi or node.openalex_id)

            for loaded, (identity, item) in enumerate(parallel(fetch, missing), 1):
                node = graph.nodes[identity]
                documents[identity] = item
                if item:
                    work = parse_work(item)
                    graph.nodes[identity] = replace(
                        work, local_paths=node.local_paths, venue=work.venue or node.venue
                    )
                else:
                    graph.nodes[identity] = replace(
                        node, detail="This paper is unavailable. Branch not expanded."
                    )
                    graph.warn("Some referenced papers are unavailable from the metadata sources.")
                report(f"Loading paper details · {loaded}/{len(missing)} · level {level}")
            # Share the remaining capacity across the remaining levels. Otherwise a
            # wide first bibliography can fill the entire map before level 2 starts.
            remaining_levels = max(1, depth - level)
            capacity = max(0, max_nodes - len(graph.nodes))
            level_limit = len(graph.nodes) + (capacity + remaining_levels - 1) // remaining_levels
            reserved = set(graph.nodes)
            selected = []
            bibliographies = []
            for identity in layer:
                check_cancel(cancel)
                visited.add(identity)
                item = documents.get(identity)
                if item is None or graph.levels[identity] >= depth:
                    continue
                references = item.get("reference") or []
                if not references:
                    source = graph.nodes[identity].source or "the metadata sources"
                    graph.nodes[identity] = replace(
                        graph.nodes[identity], detail=f"No references available from {source}."
                    )
                if len(references) > max_references:
                    graph.truncated = True
                bibliographies.append((identity, deque(enumerate(references[:max_references]))))

            # Round-robin sampling gives every seed/parent a share, instead of allowing
            # the first few parents to monopolize the level's capacity.
            while any(refs for _identity, refs in bibliographies):
                for identity, refs in bibliographies:
                    if not refs:
                        continue
                    index, ref = refs.popleft()
                    stub = reference_stub(ref, identity, index)
                    if stub.id in reserved or len(reserved) < level_limit:
                        selected.append((identity, ref, stub))
                        reserved.add(stub.id)
                    else:
                        graph.truncated = True
                        if level < depth - 1:
                            depth_limited = True
            if selected and hasattr(client, "prefetch_references"):
                report(
                    f"Loading reference metadata · {len(selected)} citations · level {level + 1}",
                    force=True,
                )
                # Poll the batch like other work so cancellation and provider/OCR
                # messages continue to reach the UI while the network is busy.
                for _entry, _result in parallel(
                    client.prefetch_references, [[ref for _identity, ref, _stub in selected]]
                ):
                    pass

            def resolve_entry(entry):
                _identity, ref, child = entry
                if child.doi:
                    # The batch already has titles for most identifiers. Show those
                    # immediately; the next layer still performs normal enrichment.
                    cached = (
                        client.cached_work(child.doi) if hasattr(client, "cached_work") else None
                    )
                    if cached:
                        return parse_work(cached), None
                    return child, None
                resolved = client.resolve_reference(ref, child.id)
                if resolved:
                    return parse_work(resolved), resolved
                return replace(
                    child,
                    needs_doi=True,
                    detail=(
                        "Automatic bibliography lookup found no unique DOI. "
                        "If this paper has a DOI, use Link DOI to expand it."
                    ),
                ), None

            for (identity, _ref, _stub), (child, resolved) in parallel(resolve_entry, selected):
                check_cancel(cancel)
                if child.id == identity:
                    continue
                if child.id not in graph.nodes:
                    if len(graph.nodes) >= level_limit:
                        graph.truncated = True
                        continue
                    graph.nodes[child.id] = child
                    graph.levels[child.id] = graph.levels[identity] + 1
                    if child.doi or child.openalex_id:
                        frontier.append(child.id)
                if resolved:
                    documents[child.id] = resolved
                graph.edges.add((identity, child.id))
                if child.needs_doi:
                    graph.warn(
                        "References still without a DOI are marked ! after automatic lookup. "
                        "Select a marked paper to link it manually."
                    )
                report("Found reference · " + child.title)
        graph.complete = True
    except Cancelled:
        graph.warn("Discovery cancelled. The partial map is preserved.")
    except DiscoveryError as error:
        graph.warn(str(error))
    finally:
        stopped.set()
        pool.shutdown(wait=True, cancel_futures=True)
    for notice in getattr(client, "notices", []):
        graph.warn(notice)
    if depth_limited:
        graph.warn(
            "Some references were omitted to reserve space for deeper levels "
            f"within the {max_nodes}-paper limit."
        )
    reached = max(graph.levels.values(), default=0)
    if graph.complete and reached < depth and graph.nodes:
        graph.warn(
            f"Requested {depth} levels; reached level {reached}. "
            "No further papers could be expanded from the available references."
        )
    if graph.truncated:
        graph.warn(
            f"Partial map: {max_nodes} paper limit, {max_references} references per paper. "
            "Select fewer seeds to explore another branch."
        )
    return graph

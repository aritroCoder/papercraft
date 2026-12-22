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
from threading import Event, Lock, local
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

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
from papercraft.metadata_limits import SHARED_SCHEDULER, ProviderScheduler, ProviderUnavailable
from papercraft.metadata_providers import (
    PROVIDERS,
    SEMANTIC_FIELDS,
    decode_payload,
    semantic_work,
)
from papercraft.metadata_providers import (
    lookup as provider_lookup,
)
from papercraft.openalex import normalize_work as openalex_work
from papercraft.openalex import work_id as openalex_id
from papercraft.reference_maps import MapStore


class DiscoveryError(Exception):
    """An actionable, credential-free error for the Explore UI."""


class LookupIncomplete(DiscoveryError):
    pass


class LookupTimedOut(LookupIncomplete):
    pass


class ProviderError(DiscoveryError):
    """A provider failure that another independent source may recover from."""


class Cancelled(Exception):
    pass


SEARCH_PROVIDERS = ("openalex", "crossref", "semantic_scholar", "arxiv")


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
    citation: str = ""
    lookup_status: str = ""
    references_status: str = ""
    semantic_id: str = ""
    europe_pmc_id: str = ""
    publication_type: str = ""
    publisher: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""


@dataclass
class ReferenceGraph:
    nodes: dict[str, ReferencePaper] = field(default_factory=dict)
    edges: set[tuple[str, str]] = field(default_factory=set)
    levels: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    depth: int = 1
    complete: bool = False
    truncated: bool = False
    aliases: dict[str, str] = field(default_factory=dict, compare=False)
    interactive: bool = field(default=False, compare=False)
    parent_depth: int = 0

    def snapshot(self):
        return ReferenceGraph(
            dict(self.nodes),
            set(self.edges),
            dict(self.levels),
            list(self.warnings),
            self.depth,
            self.complete,
            self.truncated,
            dict(self.aliases),
            self.interactive,
            self.parent_depth,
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

    def register_import(self, root: str, paper: Paper, doi: str, seed: bool = False):
        with self.library.connect() as db:
            self.library.upsert(root, paper, connection=db)
            self.library.set_seed(root, paper.path, seed, connection=db)
            if doi:
                self.link(paper, doi, connection=db)

    def link(self, paper: Paper, doi: str, *, connection=None):
        with self.library.connect() if connection is None else nullcontext(connection) as db:
            db.execute(
                "INSERT OR REPLACE INTO reference_links VALUES (?,?,?,?)",
                (paper.path, normalize_doi(doi), paper.size, paper.mtime_ns),
            )

    def reference_doi(self, identity):
        return self.reference_dois([identity]).get(identity, "")

    def reference_dois(self, identities):
        identities = list(dict.fromkeys(identities))
        if not identities:
            return {}
        with self.library.connect() as db:
            result = {}
            for offset in range(0, len(identities), 500):
                batch = identities[offset : offset + 500]
                placeholders = ", ".join("?" for _ in batch)
                rows = db.execute(
                    f"SELECT entry, doi FROM reference_overrides WHERE entry IN ({placeholders})",
                    batch,
                )
                result.update((row["entry"], row["doi"]) for row in rows)
        return result

    def link_reference(self, identity, doi):
        with self.library.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO reference_overrides VALUES (?,?)",
                (identity, normalize_doi(doi)),
            )

    def with_linked_dois(self, root, papers):
        """Resolve previously linked PDFs in one read while respecting file changes."""
        with self.library.connect() as db:
            links = {
                row["path"]: row
                for row in db.execute(
                    """SELECT l.* FROM reference_links l JOIN library_files f ON f.path=l.path
                       WHERE f.root=?""",
                    (str(root),),
                )
            }
        return [
            replace(p, doi=row["doi"])
            if (row := links.get(p.path)) and (p.size, p.mtime_ns) == (row["size"], row["mtime_ns"])
            else p
            for p in papers
        ]

    def linked_doi(self, paper: Paper):
        with self.library.connect() as db:
            row = db.execute(
                "SELECT doi FROM reference_links WHERE path=? AND size=? AND mtime_ns=?",
                (paper.path, paper.size, paper.mtime_ns),
            ).fetchone()
        return row["doi"] if row else ""


class MetadataResolver:
    """All remote paper metadata goes through shared admission and identity checks."""

    base_url = "https://api.crossref.org"

    def __init__(self, store: ReferenceStore, cancel: Event, client=None, interval=None):
        self.store = store
        self.cancel = cancel
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(8, connect=3),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            follow_redirects=False,
            headers={"User-Agent": "Papercraft/Explore (desktop citation explorer)"},
        )
        self.interval = interval
        self.last_request = 0.0
        self._state_lock = Lock()
        self.scheduler = SHARED_SCHEDULER if interval is None else ProviderScheduler(interval)
        self._concurrency = self.scheduler.concurrency
        self._provider_interval = self.scheduler.intervals
        self._local = local()
        self._provider_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="metadata")
        self.refresh_cache = False
        self._memory = {}
        self.network_requests = 0
        self.reference_matches = {}
        self.missing_works = set()
        self.provider_errors = {}
        self.notices = []
        self.search_notice = ""
        self.ambiguous = False
        self.progress = lambda _message: None

    @property
    def ambiguous(self):
        return getattr(self._local, "ambiguous", False)

    @ambiguous.setter
    def ambiguous(self, value):
        self._local.ambiguous = value

    def close(self):
        self._provider_pool.shutdown(wait=True, cancel_futures=True)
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

    def request(self, path, params=None, provider="crossref", *, body=None, validate=None):
        # One request per cache key, even when multiple seeds cite the same work.
        key = self.cache_key(path, params, provider) + (
            json.dumps(body, sort_keys=True) if body else ""
        )
        with self.scheduler.single_flight(self.flight_key(key), self.check_lookup):
            return self._request(path, params, provider, body=body, validate=validate)

    def flight_key(self, key):
        scope = id(self) if self.refresh_cache else str(self.store.library.path)
        return scope, key

    @contextmanager
    def explore_lookup(self, field, deadline):
        self._local.explore_field = field
        self._local.deadline = deadline
        try:
            yield
        finally:
            self._local.explore_field = ""
            self._local.deadline = None

    def check_lookup(self):
        check_cancel(self.cancel)
        deadline = getattr(self._local, "deadline", None)
        if deadline is not None and time.monotonic() >= deadline:
            raise LookupTimedOut("Lookup timed out. Select the paper to retry.")

    def lookup_order(self):
        if getattr(self._local, "explore_field", "") == "references":
            graph_sources = ("openalex", "crossref", "semantic_scholar", "europe_pmc")
            return self.scheduler.rank(graph_sources) + self.scheduler.rank(
                name for name in PROVIDERS if name not in graph_sources
            )
        return self.scheduler.rank(PROVIDERS)

    def provider_slot(self, provider):
        return self.scheduler.slot(provider, self.check_lookup)

    def provider_interval(self, provider):
        return self.scheduler.intervals[provider]

    def provider_limits(self, provider, response):
        self.scheduler.limits(provider, response)

    def _request(self, path, params=None, provider="crossref", *, body=None, validate=None):
        self.check_lookup()
        base_url, name, *_ = PROVIDERS[provider]
        if provider == "crossref":
            base_url = self.base_url
        key = self.cache_key(path, params, provider) + (
            json.dumps(body, sort_keys=True) if body else ""
        )
        cached = self.cached(key)
        if cached == {"_not_found": True}:
            return None
        if cached is not None and (validate is None or validate(cached)):
            return cached
        try:
            with self.provider_slot(provider):
                with self._state_lock:
                    if self.network_requests >= 400:
                        raise DiscoveryError(
                            "Automatic lookup reached its request limit. "
                            "Select fewer seeds and retry."
                        )
                    self.network_requests += 1
                self.last_request = time.monotonic()
                deadline = getattr(self._local, "deadline", None)
                options = {}
                if deadline is not None:
                    options["timeout"] = max(0.05, min(1.5, deadline - time.monotonic()))
                if body is None:
                    response = self.client.get(base_url + path, params=params, **options)
                else:
                    response = self.client.post(
                        base_url + path, params=params, json=body, **options
                    )
                self.provider_limits(provider, response)
                check_cancel(self.cancel)
                if response.status_code in {429, 500, 502, 503, 504}:
                    self.scheduler.fail(provider, response)
                    raise ProviderError(
                        f"{name} is busy or rate-limited; using other metadata sources."
                    )
                if response.status_code == 404:
                    self.scheduler.success(provider)
                    with self._state_lock:
                        self.provider_errors.pop(provider, None)
                    self.cache(key, {"_not_found": True})
                    return None
                response.raise_for_status()
                payload = decode_payload(provider, response)
                if validate is not None and not validate(payload):
                    raise ValueError("Invalid metadata response")
                self.scheduler.success(provider)
                with self._state_lock:
                    self.provider_errors.pop(provider, None)
                self.cache(key, payload)
                return payload
        except ProviderUnavailable as error:
            raise ProviderError(str(error)) from error
        except (httpx.HTTPError, ValueError, KeyError, ParseError) as error:
            # Short interactive timeouts should not put a healthy provider on
            # cooldown for background metadata work. HTTP 429 still does.
            if not (
                isinstance(error, httpx.TimeoutException)
                and getattr(self._local, "deadline", None) is not None
            ):
                self.scheduler.fail(provider)
            raise ProviderError(
                f"Could not read {name} metadata; using other metadata sources."
            ) from error

    def optional_request(self, path, params=None, provider="crossref", *, body=None):
        try:
            return self.request(path, params, provider, body=body)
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

    def openalex_work(self, identity, *, required=False):
        identifier = openalex_id(identity)
        path = identifier or "https://doi.org/" + normalize_doi(identity)
        request = self.request if required else self.optional_request
        record = request("/works/" + quote(path, safe=""), provider="openalex")
        item = openalex_work(record) if record else None
        # A DOI lookup must never attach metadata for a different DOI.
        if item and not identifier and item["DOI"] != normalize_doi(identity):
            return None
        return item

    def provider_work(self, provider, doi):
        try:
            if provider == "crossref":
                item = self.optional_request("/works/" + quote(doi, safe=""))
                candidates = [item] if item else []
            elif provider == "datacite":
                record = self.optional_request("/dois/" + quote(doi, safe=""), provider=provider)
                candidates = [datacite_work(record)] if record else []
            elif provider == "openalex":
                item = self.openalex_work(doi)
                candidates = [item] if item else []
            else:
                candidates = provider_lookup(provider, self.optional_request, doi=doi)
            return next(
                (
                    item
                    for item in candidates
                    if item and item.get("title") and item.get("DOI", "").casefold() == doi
                ),
                None,
            )
        except (ValueError, KeyError, TypeError, AttributeError, ParseError) as error:
            self.record_error(provider, error)
            return None

    def record_error(self, provider, error):
        message = f"Could not read {PROVIDERS[provider][1]} metadata; using other metadata sources."
        with self._state_lock:
            self.provider_errors[provider] = message
            if message not in self.notices:
                self.notices.append(message)
        self.scheduler.fail(provider)

    @staticmethod
    def complete(item):
        return bool(
            item.get("abstract") and item.get("reference") and item.get("author") and years(item)
        )

    @staticmethod
    def merge_work(item, extra):
        merged = dict(item)
        added = False
        for attribute in (
            "author",
            "published",
            "abstract",
            "reference",
            "container-title",
            "type",
            "publisher",
            "volume",
            "issue",
            "page",
            "_preview_url",
            "_landing_url",
            "_openalex_id",
            "_semantic_id",
            "_europe_pmc_id",
            "link",
            "license",
        ):
            existing = merged.get(attribute)
            if attribute == "published":
                existing = years(merged)
            elif attribute == "container-title":
                existing = any(existing or [])
            if not existing and extra.get(attribute):
                merged[attribute] = extra[attribute]
                if not attribute.startswith("_"):
                    added = True
        if added:
            sources = list(
                dict.fromkeys(
                    (
                        item.get("_registry", "Crossref")
                        + " + "
                        + extra.get("_registry", "Crossref")
                    ).split(" + ")
                )
            )
            merged["_registry"] = " + ".join(sources)
        return merged

    def enrich_explore(self, item, field):
        """Complete only what the current Explore action needs."""
        doi = item.get("DOI")
        if not doi or field == "identity" or item.get(field):
            return self.remember_work(item)
        checked = set(item.get("_providers_checked", []))
        source = item.get("_registry", "Crossref").split(" + ")
        providers = (
            ("openalex", "crossref", "semantic_scholar", "europe_pmc", "datacite", "pubmed")
            if field == "reference"
            else (
                "openalex",
                "crossref",
                "semantic_scholar",
                "europe_pmc",
                "datacite",
                "pubmed",
                "arxiv",
            )
        )
        if field == "reference" and item.get("_references_checked"):
            return item
        if field == "abstract":
            checked = set()  # A graph lookup may have skipped abstract sources.
        try:
            for provider in self.scheduler.rank(providers):
                if provider in checked or (
                    PROVIDERS[provider][1] in source and provider != "europe_pmc"
                ):
                    continue
                extra = self.provider_work(provider, doi)
                if provider not in self.provider_errors:
                    checked.add(provider)
                if extra:
                    item = self.merge_work(item, extra)
                if item.get(field):
                    break
            else:
                if field == "reference" and not self.provider_errors:
                    item = {**item, "_references_checked": True}
        except LookupTimedOut:
            if not item.get(field):
                item = {**item, "_lookup_timed_out": True}
        if field == "reference":
            item = {**item, "_providers_checked": sorted(checked)}
        saved = self.remember_work({k: v for k, v in item.items() if k != "_lookup_timed_out"})
        return {**saved, "_lookup_timed_out": True} if item.get("_lookup_timed_out") else saved

    def enrich(self, item):
        field = getattr(self._local, "explore_field", "")
        if field:
            return self.enrich_explore(item, "reference" if field == "references" else field)
        doi = item.get("DOI", "")
        if not doi or self.complete(item):
            return self.remember_work(item)
        checked = set(item.get("_providers_checked", []))
        source = item.get("_registry", "Crossref").split(" + ")
        checked.update(p for p, spec in PROVIDERS.items() if spec[1] in source)
        # Europe PMC title search returns bibliographic records; fetch the
        # selected paper's separate outgoing-reference endpoint only after matching.
        if (
            "Europe PMC" in source
            and "reference" not in item
            and "europe_pmc" not in item.get("_providers_checked", [])
        ):
            checked.discard("europe_pmc")
        if item.get("_openalex_checked") and item.get("author") and years(item):
            checked.add("openalex")
        candidates = [
            p
            for p in PROVIDERS
            if p not in checked
            and not (p in {"arxiv", "dblp"} and item.get("author") and years(item))
            and (p != "arxiv" or doi.startswith("10.48550/arxiv."))
        ]
        candidates = self.scheduler.rank(candidates)
        while candidates and not self.complete(item):
            batch, candidates = candidates[:2], candidates[2:]
            futures = [(p, self._provider_pool.submit(self.provider_work, p, doi)) for p in batch]
            for provider, future in futures:
                extra = future.result()
                if provider not in self.provider_errors:
                    checked.add(provider)
                if provider == "openalex" and provider in checked:
                    item = {**item, "_openalex_checked": True}
                if extra:
                    item = self.merge_work(item, extra)
        return self.remember_work({**item, "_providers_checked": sorted(checked)})

    def work(self, doi):
        if openalex_id(doi):
            item = self.openalex_work(doi)
            if item:
                return self.enrich(self.remember_work(item))
            self.incomplete_lookup()
            return None
        doi = normalize_doi(doi)
        key = "resolve:" + doi
        with self.scheduler.single_flight(self.flight_key(key), self.check_lookup):
            if doi in self.missing_works:
                return None
            cached = self.cached_work(doi)
            if cached:
                return self.enrich(cached)
            checked = []
            for provider in self.lookup_order():
                if provider == "arxiv" and not doi.startswith("10.48550/arxiv."):
                    continue
                item = self.provider_work(provider, doi)
                if provider not in self.provider_errors:
                    checked.append(provider)
                if item:
                    return self.enrich({**item, "_providers_checked": checked})
            self.incomplete_lookup()
            self.missing_works.add(doi)
            return None

    def pdf_sources(self, identity):
        """Yield preview URLs across providers, even for otherwise complete works."""
        identifier = openalex_id(identity)
        doi = "" if identifier else normalize_doi(identity)
        item = self.openalex_work(identifier) if identifier else self.cached_work(doi)
        if item and item.get("DOI"):
            doi = item["DOI"]
        seen = set()

        def urls(item):
            if not item:
                return
            candidates = [item.get("_preview_url", "")]
            candidates.extend(
                link.get("URL", "")
                for link in item.get("link") or []
                if link.get("content-type") == "application/pdf"
            )
            for url in candidates:
                if url.startswith(("https://", "http://")) and url not in seen:
                    seen.add(url)
                    yield url

        yield from urls(item)
        if not doi:
            return
        providers = ["crossref", "openalex", "semantic_scholar"]
        if doi.startswith("10.48550/arxiv."):
            providers.append("arxiv")
        for provider in self.scheduler.rank(providers):
            check_cancel(self.cancel)
            extra = self.provider_work(provider, doi)
            if extra:
                self.remember_work(extra)
                yield from urls(extra)

    def cached_graph_work(self, identity):
        """Return already-known metadata without starting a provider lookup."""
        if not identity:
            return None
        if identifier := openalex_id(identity):
            record = self.cached(self.cache_key("/works/" + identifier, provider="openalex"))
            return openalex_work(record) if record and record.get("id") else None
        try:
            return self.cached_work(identity)
        except DiscoveryError:
            return None

    def cached_work(self, doi):
        """Read prefetched titles without starting or waiting for another request."""
        doi = normalize_doi(doi)
        item = self.cached("metadata:v3:" + doi)
        if item is None:
            item = self.cached(self.cache_key("/works/" + quote(doi, safe="")))
        return item if item and item.get("DOI") else None

    def remember_work(self, item, *, prefer_new=False):
        if not item.get("DOI"):
            return item
        doi = normalize_doi(item["DOI"])
        item = {**item, "DOI": doi}
        key = "metadata:v3:" + doi
        with self._state_lock:
            previous = self.cached_work(doi)
            if previous and previous.get("DOI"):
                merged = self.merge_work(previous, item)
                if prefer_new or item.get("_registry", "Crossref") == "Crossref":
                    merged = self.merge_work(item, previous)
                merged["_providers_checked"] = sorted(
                    set(previous.get("_providers_checked", []))
                    | set(item.get("_providers_checked", []))
                )
                for flag in ("_openalex_checked", "_references_checked"):
                    if previous.get(flag) or item.get(flag):
                        merged[flag] = True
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
        missing_dois = [doi for doi in dois if self.cached_work(doi) is None]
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
        def needs_provider(doi, provider):
            item = self.cached_work(doi)
            field = getattr(self._local, "explore_field", "")
            return not item or (
                not (
                    item.get("title")
                    if field == "identity"
                    else item.get("reference")
                    if field == "references"
                    else self.complete(item)
                )
                and provider not in item.get("_providers_checked", [])
                and PROVIDERS[provider][1] not in item.get("_registry", "").split(" + ")
            )

        remaining = [doi for doi in dois if needs_provider(doi, "crossref") and "," not in doi]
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
                    self.remember_work({**item, "_providers_checked": ["crossref"]})

        remaining = [doi for doi in dois if needs_provider(doi, "semantic_scholar")]
        for offset in range(0, len(remaining), 50):
            batch = remaining[offset : offset + 50]
            if len(batch) < 2:
                continue
            response = self.optional_request(
                "/graph/v1/paper/batch",
                {"fields": SEMANTIC_FIELDS},
                provider="semantic_scholar",
                body={"ids": ["DOI:" + doi for doi in batch]},
            )
            for record in response if isinstance(response, list) else []:
                item = semantic_work(record) if isinstance(record, dict) else None
                if item and item["DOI"] in batch:
                    self.remember_work({**item, "_providers_checked": ["semantic_scholar"]})

    def provider_search(self, provider, query, title=""):
        try:
            if provider == "crossref":
                response = self.optional_request(
                    "/works", {"query.bibliographic": query[:1000], "rows": 20}
                )
                return (response or {}).get("items", [])
            if provider == "datacite":
                records = (
                    self.optional_request(
                        "/dois",
                        {"query": " ".join(words(query)), "page[size]": 20},
                        provider="datacite",
                    )
                    or []
                )
                return [
                    datacite_work(r)
                    for r in records
                    if (r.get("attributes", {}).get("types") or {}).get("resourceTypeGeneral")
                    in {
                        "Text",
                        "Preprint",
                        "JournalArticle",
                        "ConferencePaper",
                        "Book",
                        "BookChapter",
                    }
                ]
            if provider == "openalex":
                response = self.optional_request(
                    "/works",
                    {"search": (title or query)[:500], "per-page": 20},
                    provider="openalex",
                )
                return [
                    item
                    for record in (response or {}).get("results", [])
                    if not record.get("is_retracted")
                    and not record.get("is_paratext")
                    and (item := openalex_work(record))
                ]
            return provider_lookup(provider, self.optional_request, query=title or query)
        except (ValueError, KeyError, TypeError, AttributeError, ParseError) as error:
            self.record_error(provider, error)
            return []

    def search_works(self, query: str, limit: int) -> list[ReferencePaper]:
        """Find relevant works, or resolve an exact DOI or OpenAlex ID."""
        check_cancel(self.cancel)
        identity = openalex_id(query)
        if not identity:
            try:
                identity = normalize_doi(query)
            except DiscoveryError:
                pass
        if identity:
            item = self.work(identity)
            if not item:
                return []
            try:
                return [parse_work(item)]
            except (
                DiscoveryError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
            ) as error:
                raise DiscoveryError("The paper's metadata could not be read.") from error

        # Reciprocal rank fusion: works several indexes agree on outrank any single
        # index's fuzzy matches. ponytail: works sharing a DOI or title merge into one, but
        # a record linking two existing groups (DOI of one, title of the other) leaves both;
        # union-find over the aliases would merge them.
        results, scores, alias = {}, {}, {}

        def fuse(found):
            ranked = {}
            for paper in found:
                ids = [i for i in (paper.doi, title_key(paper.title)) if i]
                key = next((alias[i] for i in ids if i in alias), ids[0])
                alias.update(dict.fromkeys(ids, key))
                ranked.setdefault(key, paper)
            for rank, (key, paper) in enumerate(ranked.items()):
                results.setdefault(key, paper)
                scores[key] = scores.get(key, 0) + 1 / (60 + rank)

        up = [p for p in SEARCH_PROVIDERS if self.scheduler.available(p)]
        if 2 * len(up) >= len(SEARCH_PROVIDERS):
            # Cooling providers still answer from cache; uncached requests fail fast.
            queries = [query] * len(SEARCH_PROVIDERS)
            for found in self._provider_pool.map(self.search_candidates, SEARCH_PROVIDERS, queries):
                fuse(found)
        else:
            # Most indexes are cooling down: ask one at a time, OpenAlex first. Always read
            # providers cooling at the start: cached hits are free, and uncached calls fail
            # fast while the cooldown lasts.
            cooling = set(SEARCH_PROVIDERS) - set(up)
            for provider in sorted(self.lookup_order(), key=lambda p: p != "openalex"):
                if len(results) < limit or provider in cooling:
                    fuse(self.search_candidates(provider, query))
        down = [p for p in SEARCH_PROVIDERS if p not in up or p in self.provider_errors]
        if 2 * len(down) > len(SEARCH_PROVIDERS):
            names = ", ".join(PROVIDERS[p][1] for p in down)
            self.search_notice = (
                f"Some search providers are unavailable ({names}), "
                "so search quality may be affected."
            )
        exact = alias.get(title_key(query))
        ranked = sorted(results, key=lambda k: (k != exact, -scores[k]))
        return [results[k] for k in ranked[:limit]]

    def search_candidates(self, provider, query):
        check_cancel(self.cancel)
        papers = []
        for item in self.provider_search(provider, query):
            try:
                if item and item.get("title") and (paper := parse_work(item)).title:
                    papers.append(paper)
            except (DiscoveryError, ValueError, KeyError, TypeError, AttributeError, IndexError):
                continue
        return papers

    def search_match(
        self, title="", authors="", year="", citation="", reference=None, frontmatter=""
    ):
        self.ambiguous = False
        query = " ".join(filter(None, [title, authors, str(year)])) if title else citation
        if len(title_key(query)) < 10:
            return None

        def collect(items):
            matches = {}
            for item in items:
                identity = item.get("DOI") or openalex_id(item.get("_openalex_id"))
                if not identity:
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
                        key = normalize_doi(item["DOI"]) if item.get("DOI") else identity
                        matches[key] = item
                    except DiscoveryError:
                        continue
            return matches

        matches = {}
        for provider in self.lookup_order():
            try:
                matches = collect(self.provider_search(provider, query, title))
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                self.record_error(provider, error)
            if matches:
                break
        # Provider relevance is not identity evidence: competing works remain unresolved.
        if len(matches) == 1:
            item = self.remember_work(next(iter(matches.values())), prefer_new=True)
            return self.enrich(item)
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
        if evidence.needs_ocr and text is None and not getattr(self._local, "explore_field", ""):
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


# Compatibility for integrations that imported the original provider-specific name.
CrossrefClient = MetadataResolver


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
    semantic = item.get("_semantic_id", "")
    europe = item.get("_europe_pmc_id", "")
    namespace, value = next(
        (
            (key, value)
            for key, value in (
                ("doi", doi),
                ("openalex", identifier),
                ("semantic_scholar", semantic),
                ("europe_pmc", europe),
            )
            if value
        ),
        ("", ""),
    )
    if not value:
        raise DiscoveryError("The metadata record has no stable paper identifier.")
    titles = item.get("title") or [value]
    authors = "; ".join(
        " ".join(filter(None, [a.get("given"), a.get("family")])) or a.get("name", "")
        for a in (item.get("author") or [])[:30]
    )
    year = next(
        (
            str(parts[0])
            for field in ("published-print", "published-online", "published", "issued")
            for parts in (item.get(field) or {}).get("date-parts") or []
            if parts and re.fullmatch(r"\d{4}", str(parts[0]))
        ),
        "",
    )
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
        f"{namespace}:{value}",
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
        publication_type=plain(str(item.get("type") or ""))[:80],
        publisher=plain(str(item.get("publisher") or ""))[:500],
        volume=plain(str(item.get("volume") or ""))[:80],
        issue=plain(str(item.get("issue") or ""))[:80],
        pages=plain(str(item.get("page") or ""))[:100],
        openalex_id=identifier,
        semantic_id=semantic,
        europe_pmc_id=europe,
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


def reference_title_missing(paper):
    return paper.title in {
        "",
        paper.doi,
        paper.openalex_id,
        "Unresolved reference",
        "Reference details unavailable",
    }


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
    identifier = openalex_id(item.get("_openalex_id"))
    authors = plain(item.get("author") or "")
    year = str(item.get("year") or "")
    venue = plain(item.get("journal-title") or item.get("conference-name") or "")[:1000]
    citation = plain(item.get("unstructured") or "")
    structured_label = " · ".join(filter(None, (authors, year, venue)))
    title = (
        plain(item.get("article-title") or "")
        or citation
        or structured_label
        or doi
        or identifier
        or "Reference details unavailable"
    )
    return ReferencePaper(
        identity,
        title[:1000],
        authors,
        year,
        doi=doi,
        detail="" if doi or identifier else "Looking for a DOI automatically…",
        venue=venue,
        citation=citation,
        openalex_id=identifier,
    )


def build_graph(
    papers, depth, client, cancel, progress=None, max_nodes=200, max_references=50, workers=16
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
    workers = max(1, min(32, workers))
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

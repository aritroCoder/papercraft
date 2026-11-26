"""Resolve incoming citations through the shared metadata scheduler and caches."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from itertools import zip_longest
from time import monotonic
from urllib.parse import quote

from papercraft.metadata_providers import doi_value, europe_pmc_id, europe_work, semantic_work
from papercraft.openalex import normalize_work as openalex_work
from papercraft.openalex import work_id
from papercraft.references import ReferencePaper, check_cancel

OPENALEX_BATCH = 50
OPENALEX_MAX_PAGE = 100
PAGE_SIZE = 100
SEMANTIC_FIELDS = "title,authors,year,externalIds,venue,openAccessPdf,url"


def paper_identities(paper):
    return tuple(
        f"{namespace}:{identity}"
        for namespace, identity in (
            ("doi", doi_value(paper.doi)),
            ("openalex", paper.openalex_id),
            ("semantic_scholar", paper.semantic_id),
            ("europe_pmc", paper.europe_pmc_id),
        )
        if identity
    )


@dataclass(frozen=True)
class CitationRequest:
    provider: str
    papers: tuple[ReferencePaper, ...]
    page: int = 1


def counted_page(count, records):
    return (
        isinstance(count, int)
        and count >= 0
        and isinstance(records, list)
        and (count == 0 or bool(records))
    )


def openalex_identifiers(client, papers):
    dois = sorted({doi_value(paper.doi) for paper in papers if not paper.openalex_id})
    if not dois:
        return {}
    if len(dois) == 1:
        item = client.openalex_work(dois[0], required=True)
        return {dois[0]: item["_openalex_id"]} if item else {}
    payload = client.request(
        "/works",
        {"filter": "doi:" + "|".join(dois), "per_page": OPENALEX_BATCH, "select": "id,doi"},
        provider="openalex",
        validate=lambda result: isinstance(result.get("results"), list),
    )
    return {
        doi_value(record.get("doi")): work_id(record.get("id"))
        for record in (payload or {}).get("results", [])
        if isinstance(record, dict)
    }


def openalex_page(client, papers, page):
    targets = defaultdict(list)
    found = openalex_identifiers(client, papers)
    for paper in papers:
        identifier = paper.openalex_id or found.get(doi_value(paper.doi))
        if identifier:
            targets[identifier].append(paper.id)
    if not targets:
        return {}, None

    def valid(payload):
        meta = payload.get("meta")
        return isinstance(meta, dict) and counted_page(meta.get("count"), payload.get("results"))

    payload = client.request(
        "/works",
        {
            "filter": "cites:" + "|".join(sorted(targets)),
            "page": page,
            "per_page": PAGE_SIZE,
            "select": (
                "id,ids,doi,title,authorships,publication_year,primary_location,"
                "best_oa_location,referenced_works"
            ),
        },
        provider="openalex",
        validate=valid,
    )
    if payload is None:
        return {}, None
    works = {identity: [] for ids in targets.values() for identity in ids}
    for record in payload["results"]:
        if not isinstance(record, dict) or not (item := openalex_work(record)):
            continue
        refs = {ref["_openalex_id"] for ref in item.pop("reference")}
        for target in (refs & targets.keys()) - {item["_openalex_id"]}:
            for identity in targets[target]:
                works[identity].append(item)
    return works, page + 1 if page * PAGE_SIZE < payload["meta"]["count"] else None


def semantic_path(paper):
    identifier = paper.semantic_id or f"DOI:{doi_value(paper.doi)}"
    return "/graph/v1/paper/" + quote(identifier, safe="")


def semantic_page(client, paper, page):
    offset = page - 1

    def valid(payload):
        return (
            isinstance(payload, dict)
            and isinstance(payload.get("data"), list)
            and (
                payload.get("next") is None
                or (isinstance(payload["next"], int) and payload["next"] > offset)
            )
        )

    payload = client.request(
        semantic_path(paper) + "/citations",
        {"offset": offset, "limit": PAGE_SIZE, "fields": SEMANTIC_FIELDS},
        provider="semantic_scholar",
        validate=valid,
    )
    if payload is None:
        return {}, None
    works = [
        item
        for entry in payload["data"]
        if isinstance(entry, dict)
        and isinstance(record := entry.get("citingPaper"), dict)
        and (item := semantic_work(record, allow_missing_doi=True))
    ]
    next_offset = payload.get("next")
    return {paper.id: works}, next_offset + 1 if next_offset is not None else None


def europe_records(payload, collection, field):
    container = payload.get(collection)
    if container is None:
        return []
    return container.get(field, []) if isinstance(container, dict) else None


def europe_search(client, query, *, result_type="lite"):
    def valid(payload):
        records = europe_records(payload, "resultList", "result")
        return counted_page(payload.get("hitCount"), records)

    payload = client.request(
        "/search",
        {"query": query, "format": "json", "resultType": result_type, "pageSize": 5},
        provider="europe_pmc",
        validate=valid,
    )
    return europe_records(payload or {}, "resultList", "result")


def europe_page(client, paper, page):
    identifier = paper.europe_pmc_id
    if not identifier:
        doi = doi_value(paper.doi)
        records = europe_search(client, f'DOI:"{doi}"')
        identifier = next(
            (
                key
                for record in records
                if isinstance(record, dict)
                and doi_value(record.get("doi")) == doi
                and (key := europe_pmc_id(record.get("source"), record.get("id")))
            ),
            "",
        )
        if not identifier:
            return {}, None

    def valid(payload):
        records = europe_records(payload, "citationList", "citation")
        return counted_page(payload.get("hitCount"), records)

    payload = client.request(
        f"/{identifier}/citations",
        {"page": page, "pageSize": PAGE_SIZE, "format": "json"},
        provider="europe_pmc",
        validate=valid,
    )
    if payload is None:
        return {}, None
    works = [
        item
        for record in europe_records(payload, "citationList", "citation")
        if isinstance(record, dict) and (item := europe_work(record, allow_missing_doi=True))
    ]
    return {paper.id: works}, page + 1 if page * PAGE_SIZE < payload["hitCount"] else None


def citing_metadata(client, paper):
    """Fetch details for papers whose only identifier belongs to a citation provider."""
    if paper.semantic_id:
        payload = client.optional_request(
            semantic_path(paper),
            {"fields": "abstract," + SEMANTIC_FIELDS},
            provider="semantic_scholar",
        )
        if isinstance(payload, dict) and (item := semantic_work(payload, allow_missing_doi=True)):
            return item
    if paper.europe_pmc_id:
        source, identity = paper.europe_pmc_id.split("/")
        records = europe_search(client, f"EXT_ID:{identity} AND SRC:{source}", result_type="core")
        for record in records:
            if (
                isinstance(record, dict)
                and europe_pmc_id(record.get("source"), record.get("id")) == paper.europe_pmc_id
            ):
                return europe_work(record, allow_missing_doi=True)
    return None


class IncomingCitationResolver:
    def __init__(self, client, index, run_jobs):
        self.client, self.index, self.run_jobs = client, index, run_jobs

    def plan(self, papers, tried, queue=()):
        openalex_groups = defaultdict(list)
        jobs = defaultdict(list)
        queued = Counter(job.provider for job, _ in queue)
        for paper in papers:
            doi = doi_value(paper.doi)
            candidates = {
                provider: extra
                for provider, identifier, extra in (
                    ("openalex", paper.openalex_id, not paper.openalex_id),
                    ("semantic_scholar", paper.semantic_id, 0),
                    ("europe_pmc", paper.europe_pmc_id, not paper.europe_pmc_id),
                )
                if (identifier or doi) and provider not in tried[paper.id]
            }
            if not candidates:
                continue
            provider = self.client.scheduler.rank(candidates, queued=queued, extra=candidates)[0]
            tried[paper.id].add(provider)
            if provider == "openalex":
                known = bool(paper.openalex_id)
                group = openalex_groups[known]
                group.append(paper)
                if len(group) % OPENALEX_BATCH == 0:
                    queued[provider] += 1 if known else 2
            else:
                jobs[provider].append(CitationRequest(provider, (paper,)))
                queued[provider] += 1
        for group in openalex_groups.values():
            jobs["openalex"].extend(
                CitationRequest("openalex", tuple(group[i : i + OPENALEX_BATCH]))
                for i in range(0, len(group), OPENALEX_BATCH)
            )
        # Mix providers in the worker queue so a paced service can't occupy the first wave.
        return [job for wave in zip_longest(*jobs.values()) for job in wave if job is not None]

    def fetch(self, job, deadline):
        with self.client.explore_lookup("identity", deadline):
            if job.provider == "openalex":
                return openalex_page(self.client, job.papers, job.page)
            adapter = semantic_page if job.provider == "semantic_scholar" else europe_page
            return adapter(self.client, job.papers[0], job.page)

    def task(self, job):
        return job, lambda deadline: self.fetch(job, deadline)

    def resolve(self, papers, emit, status, deadline, *, refresh=False):
        check_cancel(self.client.cancel)
        keys = {paper.id: paper_identities(paper) for paper in papers}
        cached = (
            {} if refresh else self.index.citing_works(key for ids in keys.values() for key in ids)
        )
        unresolved = []
        for paper in papers:
            saved = next((cached[key] for key in keys[paper.id] if key in cached), None)
            if saved is None:
                unresolved.append(paper)
            else:
                emit(paper.id, saved)

        tried = defaultdict(set)
        records = defaultdict(list)
        found = set()
        completed, empty, failed = set(), set(), set()
        queue = deque(map(self.task, self.plan(unresolved, tried)))
        old_refresh = self.client.refresh_cache
        self.client.refresh_cache = old_refresh or refresh
        try:
            for job, result, _ in self.run_jobs(queue, status, deadline=deadline):
                page, next_page = result if result is not None else ({}, None)
                for identity, works in page.items():
                    if works:
                        found.add((job.provider, identity))
                        records[identity].extend(works)
                        emit(identity, works)
                capped = job.provider == "openalex" and (next_page or 0) > OPENALEX_MAX_PAGE
                if next_page is not None and not capped and monotonic() < deadline:
                    queue.append(self.task(replace(job, page=next_page)))
                    continue
                retry = []
                for paper in job.papers:
                    identity = paper.id
                    if result is None or next_page is not None or (job.page > 1 and not page):
                        failed.add(identity)
                    elif identity in page:
                        if (job.provider, identity) in found:
                            completed.add(identity)
                            continue
                        empty.add(identity)
                    retry.append(paper)
                if retry:
                    if monotonic() < deadline:
                        queue.extendleft(map(self.task, reversed(self.plan(retry, tried, queue))))
                    else:
                        failed.update(paper.id for paper in retry)
        finally:
            self.client.refresh_cache = old_refresh

        completed.update(empty - failed)
        self.index.save_citing_works(
            {key: records[identity] for identity in completed for key in keys[identity]}
        )
        return all(paper.id in completed for paper in unresolved)

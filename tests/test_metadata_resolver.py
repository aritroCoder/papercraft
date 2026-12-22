"""Provider contracts and resolver failure/concurrency behavior, without live APIs."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from threading import Barrier, Event, Lock

import httpx
import pytest

from papercraft import references
from papercraft.library import Paper
from papercraft.metadata_limits import ProviderScheduler
from papercraft.metadata_providers import EXTRA_PROVIDERS, PROVIDERS
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    LookupIncomplete,
    MetadataResolver,
    ReferenceStore,
    build_graph,
    parse_work,
)

TITLE = "Reliable verification for distributed research agents"
DOI = "10.1234/agents"
ARXIV_DOI = "10.48550/arxiv.2401.12345"


def publisher(doi=DOI):
    return {
        "DOI": doi,
        "title": [TITLE],
        "author": [{"given": "Maya", "family": "Chen"}],
        "published": {"date-parts": [[2024]]},
        "abstract": "Publisher abstract",
        "reference": [{"DOI": "10.1234/cited"}],
    }


def semantic(doi=DOI):
    return {
        "paperId": "abc",
        "externalIds": {"DOI": doi},
        "title": TITLE,
        "authors": [{"name": "Maya Chen"}],
        "year": 2024,
        "abstract": "Semantic abstract",
        "references": [{"externalIds": {"DOI": "10.1234/cited"}, "title": "Cited work"}],
        "citations": [{"externalIds": {"DOI": "10.1234/citing"}}],
        "openAccessPdf": {"url": "https://example.org/open.pdf"},
    }


def provider_response(provider, request, doi=DOI):
    if provider == "semantic_scholar":
        record = semantic(doi)
        return httpx.Response(
            200, json={"data": [record]} if request.url.path.endswith("search") else record
        )
    if provider == "europe_pmc":
        if request.url.path.endswith("references"):
            return httpx.Response(
                200, json={"referenceList": {"reference": [{"doi": "10.1234/cited"}]}}
            )
        return httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "doi": doi,
                            "title": TITLE,
                            "authorString": "Maya Chen",
                            "pubYear": "2024",
                            "abstractText": "Europe PMC abstract",
                            "source": "MED",
                            "id": "123",
                            "hasReferences": "Y",
                            "journalInfo": {"journal": {"title": "Nature"}},
                        }
                    ]
                }
            },
        )
    if provider == "arxiv":
        return httpx.Response(
            200,
            text=f"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>http://arxiv.org/abs/2401.12345v2</id><title>{TITLE}</title>
          <author><name>Maya Chen</name></author><published>2024-01-22T00:00:00Z</published>
          <summary>arXiv abstract</summary></entry></feed>""",
        )
    if provider == "pubmed":
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["123"]}})
        return httpx.Response(
            200,
            text=f"""<PubmedArticleSet><PubmedArticle>
          <MedlineCitation><Article><ArticleTitle>{TITLE}</ArticleTitle>
          <Journal><Title>Science</Title><JournalIssue><PubDate><Year>2024</Year>
          </PubDate></JournalIssue></Journal><AuthorList><Author><ForeName>Maya</ForeName>
          <LastName>Chen</LastName></Author></AuthorList><Abstract>
          <AbstractText>PubMed abstract with <i>markup</i>.</AbstractText></Abstract>
          </Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">{doi}
          </ArticleId></ArticleIdList><ReferenceList><Reference><ArticleIdList>
          <ArticleId IdType="doi">10.1234/cited</ArticleId></ArticleIdList></Reference>
          </ReferenceList></PubmedData></PubmedArticle></PubmedArticleSet>""",
        )
    if provider == "dblp":
        return httpx.Response(
            200,
            json={
                "result": {
                    "hits": {
                        "hit": [
                            {
                                "info": {
                                    "doi": doi,
                                    "title": TITLE,
                                    "authors": {"author": {"text": "Maya Chen"}},
                                    "year": "2024",
                                    "venue": "NeurIPS",
                                    "url": "https://dblp.org/rec/test",
                                }
                            }
                        ]
                    }
                }
            },
        )
    raise AssertionError(provider)


def resolver(library, handler, cancel=None):
    return MetadataResolver(
        ReferenceStore(library),
        cancel or Event(),
        httpx.Client(transport=httpx.MockTransport(handler)),
        interval=0,
    )


@pytest.mark.parametrize("provider", EXTRA_PROVIDERS)
@pytest.mark.parametrize("by_title", [False, True])
def test_each_new_provider_resolves_exact_identifiers_and_verified_titles(
    library, provider, by_title
):
    doi = ARXIV_DOI if provider == "arxiv" else DOI
    host = httpx.URL(PROVIDERS[provider][0]).host
    calls = []

    def handle(request):
        calls.append(request)
        return (
            provider_response(provider, request, doi)
            if request.url.host == host
            else httpx.Response(404)
        )

    client = resolver(library, handle)
    try:
        item = (
            client.resolve(Paper("missing.pdf", TITLE, "Maya Chen", "2024"))
            if by_title
            else client.work(doi)
        )
        paper = parse_work(item)
        assert paper.doi == doi and paper.title == TITLE
        assert paper.authors == "Maya Chen" and paper.year == "2024"
        assert paper.source == PROVIDERS[provider][1]
        if provider in {"semantic_scholar", "europe_pmc", "pubmed"}:
            assert item["reference"] == [{"DOI": "10.1234/cited"}]
            assert paper.abstract
        if provider == "arxiv":
            assert paper.preview_url == "https://arxiv.org/pdf/2401.12345"
        # Successful partial resolution does not issue the same requests again.
        count = len(calls)
        assert client.work(doi)["DOI"] == doi
        assert len(calls) == count
    finally:
        client.close()


def test_parallel_field_completion_preserves_publisher_fields_and_outgoing_direction(library):
    overlap = Barrier(2)

    def handle(request):
        host = request.url.host
        if host == "api.crossref.org":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "DOI": DOI,
                        "title": [TITLE],
                        "abstract": "Publisher abstract",
                        "published": {"date-parts": []},
                    }
                },
            )
        if host in {"api.datacite.org", "api.openalex.org"}:
            overlap.wait(5)
        if host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W1",
                    "doi": "https://doi.org/" + DOI,
                    "title": "Alternate title",
                    "abstract_inverted_index": {"Other": [0]},
                    "authorships": [{"author": {"display_name": "Maya Chen"}}],
                    "publication_year": 2024,
                    "related_works": ["https://openalex.org/W999"],
                },
            )
        if host == "api.semanticscholar.org":
            return provider_response("semantic_scholar", request)
        return httpx.Response(404)

    client = resolver(library, handle)
    try:
        item = client.work(DOI)
        assert item["title"] == [TITLE] and item["abstract"] == "Publisher abstract"
        assert parse_work(item).authors == "Maya Chen" and parse_work(item).year == "2024"
        assert item["reference"] == [{"DOI": "10.1234/cited"}]
        assert item["_registry"] == "Crossref + OpenAlex + Semantic Scholar"
    finally:
        client.close()


@pytest.mark.parametrize("retry_after", ["3600", "http-date"])
def test_rate_limit_fails_over_immediately_and_honors_entire_retry_after(library, retry_after):
    calls = []
    if retry_after == "http-date":
        retry_after = format_datetime(datetime.now(UTC) + timedelta(hours=1))

    def handle(request):
        calls.append(request)
        if request.url.host == "api.crossref.org":
            return httpx.Response(429, headers={"Retry-After": retry_after})
        if request.url.host == "api.semanticscholar.org":
            return provider_response("semantic_scholar", request)
        return httpx.Response(404)

    client = resolver(library, handle)
    try:
        assert client.work(DOI)["abstract"] == "Semantic abstract"
        remaining = client.scheduler.health["crossref"].blocked_until - time.monotonic()
        assert 3590 < remaining <= 3601
        assert sum(r.url.host == "api.crossref.org" for r in calls) == 1
        assert client.store.cached(client.cache_key("/works/10.1234%2Fagents")) is None
        assert not client.scheduler.available("crossref")
        # Cooldown rejects subsequent admission without another HTTP request.
        client.optional_request("/works/another")
        assert sum(r.url.host == "api.crossref.org" for r in calls) == 1
    finally:
        client.close()


def test_research_search_resolves_exact_identifiers(library):
    def handle(request):
        assert not request.url.params
        if request.url.host == "api.crossref.org":
            assert request.url.path == "/works/" + DOI
            return httpx.Response(200, json={"message": publisher()})
        assert request.url.host == "api.openalex.org" and request.url.path == "/works/W2"
        return httpx.Response(200, json={"id": "https://openalex.org/W2", "title": TITLE})

    client = resolver(library, handle)
    try:
        (paper,) = client.search_works("https://doi.org/" + DOI, 5)
        assert (paper.doi, paper.title, paper.abstract) == (DOI, TITLE, "Publisher abstract")
        (paper,) = client.search_works("https://openalex.org/W2", 5)
        assert (paper.openalex_id, paper.title) == ("W2", TITLE)
    finally:
        client.close()


@pytest.mark.parametrize("outage", [None, "cooling", "failing"])
def test_research_search_fuses_providers_and_falls_back_when_most_are_down(library, outage):
    def openalex(i, title):
        return {"id": f"https://openalex.org/W{i}", "doi": f"10.1234/w{i}", "title": title}

    hosts = []

    def handle(request):
        host = request.url.host
        hosts.append(host)
        if host == "api.openalex.org":
            subtitle = openalex(3, TITLE + ": a subtitle") | {"doi": ARXIV_DOI}
            records = [openalex(1, "Fuzzy openalex"), openalex(2, "Agreed work")]
            records += [openalex(2, "Agreed work"), openalex(4, "Unique work"), subtitle]
            return httpx.Response(200, json={"results": records})
        if outage == "failing":
            return httpx.Response(503)
        if host == "api.crossref.org":
            items = [publisher(f"10.1234/c{i}") | {"title": [f"Fuzzy {i}"]} for i in range(20)]
            items[1] = publisher("10.1234/w2") | {"title": ["Agreed work"]}
            return httpx.Response(200, json={"message": {"items": items}})
        if host == "export.arxiv.org":
            return provider_response("arxiv", request, ARXIV_DOI)
        return httpx.Response(503)

    client = resolver(library, handle)
    if outage == "cooling":
        for provider in ("crossref", "semantic_scholar", "arxiv"):
            client.scheduler.health[provider].blocked_until = time.monotonic() + 100
    try:
        titles = [p.title for p in client.search_works(TITLE, 5)]
        if outage:
            assert titles == [
                "Fuzzy openalex",
                "Agreed work",
                "Unique work",
                TITLE + ": a subtitle",
            ]
            assert "Crossref" in client.search_notice and "arXiv" in client.search_notice
            # Five raw OpenAlex hits are four works, so the fallback asks another index.
            assert (outage == "cooling") is ("api.datacite.org" in hosts)
        else:
            # The arXiv exact title shares the subtitle variant's DOI, so that work leads,
            # then the work two indexes agree on, then single-index hits.
            assert titles[:3] == [TITLE + ": a subtitle", "Agreed work", "Fuzzy openalex"]
            assert len(titles) == 5 and client.search_notice == ""
    finally:
        client.close()


def test_cooldown_recovers_in_same_resolver_and_failures_are_not_negative_cached(library):
    busy = True

    def handle(request):
        if busy:
            return httpx.Response(503)
        return httpx.Response(200, json={"message": publisher()})

    client = resolver(library, handle)
    try:
        assert client.optional_request("/works/paper") is None
        busy = False
        client.scheduler.health["crossref"].blocked_until = 0
        assert client.optional_request("/works/paper")["DOI"] == DOI
        assert "crossref" not in client.provider_errors
    finally:
        client.close()


def test_two_independent_consumers_share_single_flight_and_service_budgets(library, monkeypatch):
    scheduler = ProviderScheduler(0)
    monkeypatch.setattr(references, "SHARED_SCHEDULER", scheduler)
    started, release = Event(), Event()
    calls = []

    def handle(request):
        calls.append(request)
        started.set()
        assert release.wait(5)
        return httpx.Response(200, json={"message": publisher()})

    clients = [
        MetadataResolver(
            ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle))
        )
        for _ in range(2)
    ]
    try:
        assert clients[0].scheduler is clients[1].scheduler
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(clients[0].work, DOI)
            assert started.wait(5)
            second = pool.submit(clients[1].work, DOI)
            release.set()
            assert first.result(5) == second.result(5)
        assert len(calls) == 1
    finally:
        release.set()
        for client in clients:
            client.close()


def test_semantic_batch_fallback_resolves_121_papers_in_nine_requests(library):
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.host == "api.semanticscholar.org":
            assert request.method == "POST"
            ids = json.loads(request.content)["ids"]
            assert len(ids) <= 50
            return httpx.Response(
                200,
                json=[semantic(i.removeprefix("DOI:")) for i in ids]
                + [None, semantic("10.1234/unrequested")],
            )
        return httpx.Response(404)

    client = resolver(library, handle)
    dois = [f"10.1234/paper{i}" for i in range(121)]
    try:
        client.prefetch_references([{"DOI": doi} for doi in dois + dois])
        assert len(calls) == 9  # Three batch requests to each of three graph providers.
        assert [client.work(doi)["DOI"] for doi in dois] == dois
        assert client.cached_work("10.1234/unrequested") is None
        assert len(calls) == 9
    finally:
        client.close()


@pytest.mark.parametrize("provider", ["semantic_scholar", "europe_pmc", "pubmed", "dblp"])
def test_wrong_identity_is_never_merged(library, provider):
    host = httpx.URL(PROVIDERS[provider][0]).host
    client = resolver(
        library,
        lambda request: (
            provider_response(provider, request, "10.1234/wrong")
            if request.url.host == host
            else httpx.Response(404)
        ),
    )
    try:
        assert client.work(DOI) is None
    finally:
        client.close()


@pytest.mark.parametrize("provider", ["arxiv", "pubmed"])
def test_malformed_xml_is_retryable_provider_error(library, provider):
    host = httpx.URL(PROVIDERS[provider][0]).host

    def handle(request):
        if request.url.host != host:
            return httpx.Response(404)
        if request.url.path.endswith("esearch.fcgi"):
            return provider_response("pubmed", request)
        return httpx.Response(200, text="<broken XML")

    client = resolver(library, handle)
    try:
        with pytest.raises(LookupIncomplete):
            client.work(ARXIV_DOI if provider == "arxiv" else DOI)
        assert provider in client.provider_errors
    finally:
        client.close()


def test_graph_default_keeps_sixteen_independent_lookups_in_flight():
    barrier = Barrier(16)
    active, peak = 0, 0
    lock = Lock()

    class Client:
        def resolve(self, paper):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            barrier.wait(5)
            with lock:
                active -= 1
            return {"DOI": "10.1234/" + paper.path, "title": [paper.title]}

    graph = build_graph([Paper(str(i), TITLE) for i in range(16)], 1, Client(), Event())
    assert graph.complete and len(graph.nodes) == 16 and peak == 16


def test_network_budget_and_cancellation_are_enforced_before_http(library):
    client = resolver(library, lambda _: pytest.fail("Unexpected network request"))
    try:
        client.network_requests = 400
        with pytest.raises(DiscoveryError, match="request limit"):
            client.request("/works/uncached")
        client.cancel.set()
        with pytest.raises(Cancelled):
            client.work(DOI)
    finally:
        client.close()


def test_batch_completion_preserves_existing_abstracts_and_bibliographies(library):
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": f"https://openalex.org/W{i}",
                            "doi": f"https://doi.org/10.1234/{i}",
                            "title": TITLE,
                            "authorships": [{"author": {"display_name": "Maya Chen"}}],
                            "publication_year": 2024,
                            "referenced_works": ["https://openalex.org/W99"],
                        }
                        for i in range(3)
                    ]
                },
            )
        if request.url.host == "api.crossref.org":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "items": [
                            {"DOI": "10.1234/0", "title": [TITLE], "abstract": "Publisher abstract"}
                        ]
                    }
                },
            )
        assert request.url.host == "api.semanticscholar.org" and request.method == "POST"
        ids = json.loads(request.content)["ids"]
        assert ids == ["DOI:10.1234/1", "DOI:10.1234/2"]
        return httpx.Response(200, json=[semantic(i.removeprefix("DOI:")) for i in ids])

    client = resolver(library, handle)
    try:
        client.prefetch_references([{"DOI": f"10.1234/{i}"} for i in range(3)])
        assert client.work("10.1234/0")["abstract"] == "Publisher abstract"
        for i in range(3):
            assert client.work(f"10.1234/{i}")["reference"] == [{"_openalex_id": "W99"}]
        assert len(calls) == 3
    finally:
        client.close()


def test_resolver_routes_around_in_flight_provider(library):
    started, other_finished = Event(), Event()
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.host == "api.crossref.org":
            started.set()
            assert other_finished.wait(5)
            return httpx.Response(200, json={"message": publisher()})
        if request.url.host == "api.openalex.org":
            other_finished.set()
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W2",
                    "doi": "https://doi.org/10.1234/second",
                    "title": TITLE,
                    "authorships": [{"author": {"display_name": "Maya Chen"}}],
                    "publication_year": 2024,
                    "abstract_inverted_index": {"Abstract": [0]},
                    "referenced_works": ["https://openalex.org/W99"],
                },
            )
        return httpx.Response(404)

    client = resolver(library, handle)
    try:
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(client.work, DOI)
            assert started.wait(5)
            second = pool.submit(client.work, "10.1234/second")
            assert second.result(5)["DOI"] == "10.1234/second"
            assert first.result(5)["DOI"] == DOI
        assert sum(r.url.host == "api.crossref.org" for r in calls) == 1
    finally:
        other_finished.set()
        client.close()


@pytest.mark.parametrize("provider", ["crossref", "datacite", "openalex"])
def test_malformed_search_payload_falls_back_without_losing_identity(library, provider):
    host = httpx.URL(PROVIDERS[provider][0]).host

    def handle(request):
        if request.url.host == host:
            return httpx.Response(200, json={"message": [], "data": 7, "results": [None]})
        if request.url.host == "api.semanticscholar.org":
            return provider_response("semantic_scholar", request)
        return httpx.Response(404)

    client = resolver(library, handle)
    try:
        item = client.search_match(TITLE, "Maya Chen", "2024")
        assert item["DOI"] == DOI and parse_work(item).source == "Semantic Scholar"
        assert provider in client.provider_errors
    finally:
        client.close()


def test_complete_metadata_still_looks_for_pdf_sources_from_other_providers(library):
    def handle(request):
        if request.url.host == "api.semanticscholar.org":
            return provider_response("semantic_scholar", request)
        return httpx.Response(404)

    client = resolver(library, handle)
    try:
        client.remember_work(publisher())
        assert list(client.pdf_sources(DOI)) == ["https://example.org/open.pdf"]
        assert client.cached_work(DOI)["abstract"] == "Publisher abstract"
    finally:
        client.close()


def test_malformed_xml_is_not_cached_and_can_be_retried(library):
    malformed = True
    calls = []

    def handle(request):
        calls.append(request)
        if malformed:
            return httpx.Response(200, text="<broken XML")
        return provider_response("arxiv", request)

    client = resolver(library, handle)
    try:
        assert client.provider_work("arxiv", ARXIV_DOI) is None
        malformed = False
        client.scheduler.health["arxiv"].blocked_until = 0
        assert client.provider_work("arxiv", ARXIV_DOI)["DOI"] == ARXIV_DOI
        assert len(calls) == 2 and "arxiv" not in client.provider_errors
    finally:
        client.close()

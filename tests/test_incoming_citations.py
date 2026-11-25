from collections import defaultdict
from threading import Barrier, Event
from time import monotonic

import httpx

from papercraft.citation_explore import CitationExplorer
from papercraft.citation_index import CitationIndex
from papercraft.incoming_citations import IncomingCitationResolver
from papercraft.indexing import index_folder
from papercraft.references import MetadataResolver, ReferencePaper, ReferenceStore

DOI = "10.1234/seed"
SHARED_PARENT = "10.1234/parent"
SEMANTIC_ID = "a" * 40


def explorer(library, handler):
    cancel = Event()
    client = MetadataResolver(
        ReferenceStore(library),
        cancel,
        httpx.Client(transport=httpx.MockTransport(handler)),
        interval=0,
    )
    return CitationExplorer(client, CitationIndex(library), cancel, lambda *_: None)


def resolve(explorer, papers, *, refresh=False):
    resolver = IncomingCitationResolver(explorer.client, explorer.index, explorer.run_jobs)
    results = defaultdict(list)
    try:
        complete = resolver.resolve(
            papers,
            lambda key, works: results[key].extend(works),
            "Finding citing papers",
            monotonic() + 5,
            refresh=refresh,
        )
        return complete, {
            key: [item["title"][0] for item in works] for key, works in results.items()
        }
    finally:
        explorer.client.close()


def oa_record(key, title, cites, doi="", pmid=""):
    return {
        "id": f"https://openalex.org/{key}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "referenced_works": [f"https://openalex.org/{ref}" for ref in cites],
        "ids": {"pmid": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}"} if pmid else {},
    }


def test_provider_jobs_overlap_and_complete_lookups_survive_new_seed_sets(library):
    in_flight = Barrier(3)
    semantic_second_page = Event()

    def providers(request):
        if request.url.params.get("offset") == "100":
            semantic_second_page.set()
            return httpx.Response(
                200,
                json={"data": [{"citingPaper": {"paperId": "b" * 40, "title": "S2 page two"}}]},
            )
        in_flight.wait(3)
        match request.url.host:
            case "api.openalex.org":
                assert request.url.params["filter"] == "cites:W11|W12"
                return httpx.Response(
                    200,
                    json={
                        "meta": {"count": 1},
                        "results": [oa_record("W21", "OpenAlex parent", ["W11", "W12"])],
                    },
                )
            case "api.semanticscholar.org":
                assert request.url.path.endswith(f"/DOI:{DOI}/citations")
                return httpx.Response(
                    200,
                    json={
                        "data": [{"citingPaper": {"paperId": SEMANTIC_ID, "title": "S2 parent"}}],
                        "next": 100,
                    },
                )
            case "www.ebi.ac.uk":
                assert request.url.path.endswith("/MED/33/citations")
                assert semantic_second_page.wait(3)
                return httpx.Response(
                    200,
                    json={
                        "hitCount": 1,
                        "citationList": {
                            "citation": [{"source": "MED", "id": "34", "title": "Europe parent"}]
                        },
                    },
                )
        raise AssertionError(request.url)

    papers = (
        ReferencePaper("a", "A", doi="10.1234/a", openalex_id="W11"),
        ReferencePaper("b", "B", openalex_id="W12"),
        ReferencePaper("c", "C", doi=DOI),
        ReferencePaper("d", "D", europe_pmc_id="MED/33"),
    )
    complete, results = resolve(explorer(library, providers), papers)
    assert complete
    assert results == {
        "a": ["OpenAlex parent"],
        "b": ["OpenAlex parent"],
        "c": ["S2 parent", "S2 page two"],
        "d": ["Europe parent"],
    }

    def offline(request):
        raise AssertionError(f"Unexpected request: {request.url}")

    # The OpenAlex batch cache won't match this seed set or DOI-only representation.
    complete, results = resolve(
        explorer(library, offline),
        (ReferencePaper("other-map", "A", doi="10.1234/a"), papers[2], papers[3]),
    )
    assert complete and results == {
        "other-map": ["OpenAlex parent"],
        "c": ["S2 parent", "S2 page two"],
        "d": ["Europe parent"],
    }

    def fresh(request):
        assert request.url.host == "api.semanticscholar.org"
        assert request.url.path.endswith(f"DOI:{DOI}/citations")
        return httpx.Response(
            200,
            json={"data": [{"citingPaper": {"paperId": SEMANTIC_ID, "title": "Updated parent"}}]},
        )

    assert resolve(explorer(library, fresh), (papers[2],), refresh=True) == (
        True,
        {"c": ["Updated parent"]},
    )


def test_openalex_rate_limit_falls_back_to_semantic_pages_with_provider_only_papers(library):
    offsets = []

    def providers(request):
        if request.url.host == "api.openalex.org":
            return httpx.Response(429, headers={"Retry-After": "60"})
        assert request.url.host == "api.semanticscholar.org"
        offset = request.url.params["offset"]
        offsets.append(offset)
        item = {"paperId": (SEMANTIC_ID if offset == "0" else "b" * 40), "title": f"At {offset}"}
        page = {"data": [{"citingPaper": item}]}
        if offset == "0":
            page["next"] = 100
        return httpx.Response(200, json=page)

    assert resolve(
        explorer(library, providers), (ReferencePaper("a", "A", doi=DOI, openalex_id="W11"),)
    ) == (True, {"a": ["At 0", "At 100"]})
    assert offsets == ["0", "100"]


def test_europe_fallback_matches_seed_doi_exactly(library):
    def providers(request):
        if request.url.host != "www.ebi.ac.uk":
            return httpx.Response(404)
        if request.url.path.endswith("/search"):
            assert request.url.params["query"] == f'DOI:"{DOI}"'
            results = [
                {"source": "MED", "id": "42", "doi": "10.1234/different"},
                {"source": "MED", "id": "43", "doi": DOI},
            ]
            return httpx.Response(200, json={"hitCount": 2, "resultList": {"result": results}})
        assert request.url.path.endswith("/MED/43/citations")
        return httpx.Response(
            200,
            json={
                "hitCount": 1,
                "citationList": {
                    "citation": [{"source": "MED", "id": "44", "title": "Cites the seed"}]
                },
            },
        )

    assert resolve(explorer(library, providers), (ReferencePaper("a", "A", doi=DOI),)) == (
        True,
        {"a": ["Cites the seed"]},
    )


def test_provider_overlap_merges_by_pmid_and_resolves_second_level(library, tmp_path, make_pdf):
    root = tmp_path / "papers"
    make_pdf(root / "a.pdf", "First seed")
    make_pdf(root / "b.pdf", "Second seed")
    index_folder(library, root)
    papers = library.papers(str(root))
    first, second = "10.1234/a", "10.1234/b"

    def providers(request):
        match request.url.host:
            case "api.openalex.org":
                query = request.url.params.get("filter")
                if query == "cites:W11":
                    return httpx.Response(
                        200,
                        json={
                            "meta": {"count": 1},
                            "results": [oa_record("W21", "Shared parent", ["W11"], pmid="42")],
                        },
                    )
                if query == "cites:W21":
                    return httpx.Response(503)
            case "api.semanticscholar.org":
                if request.url.path.endswith(f"/DOI:{second}/citations"):
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {
                                    "citingPaper": {
                                        "paperId": SEMANTIC_ID,
                                        "title": "Shared parent",
                                        "externalIds": {"DOI": SHARED_PARENT, "PubMed": "42"},
                                    }
                                }
                            ]
                        },
                    )
                if request.url.path.endswith(f"/{SEMANTIC_ID}/citations"):
                    return httpx.Response(503)
            case "www.ebi.ac.uk":
                assert request.url.path.endswith("/MED/42/citations")
                return httpx.Response(
                    200,
                    json={
                        "hitCount": 1,
                        "citationList": {
                            "citation": [{"source": "MED", "id": "43", "title": "Grandparent"}]
                        },
                    },
                )
        return httpx.Response(404)

    engine = explorer(library, providers)
    try:
        engine.client.remember_work({"DOI": "10.1234/child", "title": ["Child"]})
        for paper in papers:
            doi = first if paper.title == "First seed" else second
            engine.client.store.link(paper, doi)
            item = {"DOI": doi, "title": [paper.title], "reference": [{"DOI": "10.1234/child"}]}
            if doi == first:
                item["_openalex_id"] = "W11"
            engine.client.remember_work(item)
        graph = engine.build(papers, 1, parent_depth=2)
    finally:
        engine.client.close()
    assert graph.complete
    (parent,) = [node for node in graph.nodes.values() if graph.levels[node.id] == -1]
    assert parent.openalex_id == "W21" and parent.semantic_id == SEMANTIC_ID
    assert parent.doi == SHARED_PARENT and parent.europe_pmc_id == "MED/42"
    grandparent = graph.nodes["europe_pmc:MED/43"]
    assert grandparent.title == "Grandparent" and graph.levels[grandparent.id] == -2
    assert {
        (grandparent.id, parent.id),
        (parent.id, f"doi:{first}"),
        (parent.id, f"doi:{second}"),
    } <= graph.edges

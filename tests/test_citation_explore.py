from threading import Event

import httpx
from reportlab.pdfgen.canvas import Canvas

from papercraft.citation_explore import CitationExplorer
from papercraft.citation_index import CitationIndex
from papercraft.indexing import index_folder
from papercraft.references import MetadataResolver, ReferenceStore

TITLE = "A seed paper about understanding citation networks"
SEED = "10.1234/seed"
CHILD = "10.1234/child"
GRANDCHILD = "10.1234/foundation"


def seed_pdf(root):
    root.mkdir()
    path = root / "seed.pdf"
    pdf = Canvas(str(path))
    pdf.setTitle(TITLE)
    pdf.drawString(40, 760, TITLE)
    pdf.showPage()
    text = pdf.beginText(40, 760)
    for line in (
        "References",
        "[1] Zhao, E. 2025. A useful later study. doi:10.1234/child",
        "[2] Ahmad, M. 2024. A first study on citation networks.",
        "Appendix A",
        "Related analysis, 2024. doi:10.1234/not-a-reference",
    ):
        text.textLine(line)
    pdf.drawText(text)
    pdf.save()
    return path


def resolver(store, cancel, handler):
    return MetadataResolver(
        store, cancel, httpx.Client(transport=httpx.MockTransport(handler)), interval=0
    )


def openalex_record(identity, title, references=(), doi=""):
    return {
        "id": f"https://openalex.org/{identity}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "abstract_inverted_index": {"Abstract": [0], "text": [1]},
        "referenced_works": [f"https://openalex.org/{ref}" for ref in references],
    }


def test_citing_pages_keep_partial_results_after_provider_failure(library, tmp_path, make_pdf):
    folder = tmp_path / "papers"
    make_pdf(folder / "seed.pdf", "Seed")
    index_folder(library, folder)
    papers = library.papers(str(folder))
    store, cancel = ReferenceStore(library), Event()
    store.link(papers[0], SEED)
    pages = []

    def openalex(request):
        if request.url.host != "api.openalex.org":
            return httpx.Response(404)
        if request.url.path == f"/works/https://doi.org/{SEED}":
            return httpx.Response(200, json=openalex_record("W101", "Seed", ["W102"], SEED))
        if request.url.params.get("filter") == "openalex:W102":
            return httpx.Response(200, json={"results": [openalex_record("W102", "Reference")]})
        if request.url.params.get("filter") != "cites:W101":
            return httpx.Response(404)
        page = request.url.params["page"]
        pages.append(page)
        if page == "2":
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "meta": {"count": 101},
                "results": [openalex_record("W103", "Citing paper", ["W101"])],
            },
        )

    client = resolver(store, cancel, openalex)
    try:
        client.remember_work(
            {"DOI": SEED, "title": ["Seed"], "reference": [{"_openalex_id": "W102"}]}
        )
        graph = CitationExplorer(client, CitationIndex(library), cancel, lambda *_: None).build(
            papers, 1, parent_depth=1
        )
    finally:
        client.close()
    assert pages == ["1", "2"]
    assert graph.levels["openalex:W102"] == 1
    assert graph.levels["openalex:W103"] == -1
    assert ("openalex:W103", f"doi:{SEED}") in graph.edges
    assert not graph.complete
    assert "Some citing papers may be missing" in graph.warnings[0]


def test_online_and_pdf_edges_merge_and_branch_can_expand_from_disk(library, tmp_path):
    folder = tmp_path / "papers"
    seed_pdf(folder)
    index_folder(library, folder)
    papers = library.papers(str(folder))
    store, cancel = ReferenceStore(library), Event()
    store.link(papers[0], SEED)

    def handler(request):
        if request.url.host == "api.crossref.org":
            if request.url.path.endswith(SEED):
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "DOI": SEED,
                            "title": [TITLE],
                            "reference": [{"DOI": CHILD}],
                        }
                    },
                )
            if request.url.path.endswith(CHILD):
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "DOI": CHILD,
                            "title": ["A useful later study"],
                            "reference": [
                                {"DOI": GRANDCHILD, "article-title": "Foundational work"}
                            ],
                        }
                    },
                )
        return httpx.Response(404)

    client = resolver(store, cancel, handler)
    calls = []
    try:
        graph = CitationExplorer(
            client, CitationIndex(library), cancel, lambda graph, status: calls.append(graph)
        ).build(papers, 1)
    finally:
        client.close()
    assert "doi:" + SEED in graph.nodes and len(graph.edges) == 2
    child = graph.nodes["doi:" + CHILD]
    assert child.title == "A useful later study" and "Zhao" in child.citation
    assert any("doi:" + CHILD in snapshot.nodes for snapshot in calls)

    def no_http(request):
        raise AssertionError(f"Cached expansion attempted {request.url.host}")

    client = resolver(store, cancel, no_http)
    try:
        expanded = CitationExplorer(client, CitationIndex(library), cancel, lambda *_: None).expand(
            graph, child.id
        )
    finally:
        client.close()
    assert expanded.levels["doi:" + GRANDCHILD] == 2
    assert expanded.parents("doi:" + GRANDCHILD) == [child.id]


def test_paced_providers_time_out_without_discarding_pdf_relationships(library, tmp_path):
    folder = tmp_path / "papers"
    seed_pdf(folder)
    index_folder(library, folder)
    papers = library.papers(str(folder))
    store, cancel = ReferenceStore(library), Event()
    store.link(papers[0], SEED)

    def no_http(request):
        raise AssertionError(f"Busy provider unexpectedly admitted {request.url.host}")

    client = resolver(store, cancel, no_http)
    for provider, state in client.scheduler.health.items():
        state.active = client.scheduler.concurrency[provider]
    try:
        graph = CitationExplorer(
            client, CitationIndex(library), cancel, lambda *_: None, lookup_seconds=0.2
        ).build(papers, 1)
    finally:
        client.close()
    assert not graph.complete
    assert graph.parents("doi:" + CHILD) == ["local:" + papers[0].path]
    assert graph.nodes["doi:" + CHILD].lookup_status == "Lookup timed out"
    assert not graph.nodes["doi:" + CHILD].needs_doi


def test_reference_labels_use_bibliography_or_identifier_when_metadata_is_incomplete():
    from papercraft.references import reference_stub

    citation = "Lee, K. 2025. A useful paper. Journal of Examples."
    stub = reference_stub({"unstructured": citation}, "seed", 0)
    assert stub.title == stub.citation == citation
    assert reference_stub({"_openalex_id": "W123"}, "seed", 0).title == "W123"
    structured = {"author": "Lee, K.", "year": "2025", "journal-title": "Journal of Examples"}
    assert reference_stub(structured, "seed", 0).title == "Lee, K. · 2025 · Journal of Examples"

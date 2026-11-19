from threading import Event

import httpx
from reportlab.pdfgen.canvas import Canvas

from papercraft.citation_explore import CitationExplorer
from papercraft.citation_index import CitationIndex
from papercraft.explore import ExplorePanel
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


def test_pdf_citations_render_offline_before_online_lookup_finishes(qtbot, library, tmp_path):
    folder = tmp_path / "paper"
    seed_pdf(folder)
    index_folder(library, folder)
    started, release = Event(), Event()

    def offline(request):
        started.set()
        assert release.wait(5)
        raise httpx.ConnectError("Offline", request=request)

    panel = ExplorePanel(library)
    qtbot.addWidget(panel)
    panel.client_factory = lambda store, cancel: resolver(store, cancel, offline)
    panel.set_library(str(folder), library.papers(str(folder)))
    panel.depth.setCurrentIndex(0)
    panel.show()
    try:
        panel.build_button.click()
        qtbot.waitUntil(lambda: started.is_set() and "doi:" + CHILD in panel.view.nodes)
        assert panel.job is not None
        assert panel.activity.isVisible()
        cards = panel.view.columns[1].ordered_papers
        assert [card.title.split(",")[0] for card in cards] == ["Zhao", "Ahmad"]
        assert cards[0].lookup_status == "Listed in PDF"
        assert "doi:10.1234/not-a-reference" not in panel.view.nodes
        panel.select_paper(cards[0].id)
        assert "A useful later study" in panel.citation_text.text()
        assert panel.abstract.text() == "Fetching abstract…"
        panel.expand_button.click()
        assert panel.queued_expansion == cards[0].id
        assert panel.job.cancel.is_set()
        assert "Switching to the selected branch" in panel.activity_label.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: panel.job is None and panel.detail_job is None, timeout=6000)
    assert "doi:" + CHILD in panel.view.nodes
    assert panel.graph.depth == 2
    assert panel.detail_retry.isVisible()
    assert not panel.activity.isVisible()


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


def test_large_pdf_bibliography_is_searchable_offline_and_restores_from_disk(
    qtbot, library, tmp_path
):
    folder = tmp_path / "long-bibliography"
    folder.mkdir()
    path = folder / "seed.pdf"
    pdf = Canvas(str(path))
    pdf.setTitle(TITLE)
    pdf.drawString(40, 760, TITLE)
    pdf.showPage()
    for first in range(1, 237, 45):
        text = pdf.beginText(40, 760)
        if first == 1:
            text.textLine("References")
        for i in range(first, min(first + 45, 237)):
            title = "The last cited study" if i == 236 else f"Study number {i:03}"
            text.textLine(f'[{i}] Lee, K. 2025. "{title}". Journal of Examples.')
        pdf.drawText(text)
        pdf.showPage()
    pdf.save()
    index_folder(library, folder)
    papers = library.papers(str(folder))

    def offline(request):
        raise httpx.ConnectError("Offline", request=request)

    panel = ExplorePanel(library)
    qtbot.addWidget(panel)
    panel.client_factory = lambda store, cancel: resolver(store, cancel, offline)
    panel.set_library(str(folder), papers)
    panel.depth.setCurrentIndex(0)
    panel.show()
    panel.build_button.click()
    qtbot.waitUntil(lambda: panel.job is None, timeout=15000)
    assert len(panel.graph.edges) == 236
    assert not panel.graph.truncated
    assert panel.view.columns[1].heading.text() == "DIRECT REFERENCES · 1–30 of 236"
    column = panel.view.columns[1]
    assert len(column.cards) == 30
    column.next_page.click()
    assert column.heading.text() == "DIRECT REFERENCES · 31–60 of 236"
    assert len(column.cards) == 30
    panel.search.setText("last cited study")
    (card,) = column.cards.values()
    card.click()
    assert panel.paper_title.text() == "The last cited study"
    assert "[236]" not in panel.citation_text.text()  # The numbering is a list marker.
    assert (
        'Lee, K. 2025. "The last cited study". Journal of Examples.' in panel.citation_text.text()
    )
    qtbot.waitUntil(lambda: panel.detail_job is None, timeout=5000)
    restored = panel.store.maps.load(str(folder), panel.seeds, 1)
    assert restored is not None and len(restored.graph.edges) == 236


def test_reference_labels_use_bibliography_or_identifier_when_metadata_is_incomplete():
    from papercraft.references import reference_stub

    citation = "Lee, K. 2025. A useful paper. Journal of Examples."
    stub = reference_stub({"unstructured": citation}, "seed", 0)
    assert stub.title == stub.citation == citation
    assert reference_stub({"_openalex_id": "W123"}, "seed", 0).title == "W123"
    structured = {"author": "Lee, K.", "year": "2025", "journal-title": "Journal of Examples"}
    assert reference_stub(structured, "seed", 0).title == "Lee, K. · 2025 · Journal of Examples"

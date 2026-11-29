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


def openalex_record(identity, title, references=(), doi=""):
    return {
        "id": f"https://openalex.org/{identity}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "abstract_inverted_index": {"Abstract": [0], "text": [1]},
        "referenced_works": [f"https://openalex.org/{ref}" for ref in references],
    }


def test_parent_controls_build_both_sides_and_restore_each_depth(
    qtbot, library, tmp_path, make_pdf
):
    folder = tmp_path / "papers"
    make_pdf(folder / "first.pdf", "First seed")
    make_pdf(folder / "second.pdf", "Second seed")
    index_folder(library, folder)
    for paper in library.papers(str(folder)):
        library.set_seed(str(folder), paper.path, True)
    papers = library.papers(str(folder))
    records = {
        "W101": openalex_record("W101", "First seed", ["W103", "W104"], SEED),
        "W102": openalex_record("W102", "Second seed", ["W101", "W103"], CHILD),
        "W103": openalex_record("W103", "A shared reference"),
        "W104": openalex_record("W104", "A shared citing paper", ["W101", "W102"]),
        "W105": openalex_record("W105", "A second-level citing paper", ["W104", "W101"]),
        "W106": openalex_record("W106", "An unrelated result", ["W999"]),
        "W107": openalex_record("W107", "Only cites the parent", ["W104"]),
    }
    queries = []

    def openalex(request):
        if request.url.host != "api.openalex.org":
            return httpx.Response(404)
        if request.url.path == f"/works/https://doi.org/{SEED}":
            return httpx.Response(200, json=records["W101"])
        if request.url.path == f"/works/https://doi.org/{CHILD}":
            return httpx.Response(200, json=records["W102"])
        if record := records.get(request.url.path.removeprefix("/works/")):
            return httpx.Response(200, json=record)
        query = request.url.params.get("filter", "")
        if query.startswith("openalex:"):
            keys = query.removeprefix("openalex:").split("|")
            return httpx.Response(200, json={"results": [records[key] for key in keys]})
        if not query.startswith("cites:"):
            return httpx.Response(404)
        queries.append(query)
        matches = {
            "cites:W101|W102": ("W102", "W104", "W105", "W106"),
            "cites:W104|W105": ("W105", "W107"),
        }
        results = [records[key] for key in matches[query]]
        return httpx.Response(200, json={"meta": {"count": len(results)}, "results": results})

    panel = ExplorePanel(library)
    qtbot.addWidget(panel)
    panel.resize(1220, 660)
    panel.client_factory = lambda store, cancel: resolver(store, cancel, openalex)
    for paper in papers:
        panel.store.link(paper, SEED if paper.title == "First seed" else CHILD)
    panel.set_library(str(folder), papers)
    panel.show()
    panel.depth.setCurrentIndex(0)
    assert not panel.show_parents.isChecked()
    assert not panel.parent_depth.isEnabled()
    panel.build_button.click()
    qtbot.waitUntil(lambda: panel.job is None)
    assert not queries
    assert list(panel.view.columns) == [0, 1]
    assert panel.graph.levels["openalex:W104"] == 1

    panel.show_parents.click()
    assert panel.parent_depth.isEnabled()
    assert panel.parent_depth.count() == 2
    panel.parent_depth.setCurrentIndex(1)
    panel.build_button.click()
    qtbot.waitUntil(lambda: panel.job is None)
    assert queries == ["cites:W101|W102", "cites:W104|W105"]
    assert list(panel.view.columns) == [-2, -1, 0, 1]
    assert panel.graph.complete
    assert panel.graph.levels == {
        f"doi:{SEED}": 0,
        f"doi:{CHILD}": 0,
        "openalex:W103": 1,
        "openalex:W104": -1,
        "openalex:W105": -1,
        "openalex:W107": -2,
    }
    assert ("openalex:W104", f"doi:{SEED}") in panel.graph.edges
    assert ("openalex:W104", f"doi:{CHILD}") in panel.graph.edges
    assert ("openalex:W105", "openalex:W104") in panel.graph.edges
    assert ("openalex:W107", "openalex:W104") in panel.graph.edges
    assert (f"doi:{SEED}", "openalex:W103") in panel.graph.edges
    panel.select_paper("openalex:W104")
    label, *titles = panel.provenance.text().split("\n\n")[0].splitlines()
    assert label == "Cites"
    assert set(titles) == {"First seed", "Second seed"}
    assert ("openalex:W104", f"doi:{SEED}") in [
        (source, target) for source, target, *_ in panel.view.links
    ]

    reopened = ExplorePanel(library)
    qtbot.addWidget(reopened)
    reopened.set_library(str(folder), papers)
    assert reopened.show_parents.isChecked()
    assert reopened.parent_depth.currentIndex() == 1
    assert reopened.graph.levels == panel.graph.levels
    reopened.parent_depth.setCurrentIndex(0)
    assert "openalex:W107" not in reopened.graph.nodes
    reopened.show_parents.click()
    assert list(reopened.view.columns) == [0, 1]
    assert "openalex:W103" in reopened.graph.nodes
    assert reopened.graph.levels["openalex:W104"] == 1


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


def test_pdf_citations_render_offline_before_online_lookup_finishes(qtbot, library, tmp_path):
    folder = tmp_path / "paper"
    seed_pdf(folder)
    index_folder(library, folder)
    for paper in library.papers(str(folder)):
        library.set_seed(str(folder), paper.path, True)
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
    for paper in library.papers(str(folder)):
        library.set_seed(str(folder), paper.path, True)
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

import sqlite3
from contextlib import closing
from dataclasses import replace
from threading import Event

import httpx
import pypdfium2 as pdfium
import pytest
from pypdf import PdfWriter
from PySide6.QtCore import QSettings

from papercraft import enrichment, ocr
from papercraft.ai import ChatError
from papercraft.enrichment import enrich_paper, lookup_metadata
from papercraft.indexing import index_folder
from papercraft.library import Library, Paper
from papercraft.references import CrossrefClient, ReferenceGraph, ReferenceStore, parse_work
from papercraft.window import MainWindow

ABSTRACT = "A sufficiently long abstract describing reliable retrieval across research documents."
TITLE = "Reliable retrieval across research documents"
DOI = "10.1234/retrieval.2025"
WORK = {
    "DOI": DOI,
    "title": [TITLE],
    "author": [{"given": "Maya", "family": "Chen"}],
    "published": {"date-parts": [[2025, 5]]},
    "abstract": f"<jats:p><jats:title>Abstract</jats:title>{ABSTRACT}</jats:p>",
}


def mock_crossref(monkeypatch, handler):
    def handle(request):
        if request.url.host != "api.crossref.org":
            return httpx.Response(404)
        return handler(request)

    return mock_sources(monkeypatch, handle)


def mock_sources(monkeypatch, handler):
    def client(store, cancelled):
        return CrossrefClient(
            store, cancelled, httpx.Client(transport=httpx.MockTransport(handler)), interval=0
        )

    monkeypatch.setattr(enrichment, "MetadataResolver", client)
    return client


def test_doi_lookup_and_plain_text_metadata(library, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"message": WORK})

    mock_crossref(monkeypatch, handler)
    paper = Paper(path="/papers/paper.pdf", title=TITLE)
    metadata = lookup_metadata(paper, f"{TITLE}\nhttps://doi.org/{DOI}\nAbstract", Event(), library)
    assert metadata == {
        "title": TITLE,
        "authors": "Maya Chen",
        "year": "2025",
        "abstract": ABSTRACT,
        "doi": DOI,
        "_source": "Crossref",
        "_incomplete": False,
    }
    assert len(requests) == 1
    assert requests[0].url.path == f"/works/{DOI}"
    assert requests[0].content == b""


@pytest.mark.parametrize(
    "items,accepted",
    [
        ([WORK], True),
        ([{**WORK, "title": ["An unrelated paper on a different topic"]}], False),
        ([WORK, {**WORK, "DOI": "10.5678/another"}], False),
    ],
)
def test_title_search_rejects_unrelated_and_ambiguous_matches(
    library, monkeypatch, items, accepted
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"message": {"items": items}})

    mock_crossref(monkeypatch, handler)
    result = lookup_metadata(Paper(path="/paper.pdf", title=TITLE), "", Event(), library)
    assert bool(result) == accepted
    assert requests[0].url.params["query.bibliographic"] == TITLE


def test_short_filename_and_reference_doi_are_not_used(library, monkeypatch):
    mock_crossref(monkeypatch, lambda _: pytest.fail("Unreliable identity was sent online"))
    assert lookup_metadata(Paper(path="/DRF.pdf", title="DRF"), "", Event(), library) == {}
    assert (
        lookup_metadata(Paper(path="/DRF.pdf", title="DRF"), f"References\n{DOI}", Event(), library)
        == {}
    )


def test_line_wrapped_scan_title_can_match_full_online_title(library, monkeypatch):
    mock_crossref(monkeypatch, lambda _: httpx.Response(200, json={"message": WORK}))
    result = lookup_metadata(
        Paper(path="/DRF.pdf", title="DRF"),
        f"Reliable retrieval\nacross research documents\nMaya Chen\n{DOI}\nAbstract",
        Event(),
        library,
    )
    assert result["title"] == TITLE


def test_wrong_doi_title_falls_back_to_title_search(library, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/works":
            return httpx.Response(200, json={"message": {"items": [WORK]}})
        return httpx.Response(200, json={"message": {**WORK, "title": ["Unrelated citation"]}})

    mock_crossref(monkeypatch, handler)
    result = lookup_metadata(Paper(path="/paper.pdf", title=TITLE), DOI, Event(), library)
    assert result["title"] == TITLE
    assert len(requests) == 2


@pytest.mark.parametrize("provider", ["datacite", "openalex", "openalex_without_doi"])
def test_reading_recovers_metadata_with_explore_providers(library, tmp_path, monkeypatch, provider):
    monkeypatch.setattr(enrichment, "lookup_metadata", lookup_metadata)
    path = tmp_path / "DRF.pdf"
    with PdfWriter() as writer:
        writer.add_blank_page(width=595, height=842)
        writer.write(path)
    index_folder(library, tmp_path)
    library.set_reader_state(str(path), notes="Keep notes", bookmarked=True, page=1)
    calls, recognitions = [], []
    front = "Reliable retrieval\nacross research documents\nMaya Chen\n2025\n"
    # A readable title and author are enough even when OCR cannot recover the abstract.
    monkeypatch.setattr(
        ocr, "recognize", lambda _: recognitions.append(1) or front + "Introduction\nPRIVATE BODY"
    )

    def handler(request):
        calls.append(request)
        if request.url.host == "api.datacite.org" and provider == "datacite":
            item = {
                "attributes": {
                    "doi": DOI,
                    "titles": [{"title": TITLE}],
                    "creators": [{"givenName": "Maya", "familyName": "Chen"}],
                    "publicationYear": 2025,
                    "types": {"resourceTypeGeneral": "Text"},
                    "descriptions": [{"descriptionType": "Abstract", "description": ABSTRACT}],
                }
            }
            return httpx.Response(200, json={"data": [item]})
        if request.url.host == "api.openalex.org" and provider.startswith("openalex"):
            item = {
                "id": "https://openalex.org/W123",
                "doi": "https://doi.org/" + DOI if provider == "openalex" else None,
                "title": TITLE,
                "authorships": [{"author": {"display_name": "Maya Chen"}}],
                "publication_year": 2025,
                "abstract_inverted_index": {
                    word: [i for i, value in enumerate(ABSTRACT.split()) if value == word]
                    for word in ABSTRACT.split()
                },
            }
            return httpx.Response(200, json={"results": [item]})
        return httpx.Response(404)

    mock_sources(monkeypatch, handler)
    enrich_paper(library, str(path), Event())
    paper = Library(library.path).get(str(path))
    assert (paper.title, paper.authors, paper.year, paper.abstract) == (
        TITLE,
        "Maya Chen",
        "2025",
        ABSTRACT,
    )
    assert paper.doi == ("" if provider == "openalex_without_doi" else DOI)
    assert paper.status == "ready"
    assert ("DataCite" if provider == "datacite" else "OpenAlex") in paper.detail
    assert (paper.notes, paper.bookmarked, paper.page) == ("Keep notes", True, 1)
    assert recognitions == [1]  # The resolver reuses the reader's prepared OCR text.
    assert all("PRIVATE" not in str(request.url) for request in calls)
    assert all(str(tmp_path) not in str(request.url) for request in calls)
    assert all(request.content == b"" for request in calls)


def test_reading_reuses_explore_cache_and_preserves_complete_abstract(
    library, tmp_path, make_pdf, monkeypatch
):
    monkeypatch.setattr(enrichment, "lookup_metadata", lookup_metadata)
    path = make_pdf(tmp_path / "paper.pdf", title=TITLE, abstract=False)
    index_folder(library, tmp_path)
    paper = library.get(str(path))
    library.upsert(str(tmp_path), replace(paper, authors=""))
    paper = library.get(str(path))
    source = (
        "<jats:p>"
        + "Research evidence. " * 400
        + r"<inline-formula><tex-math>x^2</tex-math></inline-formula>.</jats:p>"
    )

    def handler(request):
        if request.url.path == "/works":
            return httpx.Response(200, json={"message": {"items": [{**WORK, "abstract": source}]}})
        return httpx.Response(404)

    factory = mock_sources(monkeypatch, handler)
    client = factory(ReferenceStore(library), Event())
    try:
        explored = parse_work(client.resolve(paper))
    finally:
        client.close()

    def cached_only(_request):
        pytest.fail("Reading repeated an Explore metadata request")

    mock_sources(monkeypatch, cached_only)
    enrich_paper(library, str(path), Event())
    result = library.get(str(path))
    assert (result.title, result.authors, result.year, result.abstract, result.doi) == (
        explored.title,
        explored.authors,
        explored.year,
        explored.abstract,
        explored.doi,
    )
    assert len(result.abstract) > 6000
    assert r"\(x^2\)" in result.abstract


def test_previous_crossref_only_failure_is_retried(library, tmp_path, make_pdf, monkeypatch):
    path = make_pdf(tmp_path / "paper.pdf", abstract=False)
    index_folder(library, tmp_path)
    paper = library.get(str(path))
    old_stamp = ocr.fingerprint(path)
    library.save_metadata(paper, old_stamp)
    assert not library.metadata_due(str(path), old_stamp)
    assert library.metadata_due(str(path), enrichment.metadata_stamp(path))
    calls = []
    monkeypatch.setattr(
        enrichment, "lookup_metadata", lambda *_: calls.append(1) or {"abstract": ABSTRACT}
    )
    enrich_paper(library, str(path), Event())
    assert calls == [1]
    assert library.get(str(path)).abstract == ABSTRACT


@pytest.mark.parametrize("interruption", ["cancelled", "replaced", "reindexed"])
def test_explore_metadata_does_not_update_cancelled_or_changed_papers(
    library, tmp_path, make_pdf, interruption
):
    path = make_pdf(tmp_path / "paper.pdf", title=TITLE, abstract=False)
    index_folder(library, tmp_path)
    original = library.get(str(path))
    work = replace(parse_work(WORK), local_paths=(str(path),))
    graph = ReferenceGraph(nodes={work.id: work}, levels={work.id: 0})
    cancelled = Event()
    if interruption == "cancelled":
        cancelled.set()
    else:
        make_pdf(path, title="A different paper", pages=1, abstract=False)
        if interruption == "reindexed":
            index_folder(library, tmp_path)
    assert enrichment.save_discovered_metadata(library, [original], graph, cancelled) == []
    assert not library.get(str(path)).abstract


def test_explore_updates_reading_even_after_a_cached_unsuccessful_lookup(
    qtbot, library, tmp_path, make_pdf
):
    root = tmp_path / "papers"
    path = make_pdf(root / "paper.pdf", title=TITLE, abstract=False)
    index_folder(library, root)
    library.upsert(str(root), replace(library.get(str(path)), authors=""))
    library.set_seed(str(root), str(path), True)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(root))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.enrichment_worker is None)
    assert not library.metadata_due(str(path), enrichment.metadata_stamp(path))

    class LocalClient:
        def __init__(self, *_):
            pass

        def resolve(self, _paper):
            return {**WORK, "reference": []}

        def close(self):
            pass

    window.explore.client_factory = LocalClient
    window.read_paper()
    window.reader.jump(1)
    window.chat.composer.setPlainText("Keep my draft")
    window.new_note()
    window.note_pane.page.text.setPlainText("Keep my notes")
    window.set_workspace("explore")
    window.explore.build_map()
    qtbot.waitUntil(lambda: window.explore.job is None)
    qtbot.waitUntil(lambda: window.current.abstract == ABSTRACT)
    window.set_workspace("reading")
    assert window.abstract_label.text() == ABSTRACT
    assert window.current.authors == "Maya Chen" and window.current.year == "2025"
    assert window.current.doi == DOI and window.current.status == "ready"
    assert window.stack.currentWidget() is window.reader
    assert window.reader.view.pageNavigator().currentPage() == 1
    assert window.chat.composer.toPlainText() == "Keep my draft"
    assert window.note_pane.page.text.toPlainText() == "Keep my notes"
    assert Library(library.path).get(str(path)).abstract == ABSTRACT
    window.close()
    qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)


def test_scan_enriches_without_opening_reader_and_survives_restart(
    library, make_pdf, tmp_path, monkeypatch
):
    source = make_pdf(tmp_path / "source.pdf", pages=4)
    root = tmp_path / "papers"
    root.mkdir()
    path = root / "DRF.pdf"
    with PdfWriter() as writer, ocr._pdf_lock, pdfium.PdfDocument(source) as document:
        for number in range(4):
            with closing(document[number]) as page, closing(page.render(scale=1)) as bitmap:
                with bitmap.to_pil().convert("RGB") as image:
                    image_pdf = tmp_path / f"page{number}.pdf"
                    image.save(image_pdf, "PDF")
            writer.append(image_pdf)
        writer.write(path)
    index_folder(library, root)
    assert library.get(str(path)).status == "scanned"
    library.set_reader_state(str(path), notes="Keep notes", bookmarked=True, page=2)
    tag = library.save_tag("Research", "#112233")
    library.set_paper_tags(str(path), [tag.id])
    calls = []
    monkeypatch.setattr(
        ocr,
        "recognize",
        lambda _: calls.append(1) or f"{TITLE}\nMaya Chen\nAbstract\n{ABSTRACT}\n1 Introduction",
    )
    monkeypatch.setattr(
        enrichment,
        "lookup_metadata",
        lambda *_: {
            "title": TITLE,
            "authors": "Maya Chen",
            "year": "2025",
            "doi": DOI,
        },
    )
    enrich_paper(library, str(path), Event())
    paper = Library(library.path).get(str(path))
    assert (paper.title, paper.authors, paper.year, paper.doi) == (TITLE, "Maya Chen", "2025", DOI)
    assert paper.abstract == ABSTRACT
    assert paper.status == "ready"
    assert "OCR" in paper.detail and "Crossref" in paper.detail
    assert (paper.notes, paper.bookmarked, paper.page, paper.tags) == (
        "Keep notes",
        True,
        2,
        (tag,),
    )
    assert len(calls) == 3  # Metadata recovery only needs the first three pages.
    assert index_folder(library, root).updated == 0
    assert library.get(str(path)).abstract == ABSTRACT
    enrich_paper(library, str(path), Event())
    assert len(calls) == 3
    full = ocr.prepare_text(library, str(path), "", Event())
    assert len(full.pages) == 4 and len(calls) == 4


def test_missing_metadata_cached_and_force_refresh_retries(
    library, make_pdf, tmp_path, monkeypatch
):
    root = tmp_path / "papers"
    path = make_pdf(root / "one.pdf", abstract=False)
    index_folder(library, root)
    calls = []
    monkeypatch.setattr(enrichment, "lookup_metadata", lambda *_: calls.append(1) or {})
    enrich_paper(library, str(path), Event())
    enrich_paper(library, str(path), Event())
    assert calls == [1]
    assert library.get(str(path)).abstract == ""
    index_folder(library, root, force=True)
    enrich_paper(library, str(path), Event())
    assert calls == [1, 1]


def test_offline_lookup_keeps_local_abstract_and_existing_metadata(
    library, make_pdf, tmp_path, monkeypatch
):
    path = make_pdf(tmp_path / "paper.pdf")
    index_folder(library, tmp_path)
    original = library.get(str(path))
    library.upsert(str(tmp_path), replace(original, abstract="", status="no_abstract"))

    def offline(*_):
        raise httpx.ConnectError("Offline")

    monkeypatch.setattr(enrichment, "lookup_metadata", offline)
    enrich_paper(library, str(path), Event())
    result = library.get(str(path))
    assert result.abstract == original.abstract
    assert result.title == original.title and result.authors == original.authors
    assert result.status == "ready" and "unavailable" in result.detail


def test_cancellation_or_replaced_file_does_not_save_stale_metadata(
    library, make_pdf, tmp_path, monkeypatch
):
    path = make_pdf(tmp_path / "paper.pdf", abstract=False)
    index_folder(library, tmp_path)
    cancelled = Event()

    def cancel(*_):
        cancelled.set()
        return {"abstract": ABSTRACT}

    monkeypatch.setattr(enrichment, "lookup_metadata", cancel)
    with pytest.raises(ChatError, match="Cancelled"):
        enrich_paper(library, str(path), cancelled)
    assert not library.get(str(path)).abstract

    def replace_file(*_):
        make_pdf(path, title="A different document", pages=1)
        return {"abstract": ABSTRACT}

    monkeypatch.setattr(enrichment, "lookup_metadata", replace_file)
    enrich_paper(library, str(path), Event())
    assert not library.get(str(path)).abstract


def test_lookup_still_runs_when_local_text_recovery_fails(library, make_pdf, tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "paper.pdf", abstract=False)
    index_folder(library, tmp_path)

    def unavailable(*_args, **_kwargs):
        raise ChatError("Local OCR unavailable")

    monkeypatch.setattr(enrichment, "prepare_text", unavailable)
    monkeypatch.setattr(enrichment, "lookup_metadata", lambda *_: {"abstract": ABSTRACT})
    enrich_paper(library, str(path), Event())
    result = library.get(str(path))
    assert result.abstract == ABSTRACT and result.status == "ready"
    assert "Local text recovery unavailable" in result.detail


def test_enrichment_updates_overview_without_disrupting_reader_or_chat(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    root = tmp_path / "papers"
    path = make_pdf(root / "paper.pdf", abstract=False)
    index_folder(library, root)
    started, release = Event(), Event()

    def lookup(*_):
        started.set()
        release.wait(5)
        return {"abstract": ABSTRACT, "year": "2025", "doi": DOI}

    monkeypatch.setattr(enrichment, "lookup_metadata", lookup)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(root))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    try:
        qtbot.waitUntil(started.is_set)
        window.read_paper()
        window.reader.jump(1)
        window.chat.composer.setPlainText("Keep my draft")
        window.new_note()
        window.note_pane.page.text.setPlainText("Keep my notes")
        release.set()
        qtbot.waitUntil(lambda: window.enrichment_worker is None)
        assert window.current.path == str(path)
        assert window.abstract_label.text() == ABSTRACT
        assert "2025" in window.authors_label.text()
        assert DOI in window.extraction_note.text()
        assert window.stack.currentWidget() is window.reader
        assert window.reader.view.pageNavigator().currentPage() == 1
        assert window.chat.composer.toPlainText() == "Keep my draft"
        assert window.note_pane.page.text.toPlainText() == "Keep my notes"
    finally:
        release.set()
        window.close()
        qtbot.waitUntil(lambda: window.enrichment_worker is None)
        qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)


def test_existing_database_migrates_without_losing_papers(tmp_path):
    path = tmp_path / "old.sqlite3"
    library = Library(path)
    library.upsert("/papers", Paper(path="/papers/paper.pdf", title=TITLE))
    library.set_reader_state("/papers/paper.pdf", notes="Keep")
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE papers DROP COLUMN doi")
        db.execute("PRAGMA user_version=2")
    paper = Library(path).get("/papers/paper.pdf")
    assert paper.title == TITLE and paper.notes == "Keep" and paper.doi == ""


def test_bulk_enrichment_includes_unselected_papers(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    root = tmp_path / "papers"
    first = make_pdf(root / "first.pdf", title="A first research paper", abstract=False)
    second = make_pdf(root / "second.pdf", title="B second research paper", abstract=False)
    calls = []
    monkeypatch.setattr(
        enrichment,
        "lookup_metadata",
        lambda paper, *_: calls.append(paper.path) or {"abstract": ABSTRACT},
    )
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    window.set_folder(root)
    qtbot.waitUntil(lambda: window.worker is None)
    qtbot.waitUntil(lambda: window.enrichment_worker is None)
    assert set(calls) == {str(first), str(second)}
    assert window.current.path == str(first)
    assert all(paper.abstract == ABSTRACT for paper in window.all_papers)
    window.close()
    qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)


def test_close_cancels_pending_metadata_without_saving_result(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    root = tmp_path / "papers"
    path = make_pdf(root / "paper.pdf", abstract=False)
    index_folder(library, root)
    started, release = Event(), Event()

    def lookup(*_):
        started.set()
        release.wait(5)
        return {"abstract": ABSTRACT}

    monkeypatch.setattr(enrichment, "lookup_metadata", lookup)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(root))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    try:
        qtbot.waitUntil(started.is_set)
        window.close()
        assert window.enrichment_worker.cancelled.is_set()
        assert window.isVisible()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not window.isVisible())
    assert not library.get(str(path)).abstract

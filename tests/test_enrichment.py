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
    client = httpx.Client
    monkeypatch.setattr(
        enrichment.httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )


def test_doi_lookup_and_plain_text_metadata(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"message": WORK})

    mock_crossref(monkeypatch, handler)
    paper = Paper(path="/papers/paper.pdf", title=TITLE)
    metadata = lookup_metadata(paper, f"{TITLE}\nhttps://doi.org/{DOI}\nAbstract", Event())
    assert metadata == {
        "title": TITLE,
        "authors": "Maya Chen",
        "year": "2025",
        "abstract": ABSTRACT,
        "doi": DOI,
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
def test_title_search_rejects_unrelated_and_ambiguous_matches(monkeypatch, items, accepted):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"message": {"items": items}})

    mock_crossref(monkeypatch, handler)
    result = lookup_metadata(Paper(path="/paper.pdf", title=TITLE), "", Event())
    assert bool(result) == accepted
    assert requests[0].url.params["query.title"] == TITLE


def test_short_filename_and_reference_doi_are_not_used(monkeypatch):
    mock_crossref(monkeypatch, lambda _: pytest.fail("Unreliable identity was sent online"))
    assert lookup_metadata(Paper(path="/DRF.pdf", title="DRF"), "", Event()) == {}
    assert lookup_metadata(Paper(path="/DRF.pdf", title="DRF"), f"References\n{DOI}", Event()) == {}


def test_line_wrapped_scan_title_can_match_full_online_title(monkeypatch):
    mock_crossref(monkeypatch, lambda _: httpx.Response(200, json={"message": WORK}))
    result = lookup_metadata(
        Paper(path="/DRF.pdf", title="DRF"),
        f"Reliable retrieval\nacross research documents\nMaya Chen\nAbstract\n{DOI}",
        Event(),
    )
    assert result["title"] == TITLE


def test_wrong_doi_title_falls_back_to_title_search(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/works":
            return httpx.Response(200, json={"message": {"items": [WORK]}})
        return httpx.Response(200, json={"message": {**WORK, "title": ["Unrelated citation"]}})

    mock_crossref(monkeypatch, handler)
    result = lookup_metadata(Paper(path="/paper.pdf", title=TITLE), DOI, Event())
    assert result["title"] == TITLE
    assert len(requests) == 2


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
        window.notes_edit.setPlainText("Keep my notes")
        release.set()
        qtbot.waitUntil(lambda: window.enrichment_worker is None)
        assert window.current.path == str(path)
        assert window.abstract_label.text() == ABSTRACT
        assert "2025" in window.authors_label.text()
        assert DOI in window.extraction_note.text()
        assert window.stack.currentWidget() is window.reader
        assert window.reader.view.pageNavigator().currentPage() == 1
        assert window.chat.composer.toPlainText() == "Keep my draft"
        assert window.notes_edit.toPlainText() == "Keep my notes"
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

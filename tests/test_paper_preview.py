from pathlib import Path
from threading import Event

import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QFileDialog

from papercraft.openalex import normalize_work
from papercraft.paper_preview import PaperPreview
from papercraft.preview_pdf import cached_pdf, prepare_preview
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    ReferencePaper,
    ReferenceStore,
    parse_work,
)
from papercraft.themes import THEMES


def paper(**kwargs):
    return ReferencePaper("doi:10.1234/test", "A paper to preview", doi="10.1234/test", **kwargs)


def test_downloaded_preview_is_cached_without_adding_library_membership(
    library, make_pdf, tmp_path
):
    source = make_pdf(tmp_path / "source.pdf").read_bytes()
    store = ReferenceStore(library)
    item = paper(preview_url="https://example.org/paper.pdf")
    calls = []

    def download(url, path, cancel):
        calls.append(url)
        path.write_bytes(source)

    path = prepare_preview(item, store, Event(), download=download)
    assert Path(path).is_file()
    assert path == str(cached_pdf(item, store))
    assert not library.papers(str(tmp_path))
    assert prepare_preview(item, store, Event(), download=download) == path
    assert len(calls) == 1
    assert not list(Path(path).parent.glob("*.part"))


def test_pdf_source_falls_back_to_openalex_and_corrupt_cache_is_replaced(
    library, make_pdf, tmp_path
):
    data = make_pdf(tmp_path / "source.pdf").read_bytes()
    store = ReferenceStore(library)
    item = paper(preview_url="https://example.org/paywall")
    calls = []

    def download(url, path, cancel):
        calls.append(url)
        path.write_bytes(data if url.endswith(".pdf") else b"<html>Login required</html>")

    class Client:
        def __init__(self, store, cancel):
            pass

        def pdf_sources(self, identity):
            assert identity == item.doi
            return ["https://example.org/open.pdf"]

        def close(self):
            pass

    target = cached_pdf(item, store)
    target.parent.mkdir()
    target.write_text("Corrupt cached file")
    assert prepare_preview(item, store, Event(), client_factory=Client, download=download) == str(
        target
    )
    assert target.read_bytes() == data
    assert calls == [item.preview_url, "https://example.org/open.pdf"]


def test_cancel_and_invalid_pdf_remove_partial_downloads(library):
    item = paper(preview_url="https://example.org/paper.pdf")
    store = ReferenceStore(library)
    cancel = Event()

    def download(url, path, cancel):
        path.write_bytes(b"partial data")
        cancel.set()

    with pytest.raises(Cancelled):
        prepare_preview(item, store, cancel, download=download)
    assert not cached_pdf(item, store).exists()
    assert not list(cached_pdf(item, store).parent.glob("*.part"))

    class Client:
        def __init__(self, *args):
            pass

        def pdf_sources(self, identity):
            return []

        def close(self):
            pass

    with pytest.raises(DiscoveryError, match="readable PDF"):
        prepare_preview(
            item,
            store,
            Event(),
            client_factory=Client,
            download=lambda url, path, cancel: path.write_bytes(b"%PDF-1.7\nbroken"),
        )
    assert not cached_pdf(item, store).exists()
    assert not list(cached_pdf(item, store).parent.glob("*.part"))


def test_no_online_source_is_an_explicit_fallback(library):
    class Client:
        def __init__(self, *args):
            pass

        def pdf_sources(self, identity):
            return []

        def close(self):
            pass

    with pytest.raises(DiscoveryError, match="Choose a local PDF"):
        prepare_preview(paper(), ReferenceStore(library), Event(), client_factory=Client)


def test_oa_pdf_links_are_separate_from_licensed_seed_downloads():
    work = normalize_work(
        {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1234/test",
            "title": "Paper",
            "best_oa_location": {
                "is_oa": True,
                "pdf_url": "https://example.org/paper.pdf",
                "license": None,
            },
        }
    )
    parsed = parse_work(work)
    assert parsed.preview_url == "https://example.org/paper.pdf"
    assert not parsed.pdf_url
    work["_preview_url"] = ""
    work["link"] = [{"content-type": "application/pdf", "URL": "https://publisher.org/paper.pdf"}]
    assert parse_work(work).preview_url == "https://publisher.org/paper.pdf"
    assert not parse_work(work).pdf_url
    closed = normalize_work(
        {
            "id": "W1",
            "title": "Paper",
            "locations": [
                {"is_oa": False, "pdf_url": "https://example.org/closed.pdf"},
            ],
        }
    )
    assert not closed["_preview_url"]


def test_preview_reads_cached_pdf_with_navigation_search_and_no_edits(
    qtbot, library, make_pdf, tmp_path
):
    source = make_pdf(tmp_path / "source.pdf")
    item = paper(abstract="Abstract with $x^2$.")
    dialog = PaperPreview(
        item, ReferenceStore(library), THEMES["Margin"], loader=lambda *_args: str(source)
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.job is None and dialog.path == str(source), timeout=10000)
    qtbot.waitUntil(lambda: dialog.reader.document.status() == QPdfDocument.Status.Ready)
    assert dialog.tabs.tabText(0) == "PDF"
    assert dialog.reader.document.pageCount() == 3
    assert not dialog.reader.view.editable
    assert not dialog.reader.view.allow_chat
    assert not dialog.reader.annotation_toolbar.isVisible()
    assert not dialog.reader.add_quote.isVisible()
    dialog.reader.jump(1)
    assert dialog.reader.view.pageNavigator().currentPage() == 1
    dialog.reader.focus_search()
    dialog.reader.search.setText("memory")
    qtbot.waitUntil(lambda: dialog.reader.search_model.count() > 0)
    dialog.reader.set_zoom("125%")
    assert dialog.reader.view.zoomFactor() == 1.25
    result = []
    dialog.add_requested.connect(lambda *args: result.append(args))
    survey = dialog.add.menu().actions()[1]
    assert survey.text().startswith("Survey")
    survey.trigger()
    assert result == [(str(source), False)]
    assert not dialog.isVisible()
    assert dialog.reader.path == ""
    assert not library.papers(str(tmp_path))


def test_preview_local_file_fallback_and_close_cancel_background_work(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    source = make_pdf(tmp_path / "source.pdf")

    def missing(*args):
        raise DiscoveryError("No readable online PDF was found.")

    dialog = PaperPreview(paper(), ReferenceStore(library), THEMES["Margin"], loader=missing)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.job is None and dialog.retry.isVisible())
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    dialog.choose.click()
    qtbot.waitUntil(lambda: dialog.reader.document.status() == QPdfDocument.Status.Ready)
    assert dialog.path == str(source)
    dialog.reject()
    assert dialog.reader.path == ""
    assert source.is_file()

    started = Event()

    def waiting(paper, store, cancel, progress):
        started.set()
        assert cancel.wait(5)
        raise Cancelled()

    other = PaperPreview(paper(), ReferenceStore(library), THEMES["Margin"], loader=waiting)
    qtbot.addWidget(other)
    other.show()
    qtbot.waitUntil(started.is_set)
    other.close()
    assert other.job.cancel.is_set()
    qtbot.waitUntil(lambda: other.job is None and not other.isVisible())


def test_add_paper_accepts_preview_file_without_another_picker(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    from papercraft.explore import ExplorePanel
    from papercraft.indexing import index_folder
    from papercraft.references import ReferenceGraph

    folder = tmp_path / "papers"
    make_pdf(folder / "seed.pdf")
    index_folder(library, folder)
    source = make_pdf(tmp_path / "preview.pdf", title="The discovered paper")
    panel = ExplorePanel(library)
    qtbot.addWidget(panel)
    panel.set_library(str(folder), library.papers(str(folder)))
    item = paper()
    panel.show_graph(ReferenceGraph(nodes={item.id: item}, levels={item.id: 1}))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: pytest.fail("Unexpected picker"))
    monkeypatch.setattr(panel, "build_map", lambda **kwargs: None)
    added = []
    panel.library_changed.connect(added.append)
    panel.add_paper(identity=item.id, source=source, seed=False)
    qtbot.waitUntil(lambda: panel.job is None, timeout=10000)
    assert len(added) == 1
    assert Path(added[0]).is_relative_to(folder)
    assert source.is_file()
    papers = {p.path: p for p in library.papers(str(folder))}
    assert len(papers) == 2
    assert not papers[added[0]].seed
    assert "Survey" in panel.status
    assert panel.graph.nodes[item.id].local_paths == (added[0],)
    assert panel.view.nodes[item.id].paper.local_paths == (added[0],)
    assert panel.add_button.text() == "Move to Seed"


def test_closing_preview_before_start_does_not_launch_download(qtbot, library):
    calls = []
    dialog = PaperPreview(
        paper(),
        ReferenceStore(library),
        THEMES["Margin"],
        loader=lambda *args: calls.append(args),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.reject()
    qtbot.wait(20)
    assert not calls
    assert dialog.job is None

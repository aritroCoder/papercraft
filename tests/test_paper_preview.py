from pathlib import Path
from threading import Event

import pytest

from papercraft.openalex import normalize_work
from papercraft.preview_pdf import cached_pdf, prepare_preview
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    ReferencePaper,
    ReferenceStore,
    parse_work,
)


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

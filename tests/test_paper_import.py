from threading import Event

import httpx
import pytest

from papercraft.indexing import index_folder
from papercraft.paper_import import download_pdf, import_paper, public_pdf_url
from papercraft.references import Cancelled, DiscoveryError, ReferencePaper, ReferenceStore


def reference():
    return ReferencePaper("doi:10.1234/a", "A new paper", doi="10.1234/a")


def test_local_import_is_in_folder_indexed_and_deduplicated(library, tmp_path, make_pdf):
    source = make_pdf(tmp_path / "source" / "paper.pdf", title="A new paper")
    folder = tmp_path / "papers"
    folder.mkdir()
    store = ReferenceStore(library)
    paper = import_paper(reference(), folder, store, Event(), source=source)
    assert paper.path != str(source)
    assert paper.pages == 3
    assert source.is_file()
    assert library.papers(str(folder)) == [paper]
    assert store.linked_doi(paper) == "10.1234/a"
    again = import_paper(reference(), folder, store, Event(), source=source)
    assert again.path == paper.path
    assert len(list(folder.glob("*.pdf"))) == 1
    index_folder(library, folder)
    assert len(library.papers(str(folder))) == 1
    assert store.linked_doi(library.get(paper.path)) == "10.1234/a"


def test_existing_local_pdf_preserves_notes(library, tmp_path, make_pdf):
    folder = tmp_path / "papers"
    source = make_pdf(folder / "already.pdf")
    index_folder(library, folder)
    library.set_reader_state(str(source), notes="Keep my note", bookmarked=True, page=1)
    paper = import_paper(reference(), folder, ReferenceStore(library), Event(), source=source)
    assert paper.path == str(source)
    assert paper.notes == "Keep my note" and paper.bookmarked and paper.page == 1
    assert len(list(folder.glob("*.pdf"))) == 1


def test_collision_does_not_overwrite(library, tmp_path, make_pdf):
    import hashlib

    folder = tmp_path / "papers"
    digest = hashlib.sha256(reference().id.encode()).hexdigest()[:10]
    occupied = make_pdf(folder / f"A new paper-{digest}.pdf", title="Other paper")
    before = occupied.read_bytes()
    source = make_pdf(tmp_path / "source.pdf", title="A new paper")
    paper = import_paper(reference(), folder, ReferenceStore(library), Event(), source=source)
    assert paper.path != str(occupied)
    assert occupied.read_bytes() == before


def test_html_invalid_pdf_and_cancel_leave_no_file_or_membership(library, tmp_path):
    folder = tmp_path / "papers"
    folder.mkdir()
    source = tmp_path / "bad.pdf"
    store = ReferenceStore(library)
    for data in (b"<html>Login required</html>", b"%PDF-1.7\ninvalid document"):
        source.write_bytes(data)
        with pytest.raises(DiscoveryError):
            import_paper(reference(), folder, store, Event(), source=source)
        assert not list(folder.iterdir())
        assert library.papers(str(folder)) == []
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        import_paper(reference(), folder, store, cancel, source=source)
    assert not list(folder.iterdir())


def test_failed_registration_removes_created_file(library, tmp_path, make_pdf, monkeypatch):
    folder = tmp_path / "papers"
    folder.mkdir()
    source = make_pdf(tmp_path / "source.pdf")

    def fail(*args, **kwargs):
        raise OSError("Disk full")

    monkeypatch.setattr(library, "upsert", fail)
    with pytest.raises(OSError, match="Disk full"):
        import_paper(reference(), folder, ReferenceStore(library), Event(), source=source)
    assert not list(folder.iterdir())


def test_redirects_are_validated_and_pdf_download_is_indexed(
    library, tmp_path, make_pdf, monkeypatch
):
    pdf = make_pdf(tmp_path / "sample.pdf").read_bytes()
    folder = tmp_path / "papers"
    folder.mkdir()
    checked = []
    monkeypatch.setattr("papercraft.paper_import.public_pdf_url", lambda url: checked.append(url))

    def handler(request):
        if request.url.path == "/source":
            return httpx.Response(302, headers={"location": "/paper.pdf"})
        return httpx.Response(200, content=pdf)

    work = ReferencePaper(
        "doi:10.1234/a", "A new paper", doi="10.1234/a", pdf_url="https://example.org/source"
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = import_paper(work, folder, ReferenceStore(library), Event(), client=client)
    assert result.pages == 3
    assert checked == ["https://example.org/source", "https://example.org/paper.pdf"]


def test_private_hosts_and_non_http_urls_rejected():
    for url in (
        "file:///etc/passwd",
        "https://127.0.0.1/secret",
        "http://[::1]/",
        "https://a:b@example.org/x",
    ):
        with pytest.raises(DiscoveryError):
            public_pdf_url(url)


def test_download_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("papercraft.paper_import.public_pdf_url", lambda _: None)
    monkeypatch.setattr("papercraft.paper_import.MAX_PDF_BYTES", 5)
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"123456"))
    ) as client:
        with pytest.raises(DiscoveryError, match="limit"):
            download_pdf("https://example.org/x", tmp_path / "x.part", Event(), client)


def test_identity_failure_rolls_back_membership_and_removes_new_pdf(
    library,
    tmp_path,
    make_pdf,
    monkeypatch,
):
    folder = tmp_path / "papers"
    folder.mkdir()
    source = make_pdf(tmp_path / "source.pdf")
    store = ReferenceStore(library)

    def fail(*args, **kwargs):
        raise OSError("Cannot save DOI")

    monkeypatch.setattr(store, "link", fail)
    with pytest.raises(OSError, match="Cannot save DOI"):
        import_paper(reference(), folder, store, Event(), source=source)
    assert not list(folder.iterdir())
    assert not library.papers(str(folder))


def test_cancel_during_copy_removes_temporary_file(library, tmp_path, make_pdf, monkeypatch):
    from papercraft import paper_import

    folder = tmp_path / "papers"
    folder.mkdir()
    source = make_pdf(tmp_path / "source.pdf")
    cancel = Event()
    original = paper_import.copy_pdf

    def cancel_after_copy(incoming, outgoing, event):
        original(incoming, outgoing, event)
        cancel.set()

    monkeypatch.setattr(paper_import, "copy_pdf", cancel_after_copy)
    with pytest.raises(Cancelled):
        import_paper(reference(), folder, ReferenceStore(library), cancel, source=source)
    assert not list(folder.iterdir())
    assert not library.papers(str(folder))

from dataclasses import replace
from threading import Event

import pytest
from pypdf import PdfReader, PdfWriter

from papercraft.indexing import extract_abstract, extract_paper, index_folder
from papercraft.library import Library


def test_real_pdf_metadata_and_abstract(make_pdf, tmp_path):
    paper = extract_paper(make_pdf(tmp_path / "sample.pdf"))
    assert paper.title == "A test of contextual memory"
    assert paper.authors == "Maya Chen; Elias Weber"
    assert paper.pages == 3
    assert "compact memory" in paper.abstract
    assert "introduction must not" not in paper.abstract
    assert paper.status == "ready"
    assert paper.year == ""  # PDF creation date is not publication year.


@pytest.mark.parametrize(
    "heading", ["Abstract", "ABSTRACT", "Abstract—", "Abstract:", "0 Abstract"]
)
def test_abstract_heading_variants(heading):
    body = "A sufficiently long description of a research method and its results."
    assert extract_abstract(f"Title\n{heading}\n{body}\n1. Introduction\nOther text") == body


def test_abstract_hyphenation_and_keywords():
    text = (
        "Abstract\nA useful frame-\nwork for contextual retrieval "
        "and long document analysis.\nKeywords: AI"
    )
    assert "framework" in extract_abstract(text)
    assert "Keywords" not in extract_abstract(text)


def test_missing_abstract_is_not_invented(make_pdf, tmp_path):
    paper = extract_paper(make_pdf(tmp_path / "plain.pdf", abstract=False))
    assert paper.status == "no_abstract"
    assert paper.abstract == ""


def test_scanned_and_corrupt_pdfs(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    path = tmp_path / "scan.pdf"
    writer.write(path)
    assert extract_paper(path).status == "scanned"
    path.write_bytes(b"not a pdf")
    assert extract_paper(path).status == "error"


def test_encrypted_pdf(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "plain.pdf")
    writer = PdfWriter(clone_from=PdfReader(path))
    writer.encrypt("test-password")
    protected = tmp_path / "locked.pdf"
    writer.write(protected)
    paper = extract_paper(protected)
    assert paper.status == "locked"
    assert not paper.abstract


def test_recursive_pdf_only_incremental_and_user_state(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    first = make_pdf(root / "one.pdf")
    make_pdf(root / "sub" / "TWO.PDF")
    (root / "ignore.txt").write_text("not a paper")
    result = index_folder(library, root)
    assert result.total == result.updated == 2
    assert len(library.papers(str(root))) == 2
    library.set_reader_state(str(first), notes="Keep this", bookmarked=True, page=2)
    assert index_folder(library, root).updated == 0
    assert index_folder(library, root, force=True).updated == 2
    paper = library.get(str(first))
    assert (paper.notes, paper.bookmarked, paper.page) == ("Keep this", True, 2)
    make_pdf(first, title="A revised paper", pages=4)
    assert index_folder(library, root).updated == 1
    assert library.get(str(first)).title == "A revised paper"
    assert library.get(str(first)).notes == "Keep this"


def test_removal_only_changes_membership(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    path = make_pdf(root / "one.pdf")
    index_folder(library, root)
    library.set_reader_state(str(path), notes="Retain after reconnect")
    path.unlink()
    index_folder(library, root)
    assert library.papers(str(root)) == []
    assert library.get(str(path)).notes == "Retain after reconnect"
    make_pdf(path)
    index_folder(library, root)
    assert library.papers(str(root))[0].notes == "Retain after reconnect"


def test_cancel_and_missing_folder_keep_cached_library(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    path = make_pdf(root / "one.pdf")
    index_folder(library, root)
    path.unlink()
    cancel = Event()
    cancel.set()
    assert index_folder(library, root, cancel).cancelled
    assert len(library.papers(str(root))) == 1
    root.rmdir()
    with pytest.raises(FileNotFoundError):
        index_folder(library, root)
    assert len(library.papers(str(root))) == 1


def test_overlapping_roots_and_reopened_database(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    child = root / "sub"
    path = make_pdf(child / "one.pdf")
    index_folder(library, root)
    index_folder(library, child)
    reopened = Library(library.path)
    assert len(reopened.papers(str(root))) == len(reopened.papers(str(child))) == 1
    paper = reopened.get(str(path))
    reopened.upsert(str(root), replace(paper, title="A changed title"))
    assert reopened.papers(str(child))[0].title == "A changed title"


def test_state_columns_cannot_be_arbitrary(library):
    with pytest.raises(ValueError):
        library.set_reader_state("x", title="arbitrary")


def test_frontpage_title_and_column_order(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "1234.56789.pdf"
    canvas = Canvas(str(path))
    canvas.setTitle("")
    canvas.setFont("Times-Bold", 18)
    canvas.drawString(60, 750, "Context without a larger memory")
    canvas.setFont("Times-Roman", 10)
    canvas.drawString(60, 700, "Alex Researcher")
    canvas.drawString(60, 660, "Abstract")
    canvas.drawString(60, 640, "A compact memory can preserve useful information")
    canvas.drawString(60, 625, "while reducing the cost of retrieving earlier context.")
    canvas.drawString(60, 590, "1 Introduction")
    canvas.drawString(320, 640, "This neighboring column must not be interleaved.")
    canvas.drawString(320, 625, "It describes background material, not the abstract.")
    canvas.save()
    paper = extract_paper(path)
    assert paper.title == "Context without a larger memory"
    assert "earlier context" in paper.abstract
    assert "neighboring column" not in paper.abstract


def test_footer_is_not_part_of_abstract():
    text = (
        "Abstract\nA study of compact memory and reliable retrieval over long documents.\n"
        "∗Equal contribution.\nConference proceedings\n1 Introduction\nOther text"
    )
    abstract = extract_abstract(text)
    assert abstract.endswith("documents.")
    assert "contribution" not in abstract


def test_cancellation_mid_scan_retains_previous_membership(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    make_pdf(root / "one.pdf")
    removed = make_pdf(root / "two.pdf")
    index_folder(library, root)
    removed.unlink()
    make_pdf(root / "three.pdf")
    cancel = Event()
    result = index_folder(library, root, cancel, lambda *_: cancel.set())
    assert result.cancelled
    assert any(p.path == str(removed) for p in library.papers(str(root)))

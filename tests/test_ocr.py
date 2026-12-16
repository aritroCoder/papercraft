import os
from contextlib import closing
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader, PdfWriter

from papercraft import ocr
from papercraft.ai import ChatError, extract_context
from papercraft.library import Library


@pytest.fixture
def scanned_pdf(tmp_path, make_pdf):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    path = tmp_path / "papers" / "scan.pdf"
    path.parent.mkdir()
    with (
        ocr._pdf_lock,
        pdfium.PdfDocument(source) as document,
        closing(document[0]) as page,
        closing(page.render(scale=2.5)) as bitmap,
    ):
        with bitmap.to_pil().convert("RGB") as image:
            image.save(path, "PDF")
    assert not PdfReader(path).pages[0].extract_text()
    return path


def test_real_offline_ocr_cached_across_restarts(library, scanned_pdf, monkeypatch):
    # The shipped model must work without any model downloads or cloud calls.
    monkeypatch.setattr(
        "requests.Session.request", lambda *_a, **_k: pytest.fail("OCR attempted a network call")
    )
    result = ocr.prepare_text(library, str(scanned_pdf), "", Event())
    assert result.ocr_pages == 1
    assert "compact memory improves retrieval" in result.pages[0]
    passages, description = extract_context(
        str(scanned_pdf), "memory", "Whole paper", None, Event(), prepared=result
    )
    assert passages[0]["page"] == 1
    assert "compact memory" in passages[0]["text"]
    assert "local OCR" in description
    monkeypatch.setattr(ocr, "recognize", lambda *_: pytest.fail("Cached page was OCR'd twice"))
    reopened = ocr.prepare_text(Library(library.path), str(scanned_pdf), "", Event())
    assert reopened == result


def test_mixed_pdf_only_ocr_scanned_page(library, scanned_pdf, make_pdf, tmp_path, monkeypatch):
    native = make_pdf(tmp_path / "native.pdf", pages=1)
    mixed = tmp_path / "mixed.pdf"
    with PdfWriter() as writer:
        writer.append(native)
        writer.append(scanned_pdf)
        writer.write(mixed)
    calls = []
    monkeypatch.setattr(ocr, "recognize", lambda image: calls.append(image.size) or "Scanned page")
    result = ocr.prepare_text(library, str(mixed), "", Event())
    assert len(calls) == 1
    assert max(calls[0]) <= 2401
    assert result.ocr_pages == 1
    assert "compact memory" in result.pages[0]
    assert result.pages[1] == "Scanned page"


def test_replaced_pdf_invalidates_text(library, scanned_pdf, monkeypatch):
    monkeypatch.setattr(ocr, "recognize", lambda _: "Old document content")
    ocr.prepare_text(library, str(scanned_pdf), "", Event())
    stat = scanned_pdf.stat()
    os.utime(scanned_pdf, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    monkeypatch.setattr(ocr, "recognize", lambda _: "Replacement document content")
    result = ocr.prepare_text(library, str(scanned_pdf), "", Event())
    assert result.pages == ["Replacement document content"]
    with library.connect() as db:
        assert db.execute("SELECT text FROM paper_text").fetchone()[0] == result.pages[0]


def test_cancel_and_resume_completed_pages(library, scanned_pdf, tmp_path, monkeypatch):
    path = tmp_path / "two-scans.pdf"
    with PdfWriter() as writer:
        writer.append(scanned_pdf)
        writer.append(scanned_pdf)
        writer.write(path)
    calls, cancelled = [], Event()
    monkeypatch.setattr(ocr, "recognize", lambda _: calls.append(1) or "Recovered passage")

    def progress(message):
        if "page 2" in message:
            cancelled.set()

    with pytest.raises(ChatError, match="Cancelled"):
        ocr.prepare_text(library, str(path), "", cancelled, progress)
    assert len(calls) == 1
    result = ocr.prepare_text(library, str(path), "", Event())
    assert result.pages == ["Recovered passage"] * 2
    assert len(calls) == 2


def test_encrypted_text_not_cached(library, scanned_pdf, tmp_path, monkeypatch):
    path = tmp_path / "locked.pdf"
    with PdfWriter() as writer:
        writer.append(scanned_pdf)
        writer.encrypt("secret", algorithm="AES-256")
        writer.write(path)
    with pytest.raises(ChatError, match="unlock"):
        ocr.prepare_text(library, str(path), "", Event())
    monkeypatch.setattr(ocr, "recognize", lambda _: "Private scanned content")
    result = ocr.prepare_text(library, str(path), "secret", Event())
    assert result.pages == ["Private scanned content"]
    with library.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_text").fetchone()[0] == 0


def test_empty_scan_reports_ocr_attempt(library, tmp_path, monkeypatch):
    path = tmp_path / "blank.pdf"
    with PdfWriter() as writer:
        writer.add_blank_page(width=595, height=842)
        writer.write(path)
    monkeypatch.setattr(ocr, "recognize", lambda _: "")
    result = ocr.prepare_text(library, str(path), "", Event())
    with pytest.raises(ChatError, match="even after local OCR"):
        extract_context(str(path), "Explain", "Whole paper", None, Event(), prepared=result)


def test_two_column_reading_order():
    boxes = [[[0, 0], [100, 0], [100, 5], [0, 5]]]
    texts = ["Heading"]
    for n in range(3):
        for x, text in [(0, f"Left {n}"), (60, f"Right {n}")]:
            boxes.append(
                [[x, 10 + n * 10], [x + 40, 10 + n * 10], [x + 40, 15 + n * 10], [x, 15 + n * 10]]
            )
            texts.append(text)
    assert ocr.reading_order(boxes, texts, 100).splitlines() == [
        "Heading",
        "Left 0",
        "Left 1",
        "Left 2",
        "Right 0",
        "Right 1",
        "Right 2",
    ]


def test_preparation_preserves_large_cached_pages_and_all_document_pages(library, tmp_path):
    path = str(tmp_path / "long.pdf")
    with PdfWriter() as writer:
        for _ in range(2001):
            writer.add_blank_page(width=100, height=100)
        writer.write(path)
    large_text = "evidence " * 230_000
    stamp = ocr.fingerprint(path)
    with library.connect() as db:
        db.executemany(
            "INSERT INTO paper_text VALUES (?,?,?,?,?)",
            [
                (path, stamp, i, large_text if i == 0 else "Last page evidence", 0)
                for i in range(2001)
            ],
        )
    result = ocr.prepare_text(library, path, "", Event())
    assert len(result.pages) == 2001
    assert result.pages[0] == large_text
    assert result.pages[-1] == "Last page evidence"
    assert not result.limited

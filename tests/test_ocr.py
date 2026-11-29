import os
from contextlib import closing
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader, PdfWriter
from PySide6.QtCore import QSettings

from papercraft import ocr
from papercraft.ai import ChatError, ChatStore, Connection, extract_context
from papercraft.indexing import index_folder
from papercraft.library import Library
from papercraft.window import MainWindow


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


def open_window(qtbot, library, path, tmp_path):
    index_folder(library, path.parent)
    store = ChatStore(library)
    store.save_connection(Connection(name="Test", model="test.model"))
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(path.parent))
    window = MainWindow(library, settings, auto_index=False, chat_store=store)
    qtbot.addWidget(window)
    window.show()
    return window


def test_chat_waits_for_background_ocr(qtbot, library, scanned_pdf, tmp_path, monkeypatch):
    started, release = Event(), Event()
    captured = []

    def recognize(_image):
        started.set()
        assert release.wait(10)
        return "Recovered research evidence about memory and retrieval."

    monkeypatch.setattr(ocr, "recognize", recognize)
    from papercraft.paper_tools import paper_id

    def converse(_connection, _secrets, _operation, body, **_):
        import copy

        captured.append(copy.deepcopy(body))
        if len(captured) == 1:
            content = [
                {
                    "toolUse": {
                        "toolUseId": "read1",
                        "name": "read_paper",
                        "input": {"paper_id": paper_id(str(scanned_pdf)), "page": 1},
                    }
                }
            ]
        else:
            content = [{"text": "Answer from the recovered evidence."}]
        return {"output": {"message": {"role": "assistant", "content": content}}}

    monkeypatch.setattr("papercraft.paper_tools.aws_call", converse)
    window = open_window(qtbot, library, scanned_pdf, tmp_path)
    try:
        qtbot.waitUntil(started.is_set)
        window.read_paper()
        window.chat.composer.setPlainText("Explain this paper")
        window.chat.send()
        assert window.chat.job is not None
        qtbot.waitUntil(lambda: len(captured) == 1)
        qtbot.waitUntil(lambda: "scanned" in window.reader.ocr_status.text())
        release.set()
        qtbot.waitUntil(lambda: window.chat.job is None)
        result = captured[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
        assert result["text"] == "Recovered research evidence about memory and retrieval."
        assert window.chat_store.turns(window.chat.conversation)[0]["sources"][0]["pages"] == [1]
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)
        qtbot.waitUntil(lambda: window.chat.job is None)


@pytest.mark.parametrize("action", ["switch", "close"])
def test_switch_or_close_cancels_ocr(
    qtbot, library, scanned_pdf, tmp_path, make_pdf, monkeypatch, action
):
    make_pdf(scanned_pdf.parent / "z.pdf", title="Z native paper", pages=1)
    started, release = Event(), Event()

    def recognize(_image):
        started.set()
        assert release.wait(10)
        return "Cancelled content must not reach the new paper."

    monkeypatch.setattr(ocr, "recognize", recognize)
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_: ("", {}))
    window = open_window(qtbot, library, scanned_pdf, tmp_path)
    try:
        qtbot.waitUntil(started.is_set)
        task = window.chat.text_preparation.current
        window.chat.composer.setPlainText("Keep my draft")
        if action == "switch":
            window.paper_list.setCurrentRow(3)
        else:
            window.chat.send()
            window.close()
            assert window.isVisible()  # Closing waits for the current OCR page.
        assert task.cancelled.is_set()
        release.set()
        qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)
        if action == "switch":
            assert window.current.path.endswith("z.pdf")
            assert window.chat.composer.toPlainText() == "Keep my draft"
            assert "Cancelled" not in window.chat.status.text()
        else:
            qtbot.waitUntil(lambda: not window.isVisible())
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)
        qtbot.waitUntil(lambda: window.chat.job is None)


def test_unlock_restarts_preparation(qtbot, library, scanned_pdf, tmp_path, monkeypatch):
    original = scanned_pdf.read_bytes()
    from io import BytesIO

    with PdfWriter() as writer:
        writer.append(BytesIO(original))
        writer.encrypt("secret", algorithm="AES-256")
        writer.write(scanned_pdf)
    monkeypatch.setattr(ocr, "recognize", lambda _: "Unlocked scanned research evidence")
    monkeypatch.setattr("papercraft.reader.QInputDialog.getText", lambda *_: ("secret", True))
    window = open_window(qtbot, library, scanned_pdf, tmp_path)
    qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)
    assert "unlock" in window.chat.text_preparation.current.error
    window.read_paper()
    qtbot.waitUntil(lambda: not window.chat.text_preparation.workers)
    task = window.chat.text_preparation.current
    assert not task.error
    assert task.result.pages == ["Unlocked scanned research evidence"]
    assert task.password == ""
    with library.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_text").fetchone()[0] == 0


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

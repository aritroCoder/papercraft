"""Offline, bounded PDF text preparation with a small CPU OCR model.

Only the worker touches PDFium and the OCR engine. Page text is cached locally;
PDF files are never modified. Encrypted documents are kept in memory only.
"""

import logging
import os
import re
import sys
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from papercraft.ai import ChatError

MAX_CHARACTERS = 2_000_000
MAX_PAGES = 2000
CACHE_VERSION = "rapidocr-3.10-v6-small-1"
_pdf_lock = Lock()  # PDFium requires serialization, even across separate documents.
_engine = None


def fingerprint(path):
    stat = Path(path).stat()
    return f"{CACHE_VERSION}:{stat.st_size}:{stat.st_mtime_ns}"


def check_cancelled(cancelled):
    if cancelled.is_set():
        raise ChatError("Cancelled")


def open_pdf_source(path):
    """Allow moving/deleting a paper during background reads on Windows too."""
    if sys.platform != "win32":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING.
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(handle)
        raise
    try:
        return os.fdopen(descriptor, "rb")
    except Exception:
        os.close(descriptor)
        raise


def usable_text(text):
    clean = re.sub(r"\(cid:\d+\)", "", text)
    alphanumeric = sum(c.isalnum() for c in clean)
    return alphanumeric >= 80 and clean.count("\ufffd") < alphanumeric / 10


def recognize(image):
    """Use explicitly bundled model paths: never download models at runtime."""
    global _engine
    if _engine is None:
        import rapidocr

        models = Path(rapidocr.__file__).parent / "models"
        paths = {
            "Det.model_path": models / "PP-OCRv6_det_small.onnx",
            "Cls.model_path": models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
            "Rec.model_path": models / "PP-OCRv6_rec_small.onnx",
        }
        if not all(path.is_file() for path in paths.values()):
            raise ChatError("The local OCR models are missing. Reinstall Papercraft and retry.")
        _engine = rapidocr.RapidOCR(
            params={
                **{key: str(path) for key, path in paths.items()},
                "Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )
    output = _engine(image)
    if not output.txts:
        return ""
    return reading_order(output.boxes, output.txts, image.width)


def reading_order(boxes, texts, width):
    """Keep common two-column papers in column order, around full-width headings."""
    lines = sorted(
        [
            (min(p[1] for p in b), min(p[0] for p in b), max(p[0] for p in b), t)
            for b, t in zip(boxes, texts, strict=True)
        ],
        key=lambda item: (item[0], item[1]),
    )
    middle = width / 2
    result, band = [], []

    def flush():
        left = [line for line in band if line[2] < middle]
        right = [line for line in band if line[1] > middle]
        ordered = left + right if len(left) >= 3 and len(right) >= 3 else band
        result.extend(line[3] for line in ordered)
        band.clear()

    for line in lines:
        if line[1] <= middle <= line[2]:
            flush()
            result.append(line[3])
        else:
            band.append(line)
    flush()
    return "\n".join(result)


@dataclass
class PaperText:
    pages: list[str]
    ocr_pages: int = 0
    limited: bool = False


def prepare_text(library, path, password, cancelled, progress=lambda _message: None):
    """Extract existing text and OCR sparse pages, resuming cached pages on reopen."""
    import pypdfium2 as pdfium

    stamp = fingerprint(path)
    while not _pdf_lock.acquire(timeout=0.1):
        check_cancelled(cancelled)
    source = None
    try:
        check_cancelled(cancelled)
        source = open_pdf_source(path)
        try:
            document = pdfium.PdfDocument(source, password=password or None)
        except pdfium.PdfiumError as error:
            if error.err_code == pdfium.raw.FPDF_ERR_PASSWORD:
                raise ChatError("Open and unlock this PDF before asking about it.") from None
            raise ChatError("This PDF could not be opened for text recognition.") from None
        with document:
            encrypted = pdfium.raw.FPDF_GetSecurityHandlerRevision(document) != -1
            cached = {}
            with library.connect() as db:
                # A replaced file must not inherit the previous document's text.
                db.execute("DELETE FROM paper_text WHERE path=? AND fingerprint<>?", (path, stamp))
                if encrypted:
                    db.execute("DELETE FROM paper_text WHERE path=?", (path,))
                else:
                    cached = {
                        row["page"]: row
                        for row in db.execute(
                            "SELECT * FROM paper_text WHERE path=? AND fingerprint=?", (path, stamp)
                        )
                    }
            pages, total, ocr_pages = [], 0, 0
            limited = len(document) > MAX_PAGES
            for number in range(min(len(document), MAX_PAGES)):
                check_cancelled(cancelled)
                remaining = MAX_CHARACTERS - total
                if number in cached:
                    text, used_ocr = cached[number]["text"], cached[number]["ocr"]
                else:
                    progress(f"Preparing paper text · page {number + 1} of {len(document)}")
                    with closing(document[number]) as page:
                        with closing(page.get_textpage()) as text_page:
                            text = text_page.get_text_range(
                                0, min(text_page.count_chars(), MAX_CHARACTERS)
                            ).strip()
                        used_ocr = False
                        if not usable_text(text):
                            check_cancelled(cancelled)
                            progress(f"Reading scanned text · page {number + 1} of {len(document)}")
                            width, height = page.get_size()
                            scale = min(200 / 72, 2400 / max(width, height))
                            with closing(page.render(scale=scale)) as bitmap:
                                image = bitmap.to_pil()
                                try:
                                    recovered = recognize(image)
                                finally:
                                    image.close()
                            check_cancelled(cancelled)
                            if len(recovered.strip()) > len(text.strip()):
                                text, used_ocr = recovered, True
                    if fingerprint(path) != stamp:
                        raise ChatError("This PDF changed during text recognition. Reopen it.")
                    text = text[:MAX_CHARACTERS]
                    if not encrypted:
                        with library.connect() as db:
                            db.execute(
                                "INSERT OR REPLACE INTO paper_text VALUES (?,?,?,?,?)",
                                (path, stamp, number, text, int(used_ocr)),
                            )
                ocr_pages += int(used_ocr)
                pages.append(text[:remaining])
                total += len(pages[-1])
                if len(text) > remaining or total >= MAX_CHARACTERS:
                    limited = True
                    break
            check_cancelled(cancelled)
            if fingerprint(path) != stamp:
                raise ChatError("This PDF changed during text recognition. Reopen it.")
            return PaperText(pages, ocr_pages, limited)
    finally:
        if source is not None:
            source.close()
        _pdf_lock.release()


@dataclass
class TextTask:
    path: str
    stamp: str
    password: str = field(repr=False)
    cancelled: Event = field(default_factory=Event)
    done: Event = field(default_factory=Event)
    result: PaperText | None = None
    error: str = ""
    message: str = "Preparing paper text…"

    def wait(self, cancelled):
        while not self.done.wait(0.1):
            check_cancelled(cancelled)
        check_cancelled(cancelled)
        check_cancelled(self.cancelled)
        if self.error:
            raise ChatError(self.error)
        if fingerprint(self.path) != self.stamp:
            raise ChatError("This PDF changed. Reopen it before sending your question.")
        return self.result


class TextSignals(QObject):
    progress = Signal(object, str)
    finished = Signal(object)


class TextWorker(QRunnable):
    def __init__(self, library, task):
        super().__init__()
        self.library, self.task = library, task
        self.signals = TextSignals()

    def run(self):
        task = self.task
        try:
            task.result = prepare_text(
                self.library,
                task.path,
                task.password,
                task.cancelled,
                lambda message: self.signals.progress.emit(task, message),
            )
        except ChatError as error:
            task.error = str(error)
        except Exception:
            logging.getLogger(__name__).exception("Local PDF text preparation failed")
            task.error = "Local text recognition failed. Reopen the paper to retry."
        finally:
            task.password = ""
            task.done.set()
            self.signals.finished.emit(task)


class TextPreparation(QObject):
    updated = Signal(str, str)
    idle = Signal()

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library = library
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.current = None
        self.workers = []

    def open(self, path, password=""):
        stamp = fingerprint(path)
        task = self.current
        if (
            task
            and task.path == path
            and task.stamp == stamp
            and not task.cancelled.is_set()
            and not task.error
            and (task.done.is_set() or task.password == password)
        ):
            return task
        self.cancel()
        task = self.current = TextTask(path, stamp, password)
        worker = TextWorker(self.library, task)
        worker.signals.progress.connect(self.progress)
        worker.signals.finished.connect(self.finished)
        self.workers.append(worker)
        self.updated.emit(path, task.message)
        self.pool.start(worker)
        return task

    def cancel(self):
        for worker in self.workers:
            worker.task.cancelled.set()
        self.current = None

    def progress(self, task, message):
        if task is self.current and not task.cancelled.is_set():
            task.message = message
            self.updated.emit(task.path, message)

    def finished(self, task):
        self.workers = [worker for worker in self.workers if worker.task is not task]
        if task is self.current and not task.cancelled.is_set():
            if task.error:
                task.message = task.error
            elif task.result.ocr_pages:
                task.message = f"Text ready · {task.result.ocr_pages} pages read with local OCR"
            else:
                task.message = ""
            self.updated.emit(task.path, task.message)
        if not self.workers:
            self.idle.emit()

"""Native PDF/abstract preview with cancellable background PDF discovery and download."""

from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from papercraft.preview_pdf import prepare_preview
from papercraft.reader import Reader
from papercraft.references import Cancelled, DiscoveryError
from papercraft.rich_text import ChatText


class PreviewSignals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class PreviewTask(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.cancel = Event()
        self.signals = PreviewSignals()

    def run(self):
        try:
            result = self.function(self.cancel, self.signals.progress.emit)
            self.signals.finished.emit(result, "")
        except Cancelled:
            self.signals.finished.emit(None, "PDF download cancelled.")
        except (DiscoveryError, OSError) as error:
            self.signals.finished.emit(None, str(error))
        except Exception:
            self.signals.finished.emit(None, "The PDF could not be loaded. Choose a local copy.")


def shelf_menu(button, choose):
    """Ask whether an added paper becomes a Seed or a Survey paper."""
    menu = QMenu(button)
    menu.addAction("Seed — map its references and citations", lambda: choose(True))
    menu.addAction("Survey — keep it for your literature review", lambda: choose(False))
    button.setMenu(menu)
    return menu


class PaperPreview(QDialog):
    add_requested = Signal(str, bool)

    def __init__(self, paper, store, theme, parent=None, *, loader=None, can_add=True):
        super().__init__(parent)
        self.paper, self.store = paper, store
        self.loader = loader or prepare_preview
        self.path = ""
        self.job = None
        self.closing = False
        self.started = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.setWindowTitle("Paper preview · " + paper.title)
        self.resize(1000, 800)
        self.setMinimumSize(680, 500)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("paperPreviewTabs")
        self.pdf_page = QWidget()
        pdf_layout = QVBoxLayout(self.pdf_page)
        pdf_layout.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel("Finding an available PDF…", objectName="exploreMuted")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        pdf_layout.addWidget(self.status)
        options = QHBoxLayout()
        self.choose = QPushButton("Choose local PDF…")
        self.choose.clicked.connect(self.choose_local)
        options.addWidget(self.choose)
        self.open_page = QPushButton("Open paper page")
        self.page_url = paper.landing_url or (
            "https://doi.org/" + paper.doi
            if paper.doi
            else "https://openalex.org/" + paper.openalex_id
            if paper.openalex_id
            else ""
        )
        self.open_page.setEnabled(bool(self.page_url))
        self.open_page.clicked.connect(self.open_paper_page)
        options.addWidget(self.open_page)
        self.retry = QPushButton("Retry PDF")
        self.retry.clicked.connect(self.fetch_pdf)
        self.retry.hide()
        options.addWidget(self.retry)
        options.addStretch()
        self.cancel_button = QPushButton("Cancel download")
        self.cancel_button.clicked.connect(self.cancel_download)
        self.cancel_button.hide()
        options.addWidget(self.cancel_button)
        pdf_layout.addLayout(options)
        self.reader = Reader(self, read_only=True)
        self.reader.set_theme(theme)
        self.reader.back_button.setText("Abstract")
        self.reader.back.connect(lambda: self.tabs.setCurrentIndex(1))
        self.reader.hide()
        pdf_layout.addWidget(self.reader, 1)
        self.tabs.addTab(self.pdf_page, "PDF")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        details = QVBoxLayout(body)
        title = QLabel(paper.title, objectName="explorePaperTitle")
        title.setWordWrap(True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        details.addWidget(title)
        metadata = QLabel(
            " · ".join(filter(None, [paper.authors, paper.year, paper.venue, paper.doi]))
        )
        metadata.setWordWrap(True)
        metadata.setTextFormat(Qt.TextFormat.PlainText)
        details.addWidget(metadata)
        abstract = ChatText()
        abstract.setAccessibleName("Paper abstract")
        abstract.setText(paper.abstract or "No abstract available from the metadata sources.")
        details.addWidget(abstract)
        details.addStretch()
        scroll.setWidget(body)
        self.tabs.addTab(scroll, "Abstract and details")
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.add = QPushButton("Add", objectName="primary")
        self.add.setEnabled(can_add)
        shelf_menu(self.add, self.add_paper)
        row.addWidget(self.add)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        layout.addLayout(row)
        self.can_add = can_add

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            QTimer.singleShot(0, self, self.fetch_pdf)

    def fetch_pdf(self):
        if self.job or self.path or not self.isVisible():
            return
        self.closing = False
        self.status.setText("Finding an available PDF…")
        self.retry.hide()
        self.choose.setEnabled(False)
        self.add.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.job = PreviewTask(
            lambda cancel, progress: self.loader(self.paper, self.store, cancel, progress)
        )
        self.job.signals.progress.connect(self.status.setText)
        self.job.signals.finished.connect(self.pdf_finished)
        self.pool.start(self.job)

    def pdf_finished(self, path, error):
        self.job = None
        self.cancel_button.hide()
        self.choose.setEnabled(True)
        self.add.setEnabled(self.can_add)
        if self.closing:
            self.reject()
            return
        if error:
            self.status.setText(error)
            self.retry.show()
        elif path:
            self.open_pdf(path)

    def open_pdf(self, path):
        if self.reader.open(str(path)):
            self.path = str(path)
            self.status.setText("PDF preview · use Add to keep it in your library.")
            self.reader.show()
            self.tabs.setCurrentIndex(0)
            self.retry.hide()

    def choose_local(self):
        if self.job:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a PDF to preview", "", "PDF documents (*.pdf)"
        )
        if path:
            self.open_pdf(Path(path))

    def cancel_download(self):
        if self.job:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Stopping PDF download…")

    def open_paper_page(self):
        url = QUrl(self.page_url)
        if url.scheme() in {"https", "http"} and url.host():
            QDesktopServices.openUrl(url)

    def add_paper(self, seed):
        if self.job:
            return
        path = self.path
        self.reader.close_document(force=True)
        self.accept()
        self.add_requested.emit(path, seed)

    def reject(self):
        if self.job:
            self.closing = True
            self.cancel_download()
            return
        self.reader.close_document(force=True)
        super().reject()

    def closeEvent(self, event):
        if self.job:
            self.closing = True
            self.cancel_download()
            event.ignore()
        else:
            self.reader.close_document(force=True)
            super().closeEvent(event)

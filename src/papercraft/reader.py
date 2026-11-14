"""Native PDF viewer with document search, navigation, zoom, and password handling."""

from PySide6.QtCore import QMargins, QPointF, QSize, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from papercraft.icons import icon
from papercraft.pdf_selection import SelectablePdfView
from papercraft.widgets import ComboBox as QComboBox
from papercraft.widgets import SpinBox as QSpinBox


class Reader(QWidget):
    quote_selected = Signal(str, int)
    back = Signal()
    page_changed = Signal(str, int)
    opened = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self.start_page = 0
        self.document = QPdfDocument(self)
        self.view = SelectablePdfView(self)
        self.view.add_to_chat.connect(self.quote_selected)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setDocumentMargins(QMargins(24, 24, 24, 24))
        self.view.setPageSpacing(20)
        self.view.setDocument(self.document)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.search_model = QPdfSearchModel(self)
        self.search_model.setDocument(self.document)
        self.view.setSearchModel(self.search_model)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QFrame(objectName="readerbar")
        row = QHBoxLayout(bar)
        bar.setFixedHeight(48)
        row.setContentsMargins(16, 5, 16, 5)
        row.setSpacing(7)
        self.back_button = QPushButton("Abstract", objectName="quietButton")
        self.back_button.clicked.connect(self.back)
        row.addWidget(self.back_button)
        row.addStretch()
        self.previous = QPushButton(objectName="iconButton")
        self.previous.setAccessibleName("Previous page")
        self.previous.setFixedWidth(36)
        self.previous.clicked.connect(lambda: self.jump(self.page.value() - 2))
        row.addWidget(self.previous)
        self.page = QSpinBox()
        self.page.setFixedWidth(58)
        self.page.setRange(1, 1)
        self.page.setKeyboardTracking(False)
        self.page.setAccessibleName("Page number")
        self.page.valueChanged.connect(lambda n: self.jump(n - 1))
        row.addWidget(self.page)
        self.total = QLabel("/ 0")
        row.addWidget(self.total)
        self.next = QPushButton(objectName="iconButton")
        self.next.setAccessibleName("Next page")
        self.next.setFixedWidth(36)
        self.next.clicked.connect(lambda: self.jump(self.page.value()))
        row.addWidget(self.next)
        row.addStretch()
        self.zoom = QComboBox()
        self.zoom.setFixedWidth(124)
        self.zoom.setAccessibleName("PDF zoom")
        self.zoom.addItems(["Fit width", "Fit page", "75%", "100%", "125%", "150%", "200%"])
        self.zoom.currentTextChanged.connect(self.set_zoom)
        row.addWidget(self.zoom)
        self.search_button = QPushButton(objectName="iconButton")
        self.search_button.setFixedSize(30, 30)
        self.search_button.setCheckable(True)
        self.search_button.setAccessibleName("Find in paper")
        self.search_button.setToolTip("Find in paper · Ctrl+F")
        row.addWidget(self.search_button)
        layout.addWidget(bar)
        self.ocr_status = QLabel("")
        self.ocr_status.setProperty("muted", True)
        self.ocr_status.setContentsMargins(16, 4, 16, 4)
        self.ocr_status.setWordWrap(True)
        self.ocr_status.hide()
        layout.addWidget(self.ocr_status)
        self.search_panel = QFrame(objectName="readerbar")
        search_row = QHBoxLayout(self.search_panel)
        self.search_button.toggled.connect(self.search_panel.setVisible)
        self.search_panel.hide()
        search_row.setContentsMargins(20, 10, 20, 10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find in this paper…")
        self.search.setAccessibleName("Find text in PDF")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.search_model.setSearchString)
        self.search.returnPressed.connect(self.next_match)
        search_row.addWidget(self.search, 1)
        self.matches = QLabel("")
        search_row.addWidget(self.matches)
        self.find_next = QPushButton("Next match")
        self.find_next.setEnabled(False)
        self.find_next.clicked.connect(self.next_match)
        search_row.addWidget(self.find_next)
        self.add_quote = QPushButton("Add to chat")
        self.add_quote.setToolTip("Select text on a PDF page, then add it to your question")
        self.add_quote.setEnabled(False)
        self.view.selection_changed.connect(
            lambda text, _page: self.add_quote.setEnabled(bool(text))
        )
        self.add_quote.clicked.connect(self.view.attach_selection)
        row.addWidget(self.add_quote)
        layout.addWidget(self.search_panel)
        layout.addWidget(self.view, 1)
        self.document.statusChanged.connect(self.document_status)
        self.view.pageNavigator().currentPageChanged.connect(self.current_page_changed)
        self.search_model.countChanged.connect(self.search_count_changed)

    def set_theme(self, theme):
        palette = self.view.palette()
        for role in (QPalette.ColorRole.Dark, QPalette.ColorRole.Window, QPalette.ColorRole.Base):
            palette.setColor(role, QColor(theme.background))
        self.view.setPalette(palette)
        for button, name in (
            (self.previous, "left"),
            (self.next, "right"),
            (self.search_button, "search"),
            (self.back_button, "left"),
        ):
            button.setIcon(icon(name, theme.muted))
            button.setIconSize(QSize(14, 14))

    def focus_search(self):
        self.search_button.setChecked(True)
        self.search.setFocus()

    def open(self, path: str, page: int = 0):
        self.close_document()
        self.path = path
        self.start_page = page
        self.zoom.setCurrentIndex(0)
        self.search.clear()
        self.document.setPassword("")
        error = self.document.load(path)
        while error == QPdfDocument.Error.IncorrectPassword:
            password, accepted = QInputDialog.getText(
                self,
                "Unlock paper",
                "PDF password (not stored):",
                QLineEdit.EchoMode.Password,
            )
            if not accepted:
                self.close_document()
                self.back.emit()
                return
            self.document.close()
            self.document.setPassword(password)
            error = self.document.load(path)

    def close_document(self):
        self.ocr_status.clear()
        self.ocr_status.hide()
        self.view.clear_selection()
        self.path = ""
        self.document.close()
        self.document.setPassword("")

    def document_status(self, status):
        ready = status == QPdfDocument.Status.Ready
        self.view.setEnabled(ready)
        self.page.setEnabled(ready)
        self.previous.setEnabled(ready)
        self.next.setEnabled(ready)
        if ready:
            count = self.document.pageCount()
            self.page.setMaximum(max(1, count))
            self.total.setText(f"/ {count}")
            self.jump(min(self.start_page, max(0, count - 1)))
            self.opened.emit()
        elif status == QPdfDocument.Status.Error:
            if self.document.error() == QPdfDocument.Error.IncorrectPassword:
                return  # open() owns the password retry/cancel flow.
            QMessageBox.warning(
                self,
                "Cannot open PDF",
                "This file could not be opened. It may have moved or be damaged.",
            )
            self.back.emit()

    def jump(self, page: int):
        if self.document.status() == QPdfDocument.Status.Ready:
            page = max(0, min(page, self.document.pageCount() - 1))
            self.view.pageNavigator().jump(page, QPointF(), self.view.zoomFactor())

    def current_page_changed(self, page: int):
        self.page.blockSignals(True)
        self.page.setValue(page + 1)
        self.page.blockSignals(False)
        self.previous.setEnabled(page > 0)
        self.next.setEnabled(page < self.document.pageCount() - 1)
        if self.path and self.document.status() == QPdfDocument.Status.Ready:
            self.page_changed.emit(self.path, page)

    def set_zoom(self, value: str):
        if value == "Fit width":
            self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        elif value == "Fit page":
            self.view.setZoomMode(QPdfView.ZoomMode.FitInView)
        else:
            self.view.setZoomMode(QPdfView.ZoomMode.Custom)
            self.view.setZoomFactor(int(value.rstrip("%")) / 100)

    def search_count_changed(self):
        count = self.search_model.count()
        self.matches.setText(f"{count} matches" if self.search.text() else "")
        self.find_next.setEnabled(count > 0)

    def next_match(self):
        count = self.search_model.count()
        if not count:
            return
        index = (self.view.currentSearchResultIndex() + 1) % count
        result = self.search_model.resultAtIndex(index)
        self.view.setCurrentSearchResultIndex(index)
        self.view.pageNavigator().jump(result.page(), result.location(), self.view.zoomFactor())

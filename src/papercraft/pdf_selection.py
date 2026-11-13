"""Text selection over Qt's native PDF renderer, in PDF point coordinates."""

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QTransform
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QApplication, QMenu


class SelectablePdfView(QPdfView):
    selection_changed = Signal(str, int)
    add_to_chat = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selection = None
        self.selection_page = -1
        self.anchor = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self._layout_key = None
        self._layout = {}
        self._text_bounds = {}

    def clear_selection(self):
        self._text_bounds.clear()
        self.selection = None
        self.selection_page = -1
        self.anchor = None
        self.selection_changed.emit("", 0)
        self.viewport().update()

    def page_layout(self):
        """Mirror QPdfView's public margin/spacing/zoom layout; coordinates are logical pixels.

        Qt rounds each scaled page to QSize, centers it in the widest page/viewport and
        stacks it vertically. Keep point-to-pixel scale separate from the rounded extent.
        """
        doc = self.document()
        if not doc or doc.status() != QPdfDocument.Status.Ready:
            return {}
        margins = self.documentMargins()
        viewport = self.viewport().size()
        dpi = QApplication.primaryScreen().logicalDotsPerInch() / 72
        key = (
            id(doc),
            doc.pageCount(),
            tuple(
                (doc.pagePointSize(i).width(), doc.pagePointSize(i).height())
                for i in range(doc.pageCount())
            ),
            viewport.width(),
            viewport.height(),
            self.zoomMode(),
            self.zoomFactor(),
            margins.left(),
            margins.right(),
            margins.top(),
            margins.bottom(),
            self.pageSpacing(),
            self.pageMode(),
            self.pageNavigator().currentPage(),
            dpi,
        )
        if key == self._layout_key:
            return self._layout
        pages = (
            range(doc.pageCount())
            if self.pageMode() == QPdfView.PageMode.MultiPage
            else [self.pageNavigator().currentPage()]
        )
        sizes = {}
        for page in pages:
            points = doc.pagePointSize(page)
            scale = self.zoomFactor()
            if self.zoomMode() == QPdfView.ZoomMode.Custom:
                size = QSizeF(points * dpi * scale).toSize()
            else:
                size = QSizeF(points * dpi).toSize()
                if self.zoomMode() == QPdfView.ZoomMode.FitToWidth:
                    scale = (viewport.width() - margins.left() - margins.right()) / size.width()
                    size = QSizeF(QSizeF(size) * scale).toSize()
                else:
                    fit = size.scaled(
                        QSize(
                            viewport.width() - margins.left() - margins.right(),
                            viewport.height() - self.pageSpacing(),
                        ),
                        Qt.AspectRatioMode.KeepAspectRatio,
                    )
                    scale = fit.width() / size.width()
                    size = fit
            sizes[page] = (size, dpi * scale)
        width = max(size.width() for size, _ in sizes.values()) + margins.left() + margins.right()
        y = margins.top()
        result = {}
        for page, (size, scale) in sizes.items():
            x = (max(width, viewport.width()) - size.width()) // 2
            result[page] = (QRectF(x, y, size.width(), size.height()), scale)
            y += size.height() + self.pageSpacing()
        self._layout_key, self._layout = key, result
        return result

    def viewport_page(self, page):
        geometry = self.page_layout().get(page)
        if not geometry:
            return None
        rect, scale = geometry
        return rect.translated(
            -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        ), scale

    def locate(self, position):
        for page in self.page_layout():
            rect, scale = self.viewport_page(page)
            if rect.contains(position):
                return page, (position - rect.topLeft()) / scale
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clear_selection()
            point = self.locate(event.position())
            if point:
                self.selection_page, self.anchor = point
            self.setFocus()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.anchor is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.select_to(event.position())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.anchor is not None:
            self.select_to(event.position())
            self.anchor = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def select_to(self, position):
        geometry = self.viewport_page(self.selection_page)
        if not geometry:
            return
        rect, scale = geometry
        point = (position - rect.topLeft()) / scale
        size = self.document().pagePointSize(self.selection_page)
        point = QPointF(max(0, min(point.x(), size.width())), max(0, min(point.y(), size.height())))
        self.selection = self.document().getSelection(
            self.selection_page, self.snap_to_text(self.anchor), self.snap_to_text(point)
        )
        self.selection_changed.emit(self.selected_text(), self.selection_page + 1)
        self.viewport().update()

    def snap_to_text(self, point):
        # PDFium only hits characters within a small tolerance. Snap a drag into the
        # nearest line when it ends in the margin or in the gap between lines.
        if self.selection_page not in self._text_bounds:
            self._text_bounds[self.selection_page] = [
                polygon.boundingRect()
                for polygon in self.document().getAllText(self.selection_page).bounds()
            ]
        rectangles = self._text_bounds[self.selection_page]
        if not rectangles:
            return point

        def nearest(rect):
            return QPointF(
                max(rect.left(), min(point.x(), rect.right())),
                max(rect.top(), min(point.y(), rect.bottom())),
            )

        rect = min(rectangles, key=lambda r: (nearest(r) - point).manhattanLength())
        return nearest(rect)

    def selected_text(self):
        return self.selection.text() if self.selection and self.selection.isValid() else ""

    def attach_selection(self):
        if self.selected_text():
            self.add_to_chat.emit(self.selected_text(), self.selection_page + 1)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        copy = menu.addAction("Copy")
        copy.setEnabled(bool(self.selected_text()))
        copy.triggered.connect(lambda: QApplication.clipboard().setText(self.selected_text()))
        add = menu.addAction("Add to chat")
        add.setEnabled(bool(self.selected_text()))
        add.triggered.connect(self.attach_selection)
        menu.exec(event.globalPos())

    def event(self, event):
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and event.key() == Qt.Key.Key_Escape
            and self.selected_text()
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) and self.selected_text():
            QApplication.clipboard().setText(self.selected_text())
            event.accept()
        elif event.matches(QKeySequence.StandardKey.SelectAll):
            self.selection_page = self.pageNavigator().currentPage()
            self.selection = self.document().getAllText(self.selection_page)
            self.selection_changed.emit(self.selected_text(), self.selection_page + 1)
            self.viewport().update()
        elif event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.selected_text():
            return
        geometry = self.viewport_page(self.selection_page)
        if not geometry:
            return
        rect, scale = geometry
        painter = QPainter(self.viewport())
        color = QColor(self.palette().highlight().color())
        color.setAlpha(75)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        transform = QTransform().translate(rect.x(), rect.y()).scale(scale, scale)
        for polygon in self.selection.bounds():
            painter.drawPolygon(transform.map(polygon))
        painter.end()

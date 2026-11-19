"""Text selection over Qt's native PDF renderer, in PDF point coordinates."""

from dataclasses import dataclass, field
from math import hypot

from PySide6.QtCore import QEvent, QMargins, QPointF, QRectF, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QApplication, QMenu

from papercraft.annotations import Annotation

PEN_GUTTER = 48  # Logical pixels reserved on each side in pen mode.
EDGE_THRESHOLD = 10


@dataclass
class InkStroke:
    page: int
    device: object
    pen: bool
    color: str
    width: float
    bounds: QRectF
    preview: QRectF
    samples: list = field(default_factory=list)
    points: list = field(default_factory=list)
    path: QPainterPath = field(default_factory=QPainterPath)
    reached_limit: bool = False

    def append(self, point):
        if not self.samples:
            self.points.append(point)
            self.path.moveTo(QPointF(*point))
        elif point == self.samples[-1]:
            return
        elif not self.pen:
            self.add_point(point)
        elif len(self.samples) == 2:
            a, b = self.samples
            dx, dy = b[0] - a[0], b[1] - a[1]
            ex, ey = point[0] - b[0], point[1] - b[1]
            # Smooth shallow deviations by at most one PDF point, keeping sharp
            # turns and both ends of the gesture where the nib put them.
            length = hypot(dx - ex, dy - ey)
            deviation = min(1, length / 4)
            if length and dx * ex + dy * ey > 0.5 * hypot(dx, dy) * hypot(ex, ey):
                b = (b[0] + (ex - dx) * deviation / length, b[1] + (ey - dy) * deviation / length)
            self.add_point(b)
        self.samples = [*self.samples[-1:], point]

    def add_point(self, point):
        if point != self.points[-1]:
            self.points.append(point)
            self.path.lineTo(QPointF(*point))


class SelectablePdfView(QPdfView):
    selection_changed = Signal(str, int)
    add_to_chat = Signal(str, int)
    annotations_changed = Signal()
    tool_changed = Signal(str)
    annotation_hint = Signal(str)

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
        self.annotations = []
        self.saved_annotations = []
        self.page_boxes = {}
        self.saved_page_boxes = {}
        self.page_geometries = ()
        self.page_offsets = {}
        self._marks_by_page = {}
        self._mark_shapes = {}
        self._page_sizes = {}
        self.documentChanged.connect(self.watch_document)
        self.history = []
        self.future = []
        self.tool = "select"
        self.editable = False
        self.allow_chat = True
        self.pen_color = "#3569ce"
        self.highlight_color = "#f4d958"
        self.pen_width = 2
        self.highlight_width = 18
        self.highlight_mode = "text"
        self.stroke = None

    @property
    def dirty(self):
        return (
            self.annotations != self.saved_annotations or self.page_boxes != self.saved_page_boxes
        )

    def watch_document(self, document):
        if document:
            document.statusChanged.connect(self.invalidate_layout)

    def invalidate_layout(self):
        self._layout_key = None
        self._page_sizes.clear()

    def update_marks(self):
        self._marks_by_page = {}
        self._mark_shapes = {
            mark.id: self._mark_shapes[mark.id]
            for mark in self.annotations
            if mark.id in self._mark_shapes and self._mark_shapes[mark.id][0] is mark
        }
        for mark in self.annotations:
            self._marks_by_page.setdefault(mark.page, []).append(mark)
        self.annotations_changed.emit()
        self.viewport().update()

    def set_annotations(self, marks):
        self.annotations = list(marks)
        self.saved_annotations = list(marks)
        self.page_boxes = {}
        self.saved_page_boxes = {}
        self.history.clear()
        self.future.clear()
        self.stroke = None
        self.update_marks()

    def set_tool(self, tool):
        if not self.editable and tool != "select":
            return
        self.stroke = None
        self.clear_selection()
        if (tool == "pen") != (self.tool == "pen"):
            margin = PEN_GUTTER + 4 if tool == "pen" else 24
            self.setDocumentMargins(QMargins(margin, margin, margin, margin))
            self.setPageSpacing(2 * margin if tool == "pen" else 20)
        self.tool = tool
        self.viewport().setCursor(
            Qt.CursorShape.IBeamCursor
            if tool == "select" or (tool == "highlight" and self.highlight_mode == "text")
            else Qt.CursorShape.CrossCursor
        )
        self.tool_changed.emit(tool)
        self.viewport().update()

    def commit_annotations(self, marks, page_boxes=None):
        boxes = self.page_boxes if page_boxes is None else page_boxes
        if marks == self.annotations and boxes == self.page_boxes:
            return
        self.history.append((self.annotations, self.page_boxes))
        self.annotations = list(marks)
        self.page_boxes = boxes
        self.future.clear()
        self.update_marks()

    def undo(self):
        self.finish_stroke()
        if self.history:
            self.future.append((self.annotations, self.page_boxes))
            self.annotations, self.page_boxes = self.history.pop()
            self.update_marks()

    def redo(self):
        self.finish_stroke()
        if self.future:
            self.history.append((self.annotations, self.page_boxes))
            self.annotations, self.page_boxes = self.future.pop()
            self.update_marks()

    def page_offset(self, page):
        return self.page_offsets.get(page, QPointF())

    def highlight_selection(self):
        if not self.editable:
            return
        if not self.selected_text():
            self.annotation_hint.emit(
                "No selectable text here. Choose Highlighter → Freehand for scans and figures."
            )
            return
        quads = []
        offset = self.page_offset(self.selection_page)
        for polygon in self.selection.bounds():
            rect = polygon.boundingRect()
            quads.append(
                tuple(
                    (p.x() + offset.x(), p.y() + offset.y())
                    for p in (
                        rect.topLeft(),
                        rect.topRight(),
                        rect.bottomRight(),
                        rect.bottomLeft(),
                    )
                )
            )
        if quads:
            mark = Annotation.create(
                self.selection_page,
                "highlight",
                self.highlight_color,
                opacity=0.35,
                quads=tuple(quads),
            )
            self.commit_annotations([*self.annotations, mark])
        self.clear_selection()

    def start_stroke(self, position, device):
        if not self.editable:
            return
        if self.stroke:
            if self.stroke.device != device:
                return
            # A new contact can arrive after the platform loses a release event.
            self.finish_stroke()
        pen = self.tool == "pen"
        located = self.locate(position, gutter=PEN_GUTTER if pen and self.page_geometries else 0)
        if not located:
            return
        page, _ = located
        size = self.document().pagePointSize(page)
        bounds = QRectF(QPointF(), size)
        self.setFocus()
        self.stroke = InkStroke(
            page,
            device,
            pen,
            self.pen_color if pen else self.highlight_color,
            self.pen_width if pen else self.highlight_width,
            bounds,
            QRectF(bounds),
        )
        self.extend_stroke(position)

    def extend_stroke(self, position):
        stroke = self.stroke
        if stroke.reached_limit:
            return
        geometry = self.viewport_page(stroke.page)
        if not geometry:
            self.finish_stroke()
            return
        rect, scale = geometry
        point = (position - rect.topLeft()) / scale
        bounds = stroke.bounds
        preview = stroke.preview
        old_preview = QRectF(preview)
        if stroke.pen and self.page_geometries:
            gutter = PEN_GUTTER / scale
            threshold = EDGE_THRESHOLD / scale + stroke.width / 2
            if point.x() <= bounds.left() + threshold:
                preview.setLeft(bounds.left() - gutter)
            if point.x() >= bounds.right() - threshold:
                preview.setRight(bounds.right() + gutter)
            if point.y() <= bounds.top() + threshold:
                preview.setTop(bounds.top() - gutter)
            if point.y() >= bounds.bottom() - threshold:
                preview.setBottom(bounds.bottom() + gutter)
        old_tail = stroke.samples
        usable = QRectF(preview)
        if stroke.pen:
            # Fit the entire round nib inside the new page at its outer limits.
            radius = stroke.width / 2
            if preview.left() < bounds.left():
                usable.setLeft(preview.left() + radius)
            if preview.right() > bounds.right():
                usable.setRight(preview.right() - radius)
            if preview.top() < bounds.top():
                usable.setTop(preview.top() + radius)
            if preview.bottom() > bounds.bottom():
                usable.setBottom(preview.bottom() - radius)
        stroke.append(
            (
                max(usable.left(), min(point.x(), usable.right())),
                max(usable.top(), min(point.y(), usable.bottom())),
            )
        )
        if not stroke.pen and not rect.contains(position):
            self.finish_stroke()
            return
        if preview != old_preview:
            self.viewport().update()
        else:
            points = old_tail + stroke.samples
            radius = stroke.width / 2 + 3 / scale
            xs, ys = zip(*points, strict=True)
            dirty = QRectF(
                QPointF(min(xs) - radius, min(ys) - radius) * scale + rect.topLeft(),
                QPointF(max(xs) + radius, max(ys) + radius) * scale + rect.topLeft(),
            )
            self.viewport().update(dirty.toAlignedRect())
        stroke.reached_limit = stroke.pen and not preview.contains(point)

    def finish_stroke(self):
        if not self.stroke:
            return
        stroke, self.stroke = self.stroke, None
        stroke.add_point(stroke.samples[-1])
        page = stroke.page
        offset = self.page_offset(page)
        points = tuple((x + offset.x(), y + offset.y()) for x, y in stroke.points)
        boxes = self.page_boxes
        if stroke.preview != stroke.bounds:
            xs, ys = zip(*stroke.points, strict=True)
            radius = stroke.width / 2
            bounds, preview = stroke.bounds, stroke.preview
            expanded = QRectF(
                QPointF(
                    preview.left() if min(xs) - radius < bounds.left() else bounds.left(),
                    preview.top() if min(ys) - radius < bounds.top() else bounds.top(),
                ),
                QPointF(
                    preview.right() if max(xs) + radius > bounds.right() else bounds.right(),
                    preview.bottom() if max(ys) + radius > bounds.bottom() else bounds.bottom(),
                ),
            )
            if expanded != bounds:
                expanded.translate(offset)
                box = self.page_geometries[page].pdf_box(expanded.getCoords())
                boxes = {**boxes, page: box}
        mark = Annotation.create(
            page,
            "ink",
            stroke.color,
            width=stroke.width,
            opacity=1 if stroke.pen else 0.35,
            paths=(points,),
        )
        self.commit_annotations([*self.annotations, mark], boxes)

    def erase_at(self, position):
        located = self.locate(position)
        if not located:
            return
        page, point = located
        point += self.page_offset(page)
        tolerance = 6 / self.viewport_page(page)[1]
        for mark in reversed(self.annotations):
            if mark.page != page:
                continue
            hit = any(
                QPolygonF([QPointF(*p) for p in quad]).containsPoint(point, Qt.FillRule.OddEvenFill)
                for quad in mark.quads
            )
            for path in mark.paths:
                for a, b in zip(path, path[1:] or path, strict=False):
                    start, end = QPointF(*a), QPointF(*b)
                    delta = end - start
                    length = delta.x() ** 2 + delta.y() ** 2
                    t = (
                        max(0, min(1, QPointF.dotProduct(point - start, delta) / length))
                        if length
                        else 0
                    )
                    nearest = start + delta * t
                    hit |= (point - nearest).manhattanLength() <= tolerance + mark.width / 2
            if hit:
                self.commit_annotations([m for m in self.annotations if m.id != mark.id])
                return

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
            self.pageNavigator().currentPage()
            if self.pageMode() == QPdfView.PageMode.SinglePage
            else None,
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
            if page not in self._page_sizes:
                self._page_sizes[page] = doc.pagePointSize(page)
            points = self._page_sizes[page]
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

    def locate(self, position, *, gutter=0):
        for page, (rect, scale) in self.page_layout().items():
            rect = rect.translated(
                -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
            )
            if rect.adjusted(-gutter, -gutter, gutter, gutter).contains(position):
                return page, (position - rect.topLeft()) / scale
        return None

    def draws_ink(self):
        return self.tool == "pen" or (
            self.tool == "highlight" and self.highlight_mode == "freehand"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.tool == "erase":
                self.erase_at(event.position())
                event.accept()
                return
            if self.draws_ink():
                self.start_stroke(event.position(), None)
                event.accept()
                return
            self.clear_selection()
            point = self.locate(event.position())
            if point:
                self.selection_page, self.anchor = point
            self.setFocus()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.stroke:
            if self.stroke.device is None:
                self.extend_stroke(event.position())
            event.accept()
            return
        if self.anchor is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.select_to(event.position())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.stroke:
            if self.stroke.device is None:
                self.extend_stroke(event.position())
                self.finish_stroke()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.anchor is not None:
            self.select_to(event.position())
            self.anchor = None
            if self.tool == "highlight" and self.highlight_mode == "text":
                self.highlight_selection()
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
        if self.allow_chat and self.selected_text():
            self.add_to_chat.emit(self.selected_text(), self.selection_page + 1)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        copy = menu.addAction("Copy")
        copy.setEnabled(bool(self.selected_text()))
        copy.triggered.connect(lambda: QApplication.clipboard().setText(self.selected_text()))
        highlight = menu.addAction("Highlight")
        highlight.setEnabled(self.editable and bool(self.selected_text()))
        highlight.triggered.connect(self.highlight_selection)
        if self.allow_chat:
            add = menu.addAction("Add to chat")
            add.setEnabled(bool(self.selected_text()))
            add.triggered.connect(self.attach_selection)
        menu.exec(event.globalPos())

    def viewportEvent(self, event):
        kind = event.type()
        if (
            kind
            in (
                QEvent.Type.TabletPress,
                QEvent.Type.TabletMove,
                QEvent.Type.TabletRelease,
            )
            and self.draws_ink()
        ):
            device = event.pointingDevice()
            if kind == QEvent.Type.TabletPress and event.button() == Qt.MouseButton.LeftButton:
                self.start_stroke(event.position(), device)
            elif self.stroke and self.stroke.device == device:
                if kind == QEvent.Type.TabletMove:
                    if event.buttons() & Qt.MouseButton.LeftButton:
                        self.extend_stroke(event.position())
                    else:
                        self.finish_stroke()
                elif event.button() == Qt.MouseButton.LeftButton:
                    self.extend_stroke(event.position())
                    self.finish_stroke()
            # Accepting tablet events stops Qt generating duplicate mouse events.
            event.accept()
            return True
        if kind == QEvent.Type.UngrabMouse and self.stroke and self.stroke.device is None:
            self.finish_stroke()
        return super().viewportEvent(event)

    def event(self, event):
        if event.type() in (QEvent.Type.FocusOut, QEvent.Type.Hide) and self.stroke:
            self.finish_stroke()
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and event.key() == Qt.Key.Key_Escape
            and (self.selected_text() or self.tool != "select" or self.stroke)
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
            event.accept()
        elif event.key() in (Qt.Key.Key_P, Qt.Key.Key_H, Qt.Key.Key_E) and not event.modifiers():
            self.set_tool(
                {Qt.Key.Key_P: "pen", Qt.Key.Key_H: "highlight", Qt.Key.Key_E: "erase"}[event.key()]
            )
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Copy) and self.selected_text():
            QApplication.clipboard().setText(self.selected_text())
            event.accept()
        elif event.matches(QKeySequence.StandardKey.SelectAll):
            self.selection_page = self.pageNavigator().currentPage()
            self.selection = self.document().getAllText(self.selection_page)
            self.selection_changed.emit(self.selected_text(), self.selection_page + 1)
            self.viewport().update()
        elif event.key() == Qt.Key.Key_Escape:
            self.set_tool("select")
            event.accept()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        stroke = self.stroke
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        for page, (geometry, scale) in self.page_layout().items():
            rect = geometry.translated(dx, dy)
            active = stroke if stroke and stroke.page == page else None
            clip = rect
            if active and active.preview != active.bounds:
                clip = QRectF(
                    rect.topLeft() + active.preview.topLeft() * scale,
                    rect.topLeft() + active.preview.bottomRight() * scale,
                ).united(rect)
            if not clip.intersects(QRectF(event.rect())):
                continue
            if clip != rect:
                for strip in (
                    QRectF(clip.left(), clip.top(), clip.width(), rect.top() - clip.top()),
                    QRectF(clip.left(), rect.bottom(), clip.width(), clip.bottom() - rect.bottom()),
                    QRectF(clip.left(), rect.top(), rect.left() - clip.left(), rect.height()),
                    QRectF(rect.right(), rect.top(), clip.right() - rect.right(), rect.height()),
                ):
                    painter.fillRect(strip, Qt.GlobalColor.white)
            painter.save()
            painter.setClipRect(rect)
            painter.translate(rect.topLeft())
            painter.scale(scale, scale)
            offset = self.page_offset(page)
            painter.translate(-offset)
            dirty = QRectF(event.rect())
            dirty = QRectF(
                (dirty.topLeft() - rect.topLeft()) / scale + offset,
                (dirty.bottomRight() - rect.topLeft()) / scale + offset,
            )
            for mark in self._marks_by_page.get(page, ()):
                self.paint_mark(painter, mark, dirty)
            painter.restore()
            if active:
                painter.save()
                painter.setClipRect(clip)
                painter.translate(rect.topLeft())
                painter.scale(scale, scale)
                color = QColor(active.color)
                if not active.pen:
                    color.setAlphaF(0.35)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                painter.setPen(self.ink_pen(color, active.width))
                tip = QPointF(*active.samples[-1])
                if active.path.elementCount() > 1:
                    painter.drawPath(active.path)
                if tip != active.path.currentPosition():
                    painter.drawLine(active.path.currentPosition(), tip)
                elif active.path.elementCount() == 1:
                    painter.drawPoint(tip)
                painter.restore()
        if self.selected_text():
            geometry = self.viewport_page(self.selection_page)
            if geometry:
                rect, scale = geometry
                color = QColor(self.palette().highlight().color())
                color.setAlpha(75)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                transform = QTransform().translate(rect.x(), rect.y()).scale(scale, scale)
                for polygon in self.selection.bounds():
                    painter.drawPolygon(transform.map(polygon))
        painter.end()

    def paint_mark(self, painter, mark, dirty):
        if mark.id not in self._mark_shapes:
            if mark.kind == "highlight":
                shapes = [QPolygonF([QPointF(*p) for p in quad]) for quad in mark.quads]
            else:
                shapes = []
                for points in mark.paths:
                    path = QPainterPath(QPointF(*points[0]))
                    for point in points[1:]:
                        path.lineTo(QPointF(*point))
                    shapes.append(path)
            self._mark_shapes[mark.id] = (mark, [(shape, shape.boundingRect()) for shape in shapes])
        painter.save()
        color = QColor(mark.color)
        color.setAlphaF(mark.opacity)
        if mark.opacity < 1 or mark.kind == "highlight":
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        if mark.kind == "highlight":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
        else:
            painter.setPen(self.ink_pen(color, mark.width))
        padding = mark.width / 2 + 1
        for shape, bounds in self._mark_shapes[mark.id][1]:
            if not dirty.intersects(bounds.adjusted(-padding, -padding, padding, padding)):
                continue
            if mark.kind == "highlight":
                painter.drawPolygon(shape)
            elif shape.elementCount() == 1:
                painter.drawPoint(shape.currentPosition())
            else:
                painter.drawPath(shape)
        painter.restore()

    @staticmethod
    def ink_pen(color, width):
        return QPen(
            color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
        )

"""Native PDF viewer with document search, navigation, zoom, and password handling."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QEvent,
    QEventLoop,
    QIODevice,
    QMargins,
    QObject,
    QPointF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QKeySequence, QPalette
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QFileDialog,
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

from papercraft.annotation_controls import AnnotationToolbar
from papercraft.annotations import AnnotationDocument, DraftStore, rebase_marks
from papercraft.icons import icon
from papercraft.pdf_selection import SelectablePdfView
from papercraft.widgets import ComboBox as QComboBox
from papercraft.widgets import SpinBox as QSpinBox


class SaveSignals(QObject):
    finished = Signal(object, str)


class AnnotationSave(QRunnable):
    def __init__(self, document, marks, target, page_boxes):
        super().__init__()
        self.document, self.marks, self.target = document, list(marks), target
        self.page_boxes = dict(page_boxes)
        self.signals = SaveSignals()

    def run(self):
        try:
            output = self.document.save(self.marks, self.target, self.page_boxes)
            updated = (
                AnnotationDocument(self.target, output)
                if (self.target == self.document.path)
                else None
            )
            self.signals.finished.emit((updated, self.target), "")
        except Exception as error:
            self.signals.finished.emit(None, str(error))


class Reader(QWidget):
    quote_selected = Signal(str, int)
    back = Signal()
    page_changed = Signal(str, int)
    opened = Signal()
    annotations_saved = Signal(str)
    save_finished = Signal(bool)

    def __init__(self, parent=None, recovery_directory=None, *, read_only=False):
        super().__init__(parent)
        self.read_only = read_only
        self.path = ""
        self.start_page = 0
        self.annotation_document = None
        self.preview_source = None
        self.rendered_boxes = {}
        self.reloading_layout = False
        self.buffer = None
        self.job = None
        self.save_error = ""
        self.loading_annotations = False
        self.drafts = DraftStore(recovery_directory) if recovery_directory else None
        self.save_pool = QThreadPool(self)
        self.save_pool.setMaxThreadCount(1)
        self.recovery_timer = QTimer(self)
        self.recovery_timer.setSingleShot(True)
        self.recovery_timer.setInterval(250)
        self.recovery_timer.timeout.connect(self.save_recovery)
        self.document = QPdfDocument(self)
        self.view = SelectablePdfView(self)
        self.view.allow_chat = not read_only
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
        self.annotation_toolbar = AnnotationToolbar(self.view, self)
        self.annotation_toolbar.save_requested.connect(self.save_annotations)
        self.annotation_toolbar.copy_requested.connect(self.save_copy)
        layout.addWidget(self.annotation_toolbar)
        self.annotation_status = QLabel()
        self.annotation_status.setContentsMargins(16, 5, 16, 5)
        self.annotation_status.setWordWrap(True)
        self.annotation_status.setAccessibleName("Annotation save status")
        self.view.annotation_hint.connect(self.annotation_status.setText)
        layout.addWidget(self.annotation_status)
        self.view.annotations_changed.connect(self.annotations_changed)
        for name, shortcut, callback in (
            ("Save PDF annotations", QKeySequence.StandardKey.Save, self.save_annotations),
            ("Undo annotation", QKeySequence.StandardKey.Undo, self.view.undo),
            ("Redo annotation", QKeySequence.StandardKey.Redo, self.view.redo),
        ):
            action = QAction(name, self)
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            action.triggered.connect(callback)
            self.addAction(action)
        self.ocr_status = QLabel("")
        self.ocr_status.setProperty("muted", True)
        self.ocr_status.setContentsMargins(16, 4, 16, 4)
        self.ocr_status.setWordWrap(True)
        self.ocr_status.hide()
        layout.addWidget(self.ocr_status)
        self.search_panel = QFrame(objectName="readerbar")
        search_row = QHBoxLayout(self.search_panel)
        self.search_button.toggled.connect(self.search_toggled)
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
        self.close_search = QPushButton(objectName="iconButton")
        self.close_search.setFixedSize(30, 30)
        self.close_search.setAccessibleName("Close find")
        self.close_search.setToolTip("Close find · Esc")
        self.close_search.clicked.connect(lambda: self.search_button.setChecked(False))
        search_row.addWidget(self.close_search)
        self.search.installEventFilter(self)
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
        if self.read_only:
            self.annotation_toolbar.hide()
            self.annotation_status.hide()
            self.add_quote.hide()
        self.document.statusChanged.connect(self.document_status)
        self.view.pageNavigator().currentPageChanged.connect(self.current_page_changed)
        self.search_model.countChanged.connect(self.search_count_changed)

    def set_theme(self, theme):
        self.annotation_toolbar.set_theme(theme)
        palette = self.view.palette()
        for role in (QPalette.ColorRole.Dark, QPalette.ColorRole.Window, QPalette.ColorRole.Base):
            palette.setColor(role, QColor(theme.background))
        self.view.setPalette(palette)
        for button, name in (
            (self.previous, "left"),
            (self.next, "right"),
            (self.search_button, "search"),
            (self.close_search, "close"),
            (self.back_button, "left"),
        ):
            button.setIcon(icon(name, theme.muted))
            button.setIconSize(QSize(14, 14))

    def focus_search(self):
        self.search_button.setChecked(True)
        self.search.setFocus()

    def search_toggled(self, shown):
        self.search_panel.setVisible(shown)
        if not shown:
            self.search.clear()
            self.view.setFocus()

    def eventFilter(self, watched, event):
        # Claim Escape before the window's "Back to abstract" shortcut sees it.
        if (
            watched is self.search
            and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
            and event.key() == Qt.Key.Key_Escape
        ):
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.search_button.setChecked(False)
            return True
        return super().eventFilter(watched, event)

    def open(self, path: str, page: int = 0):
        if not self.close_document():
            return False
        self.path = str(Path(path).resolve())
        self.start_page = page
        self.zoom.setCurrentIndex(0)
        self.search.clear()
        password = ""
        while True:
            try:
                self.annotation_document = AnnotationDocument.load(self.path, password)
                break
            except ValueError as error:
                if str(error) != "Incorrect PDF password":
                    self.annotation_status.setText(f"Annotations unavailable: {error}")
                    break
                password, accepted = QInputDialog.getText(
                    self,
                    "Unlock paper",
                    "PDF password (not stored):",
                    QLineEdit.EchoMode.Password,
                )
                if not accepted:
                    self.close_document(force=True)
                    self.back.emit()
                    return False
            except Exception as error:
                self.annotation_status.setText(f"Annotations unavailable: {error}")
                break
        self.document.setPassword(password)
        snapshot = self.annotation_document
        self.preview_source = snapshot
        # Keep one coordinate origin for strokes and undo history across saves.
        self.view.page_geometries = snapshot.geometries if snapshot else ()
        self.view.editable = bool(snapshot and not snapshot.read_only and not self.read_only)
        self.annotation_toolbar.set_editable(self.view.editable)
        self.loading_annotations = True
        self.view.set_annotations(snapshot.marks if snapshot else [])
        self.loading_annotations = False
        if snapshot:
            self.annotation_status.setText(snapshot.read_only or "Saved to PDF")
            self.buffer = QBuffer(self)
            self.buffer.setData(snapshot.view_data)
            self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self.document.load(self.buffer)
            if self.restore_recovery() is False:
                self.close_document(force=True)
                self.back.emit()
                return False
        else:
            self.document.load(self.path)
        return True

    def close_document(self, *, force=False):
        if self.job:
            return False
        if not force and not self.confirm_close():
            return False
        self.recovery_timer.stop()
        if self.annotation_toolbar.popup:
            self.annotation_toolbar.popup.close()
        self.ocr_status.clear()
        self.ocr_status.hide()
        self.view.set_tool("select")
        self.view.clear_selection()
        self.view.editable = False
        self.annotation_document = None
        self.preview_source = None
        self.rendered_boxes = {}
        self.view.page_geometries = ()
        self.view.page_offsets = {}
        self.view.set_annotations([])
        self.annotation_toolbar.set_editable(False)
        self.annotation_status.clear()
        self.path = ""
        self.document.close()
        self.document.setPassword("")
        self.view.invalidate_layout()
        if self.buffer:
            self.buffer.close()
            self.buffer.deleteLater()
            self.buffer = None
        return True

    def annotations_changed(self):
        if not self.annotation_document or self.loading_annotations:
            return
        if self.rendered_boxes != self.view.page_boxes and not self.refresh_page_layout():
            if self.view.dirty:
                self.recovery_timer.start()
            return
        if self.view.dirty:
            self.annotation_status.setText("Unsaved changes")
            self.recovery_timer.start()
        else:
            self.annotation_status.setText(self.annotation_document.read_only or "Saved to PDF")
            self.recovery_timer.stop()
            if self.drafts:
                try:
                    self.drafts.discard(self.annotation_document)
                except OSError:
                    self.annotation_status.setText(
                        "Saved to PDF · Could not remove old recovery draft"
                    )

    def refresh_page_layout(self):
        view = self.view
        try:
            data = self.preview_source.preview(view.page_boxes)
        except (ValueError, OSError) as error:
            self.annotation_status.setText(f"Page preview could not be resized: {error}")
            return False
        page = view.pageNavigator().currentPage()
        zoom = view.zoomFactor()
        previous = view.viewport_page(page)
        previous_offset = view.page_offset(page)
        search = self.search.text()
        view.clear_selection()
        self.reloading_layout = True
        try:
            self.document.close()
            self.buffer.close()
            self.buffer.setData(data)
            self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            view.page_offsets = {
                index: QPointF(*geometry.display(replace(geometry, crop=box).pdf((0, 0))))
                for index, box in view.page_boxes.items()
                for geometry in (view.page_geometries[index],)
            }
            self.document.load(self.buffer)
            self.rendered_boxes = view.page_boxes
            view.pageNavigator().jump(page, QPointF(), zoom)
            current = view.viewport_page(page)
            if previous and current:
                old_rect, old_scale = previous
                new_rect, new_scale = current
                # Keep the document point near the viewport center in place as
                # the fit zoom and the page's top-left position change.
                center = QPointF(view.viewport().rect().center())
                anchor = previous_offset + (center - old_rect.topLeft()) / old_scale
                displacement = new_rect.topLeft() + (anchor - view.page_offset(page)) * new_scale
                for bar, delta in (
                    (view.horizontalScrollBar(), displacement.x() - center.x()),
                    (view.verticalScrollBar(), displacement.y() - center.y()),
                ):
                    bar.setValue(bar.value() + round(delta))
        finally:
            self.reloading_layout = False
        if search:
            self.search_model.setSearchString("")
            self.search_model.setSearchString(search)
        return True

    def edits_for_current_file(self):
        geometries = self.annotation_document.geometries
        basis = self.view.page_geometries
        marks = rebase_marks(self.view.annotations, basis, geometries)
        pages = self.view.page_boxes.keys() | self.view.saved_page_boxes.keys()
        boxes = {page: self.view.page_boxes.get(page, basis[page].crop) for page in pages}
        return marks, {page: box for page, box in boxes.items() if box != geometries[page].crop}

    def save_recovery(self):
        if not self.drafts or not self.annotation_document or not self.view.dirty:
            return
        try:
            marks, boxes = self.edits_for_current_file()
            self.drafts.save(self.annotation_document, marks, boxes)
            if not self.job:
                self.annotation_status.setText("Unsaved changes · Recovery saved locally")
        except (OSError, ValueError) as error:
            self.annotation_status.setText(f"Unsaved changes · Recovery failed: {error}")

    def restore_recovery(self):
        if not self.drafts or not self.view.editable:
            return
        try:
            draft = self.drafts.load_state(self.annotation_document)
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.annotation_status.setText(str(error))
            return
        if draft is None:
            return
        answer = QMessageBox.question(
            self,
            "Recover annotations",
            "Unsaved annotations were found for this PDF. Restore them?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.view.commit_annotations(*draft)
        elif answer == QMessageBox.StandardButton.No:
            try:
                self.drafts.discard(self.annotation_document)
            except OSError as error:
                self.annotation_status.setText(f"Could not discard recovery draft: {error}")
        else:
            return False

    def confirm_close(self):
        if self.job:
            self.annotation_status.setText("Saving annotations… Wait before leaving this paper.")
            return False
        self.view.finish_stroke()
        if not self.view.dirty:
            return True
        self.save_recovery()
        answer = QMessageBox.warning(
            self,
            "Unsaved PDF annotations",
            "Save annotations to the PDF before leaving?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_annotations(wait=True) and not self.view.dirty
        if answer == QMessageBox.StandardButton.Discard:
            if self.drafts:
                try:
                    self.drafts.discard(self.annotation_document)
                except OSError as error:
                    self.annotation_status.setText(f"Could not discard recovery draft: {error}")
                    return False
            return True
        return False

    def save_copy(self):
        if not self.annotation_document or self.job or not self.view.editable:
            return
        source = Path(self.path)
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Save annotated PDF copy",
            str(source.with_stem(source.stem + " — annotated")),
            "PDF files (*.pdf)",
        )
        if target:
            self.save_annotations(target=target)

    def save_annotations(self, checked=False, *, target=None, wait=False):
        if self.job or not self.annotation_document or not self.view.editable:
            return False
        if self.view.stroke:
            self.view.finish_stroke()
        self.recovery_timer.stop()
        self.save_recovery()
        target = str(Path(target or self.path).resolve())
        self.save_error = ""
        self.saving_annotations = self.view.annotations
        self.saving_page_boxes = self.view.page_boxes
        marks, boxes = self.edits_for_current_file()
        self.job = AnnotationSave(self.annotation_document, marks, target, boxes)
        self.job.signals.finished.connect(self.annotation_save_completed)
        self.annotation_toolbar.save.setEnabled(False)
        self.annotation_status.setText("Saving annotations…")
        loop = QEventLoop() if wait else None
        if loop:
            self.save_finished.connect(loop.quit)
        self.save_pool.start(self.job)
        if loop:
            loop.exec()
            self.save_finished.disconnect(loop.quit)
            return not self.save_error
        return True

    def annotation_save_completed(self, result, error):
        self.job = None
        self.annotation_toolbar.save.setEnabled(self.view.editable)
        self.save_error = error
        if error:
            self.recovery_timer.stop()
            self.save_recovery()
            self.annotation_status.setText(f"Save failed: {error} · Retry Save or use Save a copy…")
            self.save_finished.emit(False)
            return
        updated, target = result
        if updated:
            self.annotation_document = updated
            self.view.saved_annotations = self.saving_annotations
            self.view.saved_page_boxes = self.saving_page_boxes
            self.annotations_changed()
            if self.view.dirty:
                self.save_recovery()
            self.annotations_saved.emit(target)
        else:
            self.annotation_status.setText(
                "Copy saved · Original has unsaved changes" if self.view.dirty else "Copy saved"
            )
        self.save_finished.emit(True)

    def document_status(self, status):
        if self.reloading_layout:
            return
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
        if (
            self.path
            and not self.reloading_layout
            and self.document.status() == QPdfDocument.Status.Ready
        ):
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

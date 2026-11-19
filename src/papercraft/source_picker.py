"""Compact native context menu anchored to the chat composer."""

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
)

from papercraft.icons import icon
from papercraft.themes import context_muted


class SourceButton(QPushButton):
    """Content-sized context chip; an empty selection is a small circular plus."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.label = "+"
        self.setObjectName("sourcePickerButton")
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.set_sources([])

    def set_sources(self, papers):
        self.label = (
            "+" if not papers else papers[0].title if len(papers) == 1 else f"{len(papers)} papers"
        )
        self.setProperty("empty", not papers)
        self.setFixedWidth(
            min(132, self.fontMetrics().horizontalAdvance(self.label) + 28) if papers else 26
        )
        self.setToolTip(
            "Choose papers to focus on. Chat can search the local library."
            + ("\n" + "\n".join(p.title for p in papers) if papers else "")
        )
        self.setAccessibleName(
            "Choose focus papers: " + self.label if papers else "Choose focus papers"
        )
        self.style().unpolish(self)
        self.style().polish(self)
        self.update_text()

    def update_text(self):
        self.setText(
            self.fontMetrics().elidedText(
                self.label, Qt.TextElideMode.ElideRight, max(15, self.width() - 25)
            )
        )

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.label != "+":
            painter = QPainter(self)
            color = self.palette().buttonText().color().name()
            icon("chevron_up", color).paint(
                painter, QRect(self.width() - 20, (self.height() - 16) // 2, 16, 16)
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_text()


class PaperList(QListWidget):
    """Full-row toggling, with arrow-key navigation and Space/Enter selection."""

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            item = self.currentItem()
            if item and item.flags() & Qt.ItemFlag.ItemIsEnabled:
                item.setCheckState(
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
            event.accept()
        else:
            super().keyPressEvent(event)


class PaperDelegate(QStyledItemDelegate):
    """One quiet row: document glyph, title, optional Open label, selection tick."""

    def __init__(self, parent):
        super().__init__(parent)
        palette = parent.palette()
        self.set_colors(
            palette.color(QPalette.ColorRole.Text),
            palette.color(QPalette.ColorRole.PlaceholderText),
            palette.color(QPalette.ColorRole.Base),
        )

    def set_colors(self, ink, muted, paper):
        self.ink, self.muted, self.paper = QColor(ink), QColor(muted), QColor(paper)
        self.hover = QColor(self.ink)
        self.hover.setAlpha(18)
        self.file_icon = icon("file", self.muted.name())
        self.lock_icon = icon("lock", self.muted.name())

    def sizeHint(self, option, index):
        return QSize(100, 30)

    def editorEvent(self, event, model, option, index):
        # PaperList toggles the whole row; don't also toggle the native check indicator.
        return False

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(3, 1, -3, -1)
        active = bool(
            option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected)
        )
        if active:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.hover)
            painter.drawRoundedRect(rect, 5, 5)
        self.file_icon.paint(painter, QRect(rect.left() + 8, rect.center().y() - 7, 14, 14))
        font = option.font
        font.setPixelSize(12)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        opened = bool(index.data(Qt.ItemDataRole.UserRole + 1))
        required = bool(index.data(Qt.ItemDataRole.UserRole + 2))
        checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
        right = rect.right() - 27
        if opened or required:
            badge = "Passage" if required else "Open"
            small = painter.font()
            small.setPixelSize(11)
            painter.setFont(small)
            width = painter.fontMetrics().horizontalAdvance(badge)
            painter.setPen(self.muted)
            painter.drawText(
                QRect(right - width, rect.top(), width, rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                badge,
            )
            right -= width + 12
            painter.setFont(font)
        text_rect = QRect(
            rect.left() + 30, rect.top(), max(0, right - rect.left() - 30), rect.height()
        )
        painter.setPen(self.ink)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter,
            metrics.elidedText(
                index.data(Qt.ItemDataRole.DisplayRole),
                Qt.TextElideMode.ElideRight,
                text_rect.width(),
            ),
        )
        if required:
            self.lock_icon.paint(painter, QRect(rect.right() - 23, rect.center().y() - 7, 14, 14))
        elif checked:
            painter.setPen(
                QPen(
                    self.ink,
                    1.4,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            x, y = rect.right() - 16, rect.center().y()
            painter.drawLine(QPointF(x - 4, y), QPointF(x - 1, y + 3))
            painter.drawLine(QPointF(x - 1, y + 3), QPointF(x + 5, y - 3))
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(self.muted, 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 4, 4)
        painter.restore()


class SourcePicker(QFrame):
    changed = Signal(object)

    def __init__(self, anchor, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.anchor = anchor
        self.papers = []
        self.paths = set()
        self.current = ""
        self.required = set()
        self.setObjectName("paperSourcePopup")
        self.setAccessibleName("Choose papers")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 5)
        layout.setSpacing(0)
        self.search = QLineEdit(objectName="sourceSearch")
        self.search.setPlaceholderText("Search papers…")
        self.search.setAccessibleName("Search papers in the added folder")
        self.search.setFixedHeight(30)
        self.search.textChanged.connect(self.populate)
        layout.addWidget(self.search)
        self.list = PaperList()
        self.list.setObjectName("sourceList")
        self.list.setAccessibleName("Papers available to the assistant")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.setSpacing(0)
        self.delegate = PaperDelegate(self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.itemChanged.connect(self.item_changed)
        self.list.itemClicked.connect(self.toggle_item)
        layout.addWidget(self.list, 1)
        self.empty = QLabel("No matching papers.", objectName="sourceEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        divider = QFrame(objectName="sourceDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        row = QHBoxLayout()
        row.setContentsMargins(7, 4, 4, 0)
        row.setSpacing(8)
        self.count = QLabel(objectName="sourceCount")
        row.addWidget(self.count, 1)
        self.all_button = QPushButton("Select all", objectName="sourceAction")
        self.all_button.clicked.connect(self.select_all)
        row.addWidget(self.all_button)
        self.clear_button = QPushButton("Clear", objectName="sourceAction")
        self.clear_button.clicked.connect(self.clear_sources)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self.search.installEventFilter(self)

    def set_theme(self, theme):
        muted = context_muted(theme)
        self.delegate.set_colors(theme.ink, muted, theme.paper)
        palette = self.search.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(muted))
        self.search.setPalette(palette)
        self.list.viewport().update()

    def open(self, papers, paths, current="", required=()):
        self.papers, self.paths, self.current = list(papers), set(paths), current
        self.required = set(required)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.populate()
        # Match the composer bounds, and open just above its outer edge.
        composer = self.anchor.parentWidget()
        position = composer.mapToGlobal(QPoint(0, 0))
        screen = self.anchor.screen().availableGeometry()
        width = min(max(250, composer.width()), screen.width())
        desired = 75 + min(8, max(1, len(self.papers))) * 30
        height = min(desired, max(140, position.y() - screen.top() - 8), screen.height())
        self.resize(width, height)
        self.move(
            max(screen.left(), min(position.x(), screen.right() - width + 1)),
            max(screen.top(), position.y() - height - 5),
        )
        self.show()
        self.search.setFocus()

    def visible_papers(self):
        query = self.search.text().strip().casefold()
        return [p for p in self.papers if query in f"{p.title} {p.authors} {p.path}".casefold()]

    def populate(self):
        self.list.blockSignals(True)
        self.list.clear()
        for paper in self.visible_papers():
            item = QListWidgetItem(paper.title)
            item.setData(Qt.ItemDataRole.UserRole, paper.path)
            item.setData(Qt.ItemDataRole.UserRole + 1, paper.path == self.current)
            item.setData(Qt.ItemDataRole.UserRole + 2, paper.path in self.required)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, paper.title)
            item.setData(
                Qt.ItemDataRole.AccessibleDescriptionRole,
                "Selected with an attached passage. Remove the passage to deselect."
                if paper.path in self.required
                else "Toggle to select this paper.",
            )
            item.setToolTip(
                "\n".join(
                    v
                    for v in (
                        paper.title,
                        paper.authors,
                        f"{paper.pages} pages" if paper.pages else "",
                        paper.path,
                    )
                    if v
                )
                + (
                    "\nRemove the attached passage to deselect its source."
                    if paper.path in self.required
                    else ""
                )
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if paper.path in self.required:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(
                Qt.CheckState.Checked if paper.path in self.paths else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.empty.setVisible(not self.list.count())
        self.count.setText(f"{len(self.paths)} selected")
        self.all_button.setText("Select shown" if self.search.text() else "Select all")
        self.all_button.setEnabled(bool(self.list.count()))
        self.clear_button.setEnabled(bool(self.paths - self.required))

    def toggle_item(self, item):
        if item.flags() & Qt.ItemFlag.ItemIsEnabled:
            item.setCheckState(
                Qt.CheckState.Unchecked
                if item.checkState() == Qt.CheckState.Checked
                else Qt.CheckState.Checked
            )

    def item_changed(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.paths.add(path)
        else:
            self.paths.discard(path)
        self.count.setText(f"{len(self.paths)} selected")
        self.clear_button.setEnabled(bool(self.paths - self.required))
        self.changed.emit(set(self.paths))

    def select_all(self):
        self.paths.update(p.path for p in self.visible_papers())
        self.populate()
        self.changed.emit(set(self.paths))

    def clear_sources(self):
        self.paths = set(self.required)
        self.populate()
        self.changed.emit(set(self.paths))

    def close_picker(self):
        self.hide()
        self.anchor.setFocus()

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent

        if (
            watched is self.search
            and event.type() == QEvent.Type.KeyPress
            and event.key() in {Qt.Key.Key_Down, Qt.Key.Key_Up}
        ):
            if self.list.count():
                self.list.setFocus()
                self.list.setCurrentRow(
                    0 if event.key() == Qt.Key.Key_Down else self.list.count() - 1
                )
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_picker()
        else:
            super().keyPressEvent(event)

"""Native, theme-aware paper labels, tag settings, and searchable popup pickers."""

import sqlite3

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QColorDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from papercraft.themes import THEMES


def plain(text, name=""):
    label = QLabel(text, objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def color_icon(color):
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(5, 5, 14, 14)
    painter.end()
    return QIcon(pixmap)


def paint_tag(painter, rect, tag, theme, sidebar=False, wrap=False):
    """Keep label text in the theme's ink; user colors only tint the chip and dot."""
    base = QColor(theme.sidebar if sidebar else theme.paper)
    color = QColor(tag.color)
    tint = QColor(
        *(
            round(a * 0.13 + b * 0.87)
            for a, b in zip(color.getRgb()[:3], base.getRgb()[:3], strict=True)
        )
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(tint)
    painter.drawRoundedRect(rect, min(theme.radius, 6), min(theme.radius, 6))
    painter.setBrush(color)
    painter.drawEllipse(QRectF(rect.x() + 7, rect.center().y() - 3, 6, 6))
    painter.setPen(QColor((theme.sidebar_ink or theme.ink) if sidebar else theme.ink))
    text_rect = rect.adjusted(19, 0, -7, 0)
    flags = Qt.AlignmentFlag.AlignVCenter
    if wrap:
        flags |= Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere
        text = tag.name
    else:
        text = painter.fontMetrics().elidedText(
            tag.name, Qt.TextElideMode.ElideRight, text_rect.width()
        )
    painter.drawText(text_rect, flags, text)


class TagChip(QAbstractButton):
    def __init__(self, tag, theme, parent=None):
        super().__init__(parent)
        self.tag, self.theme = tag, theme
        self.setText(tag.name)
        self.setToolTip(tag.name)
        self.setAccessibleName(f"Edit paper tags: {tag.name}")
        self.tag_font = QFont(self.font())
        self.tag_font.setPixelSize(11)
        self.setFont(self.tag_font)
        width = QFontMetrics(self.tag_font).horizontalAdvance(tag.name) + 32
        self.setFixedSize(min(210, width), 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.tag_font)
        paint_tag(painter, self.rect().adjusted(1, 1, -1, -1), self.tag, self.theme)
        if self.hasFocus():
            painter.setPen(QColor(self.theme.accent))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 5, 5)


class FilterButton(QToolButton):
    """Icon-only control with a small active-filter count."""

    def __init__(self, parent=None):
        super().__init__(parent, objectName="iconButton")
        self.count = 0
        self.theme = THEMES["Fieldnotes"]
        self.setFixedSize(36, 36)
        self.setIconSize(QSize(18, 18))
        self.setCheckable(True)
        self.setAccessibleName("Filter papers")
        self.setToolTip("Filter papers")

    def set_count(self, count):
        self.count = count
        self.setChecked(bool(count))
        self.setAccessibleName(
            f"Filter papers, {count} active filters" if count else "Filter papers"
        )
        self.setToolTip(self.accessibleName())
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPixelSize(9)
        painter.setFont(font)
        text = str(self.count) if self.count < 10 else "9+"
        width = max(15, painter.fontMetrics().horizontalAdvance(text) + 4)
        rect = QRect(self.width() - width, 0, width, 15)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.theme.sidebar_ink or self.theme.accent))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(QColor(self.theme.sidebar))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class TagCheckDelegate(QStyledItemDelegate):
    def __init__(self, host, parent):
        super().__init__(parent)
        self.host = host

    def paint(self, painter, option, index):
        # Draw the checkbox explicitly: native item-view indicators vary by platform.
        theme = self.host.theme
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(1, 1, -1, -1)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            tint = QColor(theme.accent)
            tint.setAlpha(25)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(rect, theme.radius, theme.radius)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QColor(theme.accent))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, theme.radius, theme.radius)
        checked = Qt.CheckState(index.data(Qt.ItemDataRole.CheckStateRole)) == Qt.CheckState.Checked
        box = QRectF(rect.left() + 6, rect.center().y() - 6, 13, 13)
        painter.setPen(QColor(theme.accent if checked else theme.muted))
        painter.setBrush(QColor(theme.accent if checked else theme.paper))
        painter.drawRoundedRect(box, 2, 2)
        if checked:
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawLine(QPointF(box.x() + 3, box.y() + 6), QPointF(box.x() + 5, box.y() + 9))
            painter.drawLine(QPointF(box.x() + 5, box.y() + 9), QPointF(box.x() + 10, box.y() + 3))
        tag = index.data(Qt.ItemDataRole.UserRole)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tag.color))
        painter.drawEllipse(QRectF(rect.x() + 30, rect.center().y() - 4, 8, 8))
        painter.setPen(QColor(theme.ink))
        painter.setFont(option.font)
        text_rect = rect.adjusted(47, 0, -6, 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(
                index.data(), Qt.TextElideMode.ElideRight, text_rect.width()
            ),
        )
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            checked = (
                Qt.CheckState(index.data(Qt.ItemDataRole.CheckStateRole)) == Qt.CheckState.Checked
            )
            return model.setData(
                index,
                (Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked).value,
                Qt.ItemDataRole.CheckStateRole,
            )
        return super().editorEvent(event, model, option, index)


class TagPicker(QFrame):
    changed = Signal()
    create_requested = Signal(str)
    manage_requested = Signal()

    def __init__(self, parent, filter_mode=False):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("tagPopup")
        self.filter_mode = filter_mode
        self.selected: set[int] = set()
        self.setFixedWidth(320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(plain("Filter papers" if filter_mode else "Tags for this paper"), 1)
        self.clear_button = QPushButton("Clear all", objectName="quietButton")
        self.clear_button.clicked.connect(self.clear)
        self.clear_button.setVisible(filter_mode)
        heading.addWidget(self.clear_button)
        layout.addLayout(heading)
        self.saved = QCheckBox("Saved only")
        self.saved.toggled.connect(self.changed)
        self.saved.setVisible(filter_mode)
        layout.addWidget(self.saved)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a tag…" if filter_mode else "Find or create a tag…")
        self.search.setAccessibleName("Find tags")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_list)
        self.search.returnPressed.connect(self.create_tag)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setItemDelegate(TagCheckDelegate(parent, self.list))
        self.list.setAccessibleName("Tag filters" if filter_mode else "Tags for this paper")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(80)
        self.list.setMaximumHeight(240)
        self.list.itemChanged.connect(self.item_changed)
        layout.addWidget(self.list)
        self.empty = plain("")
        self.empty.setProperty("muted", True)
        layout.addWidget(self.empty)
        self.create_button = QPushButton("Create tag", objectName="quietButton")
        self.create_button.clicked.connect(self.create_tag)
        self.create_button.hide()
        layout.addWidget(self.create_button)
        self.status = plain("")
        self.status.setAccessibleName("Tag creation status")
        self.status.hide()
        layout.addWidget(self.status)
        if filter_mode:
            hint = plain("Match any selected tag. Saved only also applies when selected.")
            hint.setProperty("muted", True)
            layout.addWidget(hint)
        self.results = plain("")
        self.results.setProperty("muted", True)
        self.results.setVisible(filter_mode)
        layout.addWidget(self.results)
        footer = QHBoxLayout()
        manage = QPushButton("Manage tags", objectName="quietButton")
        manage.clicked.connect(self.manage)
        footer.addWidget(manage)
        footer.addStretch()
        done = QPushButton("Done", objectName="quietButton")
        done.clicked.connect(self.close)
        footer.addWidget(done)
        layout.addLayout(footer)

    def set_tags(self, tags, selected, counts=None):
        self.selected = set(selected) & {tag.id for tag in tags}
        self.list.blockSignals(True)
        self.list.clear()
        for tag in tags:
            suffix = f"  ({counts.get(tag.id, 0)})" if counts is not None else ""
            item = QListWidgetItem(color_icon(tag.color), tag.name + suffix)
            item.setData(Qt.ItemDataRole.UserRole, tag)
            item.setToolTip(tag.name)
            item.setSizeHint(QSize(0, 34))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if tag.id in self.selected else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.filter_list()

    def filter_list(self):
        name = self.search.text().strip()
        query = name.casefold()
        visible = 0
        exists = False
        for index in range(self.list.count()):
            item = self.list.item(index)
            tag_name = item.data(Qt.ItemDataRole.UserRole).name.casefold()
            exists |= query == tag_name
            match = query in tag_name
            item.setHidden(not match)
            visible += match
        self.create_button.setVisible(not self.filter_mode and bool(name) and not exists)
        self.create_button.setEnabled(len(name) <= 80 and not any(ord(c) < 32 for c in name))
        action = f"Create tag “{name}”"
        self.create_button.setText(
            self.create_button.fontMetrics().elidedText(action, Qt.TextElideMode.ElideRight, 250)
        )
        self.create_button.setToolTip(action)
        self.status.clear()
        self.status.hide()
        self.empty.setText(
            "No matching tags."
            if self.list.count()
            else (
                "No tags yet. Create one in Settings → Tags."
                if self.filter_mode
                else "No tags yet. Type a name to create one."
            )
        )
        self.empty.setVisible(not visible)
        self.list.setFixedHeight(min(240, max(68, visible * 34 + 2)))
        if self.isVisible():
            self.adjustSize()

    def create_tag(self):
        if not self.create_button.isHidden() and self.create_button.isEnabled():
            self.create_requested.emit(self.search.text().strip())

    def item_changed(self, item):
        tag = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.selected.add(tag.id)
        else:
            self.selected.discard(tag.id)
        self.changed.emit()

    def clear(self):
        self.saved.blockSignals(True)
        self.saved.setChecked(False)
        self.saved.blockSignals(False)
        self.selected.clear()
        self.list.blockSignals(True)
        for index in range(self.list.count()):
            self.list.item(index).setCheckState(Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self.changed.emit()

    def manage(self):
        self.close()
        self.manage_requested.emit()

    def open_at(self, button):
        self.adjustSize()
        point = button.mapToGlobal(QPoint(0, button.height() + 4))
        area = button.screen().availableGeometry()
        point.setX(max(area.left(), min(point.x(), area.right() - self.width())))
        if point.y() + self.height() > area.bottom():
            point.setY(max(area.top(), button.mapToGlobal(QPoint()).y() - self.height() - 4))
        self.move(point)
        self.show()
        self.search.setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
        else:
            super().keyPressEvent(event)


class TagSettings(QWidget):
    changed = Signal()

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library = library
        self.editing = None
        self.color = "#6292c9"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 24)
        layout.setSpacing(15)
        layout.addWidget(plain("Tags", "settingsTitle"))
        layout.addWidget(
            plain(
                "Create as many tags as you need. Give each a name and color, "
                "then add them to any paper."
            )
        )
        form_card = QFrame(objectName="tagEditor")
        form = QVBoxLayout(form_card)
        form.setContentsMargins(18, 18, 18, 18)
        self.heading = plain("Create a tag")
        form.addWidget(self.heading)
        fields = QFormLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.name.setPlaceholderText("e.g. Literature review")
        self.name.setAccessibleName("Tag name")
        self.name.returnPressed.connect(self.save)
        fields.addRow("Name", self.name)
        self.color_button = QPushButton()
        self.color_button.setAccessibleName("Choose tag color")
        self.color_button.clicked.connect(self.choose_color)
        fields.addRow("Color", self.color_button)
        form.addLayout(fields)
        actions = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel", objectName="quietButton")
        self.cancel_button.clicked.connect(self.new_tag)
        self.cancel_button.hide()
        actions.addWidget(self.cancel_button)
        actions.addStretch()
        self.save_button = QPushButton("Create tag", objectName="primary")
        self.save_button.clicked.connect(self.save)
        actions.addWidget(self.save_button)
        form.addLayout(actions)
        layout.addWidget(form_card)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a tag…")
        self.search.setAccessibleName("Search your tags")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_list)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("tagCatalog")
        self.list.setAccessibleName("Your tags; select a tag to edit its name and color")
        self.list.setMinimumHeight(100)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self.edit)
        layout.addWidget(self.list, 1)
        self.empty = plain("")
        self.empty.setProperty("muted", True)
        layout.addWidget(self.empty)
        actions = QHBoxLayout()
        new = QPushButton("New tag", objectName="quietButton")
        new.clicked.connect(self.new_tag)
        actions.addWidget(new)
        actions.addStretch()
        self.delete_button = QPushButton("Delete tag", objectName="quietButton")
        self.delete_button.clicked.connect(self.delete)
        self.delete_button.setEnabled(False)
        actions.addWidget(self.delete_button)
        layout.addLayout(actions)
        self.status = plain("")
        self.status.setAccessibleName("Tag status")
        layout.addWidget(self.status)
        hint = plain(
            "Select a tag to edit it. Name and color changes appear on every tagged paper."
        )
        hint.setProperty("muted", True)
        layout.addWidget(hint)
        self.update_color()
        self.refresh()

    def update_color(self):
        self.color_button.setText(self.color.upper())
        self.color_button.setIcon(color_icon(self.color))

    def choose_color(self):
        color = QColorDialog.getColor(QColor(self.color), self, "Tag color")
        if color.isValid():
            self.color = color.name()
            self.update_color()

    def refresh(self):
        counts = self.library.tag_usage()
        self.list.blockSignals(True)
        self.list.clear()
        for tag in self.library.tags():
            count = counts.get(tag.id, 0)
            item = QListWidgetItem(
                color_icon(tag.color),
                f"{tag.name}  ·  {count} {'paper' if count == 1 else 'papers'}",
            )
            item.setData(Qt.ItemDataRole.UserRole, tag)
            item.setToolTip(tag.name)
            item.setSizeHint(QSize(0, 42))
            self.list.addItem(item)
            if tag.id == self.editing:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self.filter_list()

    def filter_list(self):
        query = self.search.text().strip().casefold()
        visible = 0
        for index in range(self.list.count()):
            item = self.list.item(index)
            match = query in item.data(Qt.ItemDataRole.UserRole).name.casefold()
            item.setHidden(not match)
            visible += match
        self.empty.setText(
            "No matching tags."
            if self.list.count()
            else "No tags yet. Create your first tag above."
        )
        self.empty.setVisible(not visible)

    def edit(self, item, previous=None):
        if item is None:
            return
        tag = item.data(Qt.ItemDataRole.UserRole)
        self.editing, self.color = tag.id, tag.color
        self.name.setText(tag.name)
        self.heading.setText("Edit tag")
        self.save_button.setText("Save changes")
        self.cancel_button.show()
        self.delete_button.setEnabled(True)
        self.status.clear()
        self.update_color()

    def new_tag(self):
        self.editing = None
        self.list.setCurrentRow(-1)
        self.name.clear()
        self.heading.setText("Create a tag")
        self.save_button.setText("Create tag")
        self.cancel_button.hide()
        self.delete_button.setEnabled(False)
        self.status.clear()
        self.name.setFocus()

    def save(self):
        try:
            tag = self.library.save_tag(self.name.text(), self.color, self.editing)
        except (ValueError, sqlite3.Error) as error:
            self.status.setText(str(error))
            return
        message = f"“{tag.name}” updated everywhere." if self.editing else f"“{tag.name}” created."
        self.new_tag()
        self.refresh()
        self.status.setText(message)
        self.changed.emit()

    def delete(self):
        if self.editing is None:
            return
        tag = next((t for t in self.library.tags() if t.id == self.editing), None)
        if tag is None:
            self.new_tag()
            self.refresh()
            return
        count = self.library.tag_usage().get(tag.id, 0)
        prompt = QMessageBox(self)
        prompt.setWindowTitle("Delete tag")
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(
            f"Delete “{tag.name}”? This removes the label from {count} papers. "
            "The papers stay in your library."
        )
        prompt.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
        )
        prompt.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if prompt.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            self.library.delete_tag(tag.id)
        except sqlite3.Error as error:
            self.status.setText(str(error))
            return
        self.new_tag()
        self.refresh()
        self.status.setText(f"“{tag.name}” deleted. Your papers are unchanged.")
        self.changed.emit()

    def scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        scroll.setWidget(self)
        return scroll

"""Saved conversation history and a deliberately nonpersistent side-chat store."""

from copy import deepcopy
from html import escape

from PySide6.QtCore import QDate, QDateTime, QEvent, QLocale, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from papercraft.icons import icon
from papercraft.themes import context_muted

CHAT_ID = Qt.ItemDataRole.UserRole
PREVIEW = CHAT_ID + 1
TIMESTAMP = CHAT_ID + 2
ACTIVE_CHAT = CHAT_ID + 3


class ConversationRow(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.theme = None
        self.muted = None

    def set_theme(self, theme):
        self.theme = theme
        self.muted = QColor(context_muted(theme))

    def sizeHint(self, option, index):
        return QSize(0, 53 if index.data(CHAT_ID) else 31)

    def paint(self, painter, option, index):
        painter.save()
        painter.setClipRect(option.rect)
        palette = option.palette
        theme = self.theme
        ink = QColor(theme.ink) if theme else palette.text().color()
        muted = self.muted if theme else palette.placeholderText().color()
        line = QColor(theme.line) if theme else palette.midlight().color()
        accent = QColor(theme.accent) if theme else palette.highlight().color()
        font = option.font
        rect = option.rect.adjusted(2, 1, -2, -1)
        text_rect = rect.adjusted(10, 0, -10, 0)
        title = index.data(Qt.ItemDataRole.DisplayRole)
        vertical = Qt.AlignmentFlag.AlignVCenter
        if not index.data(CHAT_ID):
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(muted)
            painter.drawText(text_rect, vertical, title)
            line_start = text_rect.left() + painter.fontMetrics().horizontalAdvance(title) + 10
            if line_start < text_rect.right():
                painter.setPen(line)
                painter.drawLine(
                    line_start, rect.center().y(), text_rect.right(), rect.center().y()
                )
        else:
            selected = option.state & QStyle.StateFlag.State_Selected
            hovered = option.state & QStyle.StateFlag.State_MouseOver
            active = index.data(ACTIVE_CHAT)
            if active or selected or hovered:
                fill = QColor(accent)
                fill.setAlpha(28 if active or selected else 14)
                painter.setRenderHint(painter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 7, 7)
            if active:
                painter.fillRect(rect.left() + 1, rect.top() + 7, 2, rect.height() - 14, accent)
            if option.state & QStyle.StateFlag.State_HasFocus:
                painter.setPen(accent)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)

            font.setPixelSize(11)
            painter.setFont(font)
            timestamp = index.data(TIMESTAMP)
            stamp_width = painter.fontMetrics().horizontalAdvance(timestamp)
            painter.setPen(muted)
            painter.drawText(
                text_rect.adjusted(0, 7, 0, -24), vertical | Qt.AlignmentFlag.AlignRight, timestamp
            )

            font.setPixelSize(14)
            font.setBold(True)
            painter.setFont(font)
            headline = text_rect.adjusted(0, 7, -(stamp_width + 10), -24)
            painter.setPen(ink)
            self.draw_elided(painter, headline, title)
            font.setPixelSize(12)
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(muted)
            self.draw_elided(painter, text_rect.adjusted(0, 24, 0, -6), index.data(PREVIEW))
        painter.restore()

    @staticmethod
    def draw_elided(painter, rect: QRect, text):
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, rect.width()),
        )


class ConversationHistory(QWidget):
    selected = Signal(str)
    new_requested = Signal()
    back_requested = Signal()
    close_requested = Signal()

    def __init__(self, store, parent):
        super().__init__(parent)
        self.store = store
        self.active = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        header = QFrame(objectName="chatHistoryHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(18, 20, 14, 15)
        header_layout.setSpacing(12)
        row = QHBoxLayout()
        row.addWidget(QLabel("All chats", objectName="chatHistoryTitle"), 1)
        self.new_button = QPushButton("New chat", objectName="chatHistoryNew")
        self.new_button.clicked.connect(self.new_requested)
        row.addWidget(self.new_button)
        self.close_button = QPushButton(objectName="iconButton")
        self.close_button.setFixedSize(28, 28)
        self.close_button.setAccessibleName("Close chat")
        self.close_button.setToolTip("Close chat")
        self.close_button.clicked.connect(self.close_requested)
        row.addWidget(self.close_button)
        header_layout.addLayout(row)
        self.search = QLineEdit(objectName="chatHistorySearch")
        self.search.setPlaceholderText("Search chats")
        self.search.setAccessibleName("Search all chats")
        self.search.setClearButtonEnabled(True)
        self.search_icon = self.search.addAction(
            icon("search", "#687384"), QLineEdit.ActionPosition.LeadingPosition
        )
        header_layout.addWidget(self.search)
        layout.addWidget(header)
        self.list = QListWidget(objectName="chatHistoryList")
        self.list.setAccessibleName("All chats")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(ConversationRow(self.list))
        layout.addWidget(self.list, 1)
        self.empty = QLabel("No matching chats", objectName="chatStatus")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.search.textChanged.connect(self.refresh)
        for control in (self.search, self.list, self.new_button, self.close_button):
            control.installEventFilter(self)
        self.list.itemActivated.connect(self.choose)
        self.list.itemClicked.connect(self.choose)

    def set_theme(self, theme):
        self.new_button.setIcon(icon("plus", "#ffffff"))
        self.close_button.setIcon(icon("close", theme.muted))
        self.close_button.setIconSize(QSize(15, 15))
        self.search_icon.setIcon(icon("search", context_muted(theme)))
        self.list.itemDelegate().set_theme(theme)
        self.list.viewport().update()

    def open(self, active):
        self.active = active
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.refresh()
        self.list.scrollToTop()
        self.search.setFocus()

    def refresh(self):
        current = self.list.currentItem()
        current_id = current.data(CHAT_ID) if current else None
        offset = self.list.verticalScrollBar().value()
        self.list.clear()
        query = self.search.text().strip()
        today, locale = QDate.currentDate(), QLocale()
        last_group = None
        for chat in self.store.conversations(query, include_preview=True):
            stamp = QDateTime.fromMSecsSinceEpoch(round(chat["updated"] * 1000))
            date = stamp.date()
            days = date.daysTo(today)
            if days in (0, 1):
                group = "TODAY" if days == 0 else "YESTERDAY"
                timestamp = locale.toString(stamp.time(), QLocale.FormatType.ShortFormat)
            else:
                group = "EARLIER"
                timestamp = locale.toString(
                    date, "MMM d" if date.year() == today.year() else "MMM d, yyyy"
                )
            if group != last_group:
                heading = QListWidgetItem(group)
                heading.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list.addItem(heading)
                last_group = group
            preview = " ".join((chat["last_question"] or chat["draft"] or "").split())
            full_stamp = locale.toString(stamp, QLocale.FormatType.LongFormat)
            item = QListWidgetItem(chat["title"])
            item.setData(CHAT_ID, chat["id"])
            item.setData(PREVIEW, preview)
            item.setData(TIMESTAMP, timestamp)
            item.setData(ACTIVE_CHAT, chat["id"] == self.active)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, f"{full_stamp}. {preview}")
            item.setToolTip(f"<qt>{escape(chat['title'])}<br>{escape(full_stamp)}</qt>")
            self.list.addItem(item)
            if chat["id"] == current_id:
                self.list.setCurrentItem(item)
        self.list.verticalScrollBar().setValue(offset)
        self.list.setVisible(bool(self.list.count()))
        self.empty.setVisible(not self.list.count())

    def choose(self, item):
        key = item.data(CHAT_ID)
        if key:
            self.selected.emit(key)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.back_requested.emit()
                return True
            if watched is self.search and event.key() == Qt.Key.Key_Down and self.list.count():
                self.list.setCurrentRow(1)  # The first item is a date heading.
                self.list.setFocus()
                return True
        return super().eventFilter(watched, event)


class TemporaryChatStore:
    """Reuse provider access without ever forwarding conversation writes to SQLite."""

    temporary = True

    def __init__(self, parent_store):
        self.saved = parent_store
        self.library = parent_store.library
        self.connectors = parent_store.connectors
        self.connections = parent_store.connections
        self.credentials = parent_store.credentials
        self.data = []
        self.paths = []

    def turns(self, _key):
        return deepcopy(self.data)

    def append(self, _key, turn):
        self.data.append(deepcopy(turn))
        return len(self.data) - 1

    def update_turn(self, turn_id, turn):
        self.data[turn_id] = deepcopy(turn)

    def sources(self, _key):
        return list(self.paths)

    def save_sources(self, _key, paths):
        self.paths = list(paths)

    def save_draft(self, *_args):
        pass

    def preference(self, _key, default=""):
        return default

    def discard(self):
        self.data.clear()
        self.paths.clear()

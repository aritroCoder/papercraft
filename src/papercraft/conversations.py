"""Saved conversation picker and a deliberately nonpersistent side-chat store."""

from copy import deepcopy

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)


class ConversationPicker(QDialog):
    selected = Signal(str)
    new_requested = Signal()

    def __init__(self, store, parent):
        super().__init__(parent, Qt.WindowType.Popup)
        self.store = store
        self.setWindowTitle("All chats")
        self.resize(360, 440)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search conversations…")
        self.search.setAccessibleName("Search all chats")
        row.addWidget(self.search, 1)
        new = QPushButton("New chat")
        new.clicked.connect(self.new_chat)
        row.addWidget(new)
        layout.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName("All chats")
        layout.addWidget(self.list)
        self.search.textChanged.connect(self.refresh)
        self.list.itemActivated.connect(self.choose)
        self.list.itemClicked.connect(self.choose)
        self.refresh()

    def refresh(self):
        self.list.clear()
        for chat in self.store.conversations(self.search.text()):
            item = QListWidgetItem(chat["title"] + ("\nDraft saved" if chat["draft"] else ""))
            item.setData(Qt.ItemDataRole.UserRole, chat["id"])
            self.list.addItem(item)

    def choose(self, item):
        self.selected.emit(item.data(Qt.ItemDataRole.UserRole))
        self.close()

    def new_chat(self):
        self.new_requested.emit()
        self.close()


class TemporaryChatStore:
    """Reuse provider access without ever forwarding conversation writes to SQLite."""

    temporary = True

    def __init__(self, parent_store):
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

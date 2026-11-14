"""Native, searchable paper checklist anchored above the chat composer."""

from PySide6.QtCore import QPoint, QSize, Qt, Signal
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
    QVBoxLayout,
)


class SourceButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.label = "+"
        self.setObjectName("sourcePickerButton")
        self.setMinimumWidth(30)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Add papers")

    def set_sources(self, papers):
        self.setMaximumWidth(16_777_215 if papers else 32)
        self.label = (
            "+" if not papers else papers[0].title if len(papers) == 1 else f"{len(papers)} papers"
        )
        self.setToolTip(
            "Choose papers" + ("\n" + "\n".join(p.title for p in papers) if papers else "")
        )
        self.setAccessibleName("Choose papers: " + self.label if papers else "Add papers")
        self.update_text()

    def update_text(self):
        self.setText(
            self.fontMetrics().elidedText(
                self.label, Qt.TextElideMode.ElideRight, max(15, self.width() - 35)
            )
            + (" ⌃" if self.label != "+" else "")
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_text()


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
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Choose papers"), 1)
        self.clear_button = QPushButton("Clear", objectName="quietButton")
        self.clear_button.clicked.connect(self.clear_sources)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search papers…")
        self.search.setAccessibleName("Search papers in the added folder")
        self.search.textChanged.connect(self.populate)
        layout.addWidget(self.search)
        row = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setObjectName("chatStatus")
        row.addWidget(self.folder_label, 1)
        self.all_button = QPushButton("Select all", objectName="quietButton")
        self.all_button.clicked.connect(self.select_all)
        row.addWidget(self.all_button)
        layout.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName("Papers available to the assistant")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemChanged.connect(self.item_changed)
        layout.addWidget(self.list, 1)
        self.empty = QLabel("No matching papers.")
        layout.addWidget(self.empty)
        row = QHBoxLayout()
        self.count = QLabel()
        row.addWidget(self.count, 1)
        self.done = QPushButton("Done", objectName="primary")
        self.done.clicked.connect(self.close_picker)
        row.addWidget(self.done)
        layout.addLayout(row)
        hint = QLabel("Papers are opened only when needed.")
        hint.setObjectName("chatStatus")
        layout.addWidget(hint)

    def open(self, papers, paths, current="", required=()):
        self.papers, self.paths, self.current = list(papers), set(paths), current
        self.required = set(required)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.folder_label.setText(f"Added folder · {len(papers)} papers")
        self.populate()
        position = self.anchor.mapToGlobal(QPoint(0, 0))
        screen = self.anchor.screen().availableGeometry()
        width = min(max(280, self.parentWidget().width() - 24), 380, screen.width())
        height = min(460, max(240, position.y() - screen.top() - 8))
        height = min(height, screen.height())
        self.resize(width, height)
        self.move(
            max(screen.left(), min(position.x(), screen.right() - width + 1)),
            max(screen.top(), position.y() - height - 6),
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
            label = paper.title + (" · Open" if paper.path == self.current else "")
            detail = " · ".join(
                str(v)
                for v in (paper.authors, paper.year, f"{paper.pages} pages" if paper.pages else "")
                if v
            )
            item = QListWidgetItem(label + ("\n" + detail if detail else ""))
            item.setData(Qt.ItemDataRole.UserRole, paper.path)
            item.setToolTip(
                paper.title
                + "\n"
                + paper.path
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
            item.setSizeHint(QSize(0, 52))
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.empty.setVisible(not self.list.count())
        self.count.setText(f"{len(self.paths)} selected")
        self.all_button.setText("Select all shown" if self.search.text() else "Select all")

    def item_changed(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.paths.add(path)
        else:
            self.paths.discard(path)
        self.count.setText(f"{len(self.paths)} selected")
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

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_picker()
        else:
            super().keyPressEvent(event)

"""Native connector settings, separate from model connections."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from papercraft.ai import ChatError
from papercraft.connectors import Connector
from papercraft.widgets import ComboBox


def label(text, name=""):
    widget = QLabel(text, objectName=name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


class ConnectorSettings(QWidget):
    changed = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 22)
        layout.setSpacing(18)
        layout.addWidget(label("Web search", "settingsTitle"))
        layout.addWidget(label("Search beyond your papers with a connected provider."))
        self.categories = QListWidget()
        self.categories.setAccessibleName("Connector categories")
        self.categories.addItem("Web search")
        self.categories.setCurrentRow(0)
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.provider = ComboBox()
        self.provider.addItem("Tavily", "tavily")
        self.provider.setAccessibleName("Web search provider")
        form.addRow("Provider", self.provider)
        self.enabled = QCheckBox("Enable Tavily web search")
        form.addRow(self.enabled)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setAccessibleName("Tavily API key")
        self.api_key.setPlaceholderText("Enter your Tavily API key")
        form.addRow("API key", self.api_key)
        self.session_only = QCheckBox("Use this key for this session only")
        form.addRow(self.session_only)
        layout.addLayout(form)
        layout.addWidget(
            label(
                "When enabled, the assistant can search the web when papers do not provide "
                "enough context. Search queries are sent to Tavily and results to your model. "
                "Your key stays in the OS credential store or this session."
            )
        )
        self.status = label("")
        self.status.setAccessibleName("Connector status")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.forget_button = QPushButton("Remove key")
        self.forget_button.clicked.connect(self.forget)
        buttons.addWidget(self.forget_button)
        buttons.addStretch()
        self.save_button = QPushButton("Save", objectName="primary")
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        layout.addStretch()
        self.refresh()

    def scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self)
        return scroll

    def refresh(self):
        connector = self.store.get()
        self.enabled.setChecked(connector.enabled)
        self.session_only.setChecked(connector.session_only)
        self.api_key.clear()
        self.loaded_key = ""
        self.status.clear()
        try:
            key = self.store.credentials(connector).get("api_key", "")
            self.loaded_key = key
            self.api_key.setText(key)
            if connector.enabled and not key:
                self.status.setText("Enter your Tavily API key to restore web search.")
        except ChatError as error:
            self.status.setText(str(error))

    def save(self):
        try:
            self.store.save(
                Connector(
                    enabled=self.enabled.isChecked(),
                    session_only=self.session_only.isChecked(),
                ),
                self.api_key.text() if self.api_key.text() != self.loaded_key else "",
            )
        except ChatError as error:
            self.status.setText(str(error))
            return False
        self.loaded_key = self.api_key.text()
        self.status.setText(
            "Web search saved."
            + (" This key will be cleared when you quit." if self.session_only.isChecked() else "")
        )
        self.changed.emit()
        return True

    def forget(self):
        try:
            self.store.forget()
        except ChatError as error:
            self.status.setText(str(error))
            return
        self.refresh()
        self.status.setText("Key removed. Web search is disabled.")
        self.changed.emit()

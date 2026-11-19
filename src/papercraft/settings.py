"""Native model connection settings. Credential values never enter QSettings or SQLite."""

from dataclasses import replace

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from papercraft.ai import ChatError, Connection, Job, bedrock_reply, discover_models
from papercraft.connector_settings import ConnectorSettings
from papercraft.tags import TagSettings
from papercraft.themes import THEMES
from papercraft.widgets import ComboBox as QComboBox
from papercraft.widgets import DoubleSpinBox as QDoubleSpinBox
from papercraft.widgets import SpinBox as QSpinBox
from papercraft.widgets import ThemeCard


def plain_label(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ConnectionSettings(QWidget):
    changed = Signal()
    tags_changed = Signal()
    finished = Signal(int)

    def __init__(self, store, parent=None, page="connections"):
        super().__init__(parent)
        self.host = parent
        self.store = store
        self.connection = None
        self.job = None
        self.close_result = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setObjectName("settingsPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        body = QHBoxLayout()
        body.setSpacing(0)
        outer.addLayout(body, 1)
        nav = QFrame(objectName="settingsNav")
        nav.setFixedWidth(205)
        nav_layout = QVBoxLayout(nav)
        nav_layout.setContentsMargins(18, 25, 18, 18)
        nav_layout.setSpacing(12)
        self.back_button = QPushButton("← Back to paper", objectName="quietButton")
        self.back_button.clicked.connect(self.accept)
        nav_layout.addWidget(self.back_button)
        heading = plain_label("Settings")
        heading.setObjectName("chatTitle")
        nav_layout.addWidget(heading)
        nav_layout.addSpacing(16)
        self.appearance_button = QPushButton("Appearance", objectName="settingsNavButton")
        self.connections_button = QPushButton("AI connections", objectName="settingsNavButton")
        self.connectors_button = QPushButton("Connectors", objectName="settingsNavButton")
        self.tags_button = QPushButton("Tags", objectName="settingsNavButton")
        for button in (
            self.appearance_button,
            self.connections_button,
            self.connectors_button,
            self.tags_button,
        ):
            button.setCheckable(True)
            nav_layout.addWidget(button)
        self.appearance_button.clicked.connect(lambda: self.show_page("appearance"))
        self.connections_button.clicked.connect(lambda: self.show_page("connections"))
        self.connectors_button.clicked.connect(lambda: self.show_page("connectors"))
        self.tags_button.clicked.connect(lambda: self.show_page("tags"))
        body.addWidget(nav)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        connections_page = QWidget()
        self.pages.addWidget(connections_page)
        layout = QVBoxLayout(connections_page)
        layout.setContentsMargins(32, 28, 32, 22)
        layout.setSpacing(18)
        title = plain_label("AI connections")
        title.setObjectName("settingsTitle")
        layout.addWidget(title)
        layout.addWidget(
            plain_label(
                "Connect to AWS Bedrock. Credentials stay in your OS credential store "
                "or this session."
            )
        )
        split = QSplitter()
        layout.addWidget(split, 1)
        sidebar = QWidget()
        self.connections_sidebar = sidebar
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(0, 12, 0, 0)
        section = plain_label("YOUR CONNECTIONS")
        section.setObjectName("sectionLabel")
        left.addWidget(section)
        self.connections = QListWidget()
        self.connections.setAccessibleName("Saved AI connections")
        self.connections.currentRowChanged.connect(self.select_connection)
        left.addWidget(self.connections)
        add = QPushButton("+ New connection")
        add.clicked.connect(self.new_connection)
        left.addWidget(add)
        self.delete_button = QPushButton("Delete connection")
        self.delete_button.clicked.connect(self.delete_connection)
        left.addWidget(self.delete_button)
        nav_layout.addWidget(sidebar, 1)
        self.nav_spacer = QWidget()
        self.nav_spacer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        nav_layout.addWidget(self.nav_spacer, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setContentsMargins(0, 8, 14, 16)
        self.name = QLineEdit()
        form.addRow("Connection name", self.name)
        self.region = QLineEdit()
        form.addRow("AWS region", self.region)
        self.auth = QComboBox()
        self.auth.addItem("AWS profile / credential chain", "profile")
        self.auth.addItem("Bedrock API key", "api_key")
        self.auth.addItem("AWS access keys", "access_keys")
        self.auth.currentIndexChanged.connect(self.auth_changed)
        form.addRow("Authentication", self.auth)
        self.profile = QLineEdit()
        self.profile.setPlaceholderText("Leave blank for AWS default credentials")
        form.addRow("AWS profile", self.profile)
        self.secret_fields = {}
        for key, title in [
            ("api_key", "Bedrock API key"),
            ("access_key", "Access key ID"),
            ("secret_key", "Secret access key"),
            ("session_token", "Session token"),
        ]:
            field = QLineEdit()
            field.setAccessibleName(title)
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText("Optional" if key == "session_token" else "Enter " + title)
            self.secret_fields[key] = field
            form.addRow(title, field)
        self.session_only = QCheckBox("Use credentials for this session only")
        form.addRow("", self.session_only)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.lineEdit().setPlaceholderText("Model ID, inference-profile ID or ARN")
        form.addRow("Model / deployment", self.model)
        self.discover_button = QPushButton("Load models and inference profiles")
        self.discover_button.clicked.connect(self.discover)
        form.addRow("", self.discover_button)
        form.addRow(
            plain_label(
                "Any provider supported by Bedrock Converse. Paste the exact ID from your AWS "
                "deployment; access and availability depend on your account and region."
            )
        )
        form.addRow(
            plain_label(
                "Local library papers are available through reading tools. Choose a model with "
                "Bedrock Converse tool-use support."
            )
        )
        self.advanced_button = QToolButton()
        self.advanced_button.setText("Advanced settings")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_button.setArrowType(Qt.ArrowType.RightArrow)
        form.addRow(self.advanced_button)
        self.advanced_settings = QWidget()
        advanced_form = QFormLayout(self.advanced_settings)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.setVerticalSpacing(12)
        advanced_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        advanced_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.addRow(self.advanced_settings)
        form.setRowVisible(self.advanced_settings, False)
        self.advanced_button.toggled.connect(self.toggle_advanced)
        advanced_form.addRow(plain_label("Use model defaults unless you choose custom values."))
        temperature_row = QWidget()
        temperature_layout = QHBoxLayout(temperature_row)
        temperature_layout.setContentsMargins(0, 0, 0, 0)
        self.temperature_mode = QComboBox()
        self.temperature_mode.addItem("Model default", "default")
        self.temperature_mode.addItem("Custom value", "custom")
        self.temperature_mode.setAccessibleName("Temperature mode")
        self.temperature_mode.setToolTip("Model default sends no temperature override.")
        temperature_layout.addWidget(self.temperature_mode, 1)
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 1)
        self.temperature.setSingleStep(0.1)
        self.temperature.setAccessibleName("Custom temperature")
        temperature_layout.addWidget(self.temperature)
        self.temperature_mode.currentIndexChanged.connect(
            lambda index: self.temperature.setVisible(index == 1)
        )
        advanced_form.addRow("Temperature", temperature_row)
        max_tokens_row = QWidget()
        max_tokens_layout = QHBoxLayout(max_tokens_row)
        max_tokens_layout.setContentsMargins(0, 0, 0, 0)
        self.max_tokens_mode = QComboBox()
        self.max_tokens_mode.addItem("Model default", "default")
        self.max_tokens_mode.addItem("Custom value", "custom")
        self.max_tokens_mode.setAccessibleName("Max output tokens mode")
        self.max_tokens_mode.setToolTip("Model default sends no output token limit override.")
        max_tokens_layout.addWidget(self.max_tokens_mode, 1)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(1, 65536)
        self.max_tokens.setSingleStep(256)
        self.max_tokens.setAccessibleName("Custom max output tokens")
        max_tokens_layout.addWidget(self.max_tokens)
        self.max_tokens_mode.currentIndexChanged.connect(
            lambda index: self.max_tokens.setVisible(index == 1)
        )
        advanced_form.addRow("Max output tokens", max_tokens_row)
        self.max_iterations = QSpinBox()
        self.max_iterations.setRange(1, 2_147_483_647)
        self.max_iterations.setAccessibleName("Max iterations")
        self.max_iterations.setToolTip(
            "Maximum model requests per answer, including the final response. "
            "Each iteration can request any number of parallel paper tools. Default: 20."
        )
        advanced_form.addRow("Max iterations", self.max_iterations)
        self.additional = QPlainTextEdit()
        self.additional.setMinimumHeight(75)
        self.additional.setMaximumHeight(130)
        self.additional.setAccessibleName("Additional model request fields as JSON")
        advanced_form.addRow("Model parameters (JSON)", self.additional)
        advanced_form.addRow(plain_label("Leave model parameters as {} to use model defaults."))
        form.addRow(
            plain_label(
                "Test sends a small request to AWS "
                "and may incur inference charges; no paper text is included."
            )
        )
        scroll.setWidget(self.form_widget)
        split.addWidget(scroll)
        split.setSizes([220, 570])
        self.status = plain_label("")
        self.status.setAccessibleName("Connection status")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.test_button = QPushButton("Save && test connection")
        self.test_button.clicked.connect(self.test_connection)
        buttons.addWidget(self.test_button)
        buttons.addStretch()
        self.save_button = QPushButton("Save", objectName="primary")
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.save_button)
        self.close_button = QPushButton("Back to paper")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        naming = QFrame(objectName="quoteCard")
        naming_form = QFormLayout(naming)
        naming_form.addRow(plain_label("Automatic chat titles"))
        self.title_connection = QComboBox()
        self.title_connection.setAccessibleName("Chat title connection")
        self.title_model = QLineEdit(store.preference("title_model"))
        self.title_model.setPlaceholderText("Use the connection's model, or enter a model ID")
        self.title_model.setAccessibleName("Chat title model")
        naming_form.addRow("Connection for chat titles", self.title_connection)
        naming_form.addRow("Chat title model", self.title_model)
        naming_form.addRow(
            plain_label("New saved chats are named automatically. Custom titles are kept.")
        )
        layout.addWidget(naming)
        self.title_connection.currentIndexChanged.connect(self.save_title_preferences)
        self.title_model.editingFinished.connect(self.save_title_preferences)
        self.form = form
        self.refresh()
        self.build_appearance()
        self.tags_page = TagSettings(store.library)
        self.tags_page.changed.connect(self.tags_changed)
        self.pages.addWidget(self.tags_page.scroll_page())
        self.connectors_page = ConnectorSettings(store.connectors)
        self.connectors_page.changed.connect(self.changed)
        self.connectors_sidebar = QWidget()
        connector_nav = QVBoxLayout(self.connectors_sidebar)
        connector_nav.setContentsMargins(0, 12, 0, 0)
        connector_heading = plain_label("CONNECTORS")
        connector_heading.setObjectName("sectionLabel")
        connector_nav.addWidget(connector_heading)
        connector_nav.addWidget(self.connectors_page.categories)
        nav_layout.insertWidget(nav_layout.indexOf(self.nav_spacer), self.connectors_sidebar, 1)
        self.pages.addWidget(self.connectors_page.scroll_page())
        self.show_page(page)
        self.refresh_theme()

    def build_appearance(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 30, 32, 24)
        layout.setSpacing(15)
        title = plain_label("Appearance")
        title.setObjectName("settingsTitle")
        layout.addWidget(title)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.theme_cards = {}
        self.theme_group = QButtonGroup(self)
        for index, (name, theme) in enumerate(THEMES.items()):
            card = ThemeCard(theme)
            card.clicked.connect(lambda checked=False, name=name: self.select_theme(name))
            self.theme_group.addButton(card)
            self.theme_cards[name] = card
            grid.addWidget(card, index // 2, index % 2)
        layout.addLayout(grid)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)

    def show_page(self, page):
        appearance = page == "appearance"
        connections = page not in {"appearance", "tags", "connectors"}
        self.pages.setCurrentIndex({"appearance": 1, "tags": 2, "connectors": 3}.get(page, 0))
        self.appearance_button.setChecked(appearance)
        self.connections_button.setChecked(connections)
        self.tags_button.setChecked(page == "tags")
        self.connectors_button.setChecked(page == "connectors")
        self.connections_sidebar.setVisible(connections)
        self.connectors_sidebar.setVisible(page == "connectors")
        self.nav_spacer.setVisible(not connections and page != "connectors")
        if page == "tags":
            self.tags_page.refresh()

    def select_theme(self, name):
        parent = self.host
        if parent and hasattr(parent, "set_theme"):
            parent.set_theme(name)
        self.refresh_theme()

    def refresh_theme(self):
        parent = self.host
        theme = getattr(parent, "theme", THEMES["Fieldnotes"])
        for name, card in self.theme_cards.items():
            card.setChecked(name == theme.name)
            card.update()

    def refresh(self, selected=""):
        self.rows = self.store.connections()
        self.title_connection.blockSignals(True)
        self.title_connection.clear()
        self.title_connection.addItem("Use the response connection", "")
        for connection in self.rows:
            self.title_connection.addItem(connection.name, connection.id)
        self.title_connection.setCurrentIndex(
            max(0, self.title_connection.findData(self.store.preference("title_connection")))
        )
        self.title_connection.blockSignals(False)
        self.connections.blockSignals(True)
        self.connections.clear()
        for connection in self.rows:
            self.connections.addItem(connection.name)
        index = next((i for i, c in enumerate(self.rows) if c.id == selected), 0)
        self.connections.setCurrentRow(index if self.rows else -1)
        self.connections.blockSignals(False)
        self.load(self.rows[index] if self.rows else Connection())

    def save_title_preferences(self):
        self.store.set_preference("title_connection", self.title_connection.currentData() or "")
        self.store.set_preference("title_model", self.title_model.text().strip())

    def select_connection(self, index):
        if 0 <= index < len(self.rows):
            self.load(self.rows[index])

    def new_connection(self):
        self.connections.setCurrentRow(-1)
        self.load(Connection())
        self.name.setFocus()
        self.name.selectAll()

    def load(self, connection):
        self.connection = replace(connection)
        self.name.setText(connection.name)
        self.region.setText(connection.region)
        self.auth.setCurrentIndex(self.auth.findData(connection.auth))
        self.profile.setText(connection.profile)
        self.model.setCurrentText(connection.model)
        self.temperature.setValue(
            connection.temperature if connection.temperature is not None else 0.5
        )
        self.temperature_mode.setCurrentIndex(0 if connection.temperature is None else 1)
        self.temperature.setVisible(connection.temperature is not None)
        self.max_tokens.setValue(
            connection.max_tokens if connection.max_tokens is not None else 2048
        )
        self.max_tokens_mode.setCurrentIndex(0 if connection.max_tokens is None else 1)
        self.max_tokens.setVisible(connection.max_tokens is not None)
        self.max_iterations.setValue(connection.max_iterations)
        self.additional.setPlainText(connection.additional)
        self.loaded_secrets = {}
        credential_error = ""
        if connection.id and connection.auth != "profile":
            try:
                self.loaded_secrets = dict(self.store.credentials(connection))
            except ChatError as error:
                credential_error = str(error)
        for key, field in self.secret_fields.items():
            field.setText(self.loaded_secrets.get(key, ""))
        self.session_only.setChecked(connection.session_only)
        self.delete_button.setEnabled(bool(connection.id))
        self.status.setText(credential_error)
        self.auth_changed()

    def toggle_advanced(self, expanded):
        self.form.setRowVisible(self.advanced_settings, expanded)
        self.advanced_button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )

    def auth_changed(self):
        auth = self.auth.currentData()
        if not hasattr(self, "form"):
            return
        self.form.setRowVisible(self.profile, auth == "profile")
        for key, field in self.secret_fields.items():
            show = (auth == "api_key" and key == "api_key") or (
                auth == "access_keys" and key != "api_key"
            )
            self.form.setRowVisible(field, show)
        self.form.setRowVisible(self.session_only, auth != "profile")

    def form_connection(self):
        return Connection(
            id=self.connection.id,
            name=self.name.text(),
            region=self.region.text(),
            auth=self.auth.currentData(),
            profile=self.profile.text(),
            model=self.model.currentText(),
            temperature=(
                self.temperature.value()
                if self.temperature_mode.currentData() == "custom"
                else None
            ),
            max_tokens=(
                self.max_tokens.value() if self.max_tokens_mode.currentData() == "custom" else None
            ),
            max_iterations=self.max_iterations.value(),
            additional=self.additional.toPlainText(),
            session_only=self.session_only.isChecked() and self.auth.currentData() != "profile",
        )

    def form_secrets(self, connection):
        keys = {
            "api_key": ["api_key"],
            "access_keys": ["access_key", "secret_key", "session_token"],
        }.get(connection.auth, [])
        secrets = {key: self.secret_fields[key].text().strip() for key in keys}
        if keys and (
            not connection.id
            or secrets != {key: self.loaded_secrets.get(key, "") for key in keys}
            or connection.auth != self.connection.auth
        ):
            return secrets
        return None

    def save(self):
        connection = self.form_connection()
        try:
            secrets = self.form_secrets(connection)
            changed = secrets is not None
            if changed:
                supplied = secrets
            elif connection.auth != "profile" and (
                connection.session_only != self.connection.session_only
            ):
                supplied = self.store.credentials(self.connection)
            else:
                supplied = None
            self.store.save_connection(connection, supplied, connection.session_only)
        except ChatError as error:
            self.status.setText(str(error))
            return False
        self.refresh(connection.id)
        credential_notice = self.status.text()
        self.status.setText(
            "Connection saved."
            + (" Credentials will be cleared when you quit." if connection.session_only else "")
            + (" " + credential_notice if credential_notice else "")
        )
        self.changed.emit()
        return True

    def delete_connection(self):
        if not self.connection.id:
            return
        if (
            QMessageBox.question(
                self, "Delete connection?", "Remove this connection and its stored credentials?"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            self.store.delete_connection(self.connection)
        except ChatError as error:
            self.status.setText(str(error))
            return
        self.refresh()
        self.changed.emit()

    def discover(self):
        if self.job:
            return
        connection = self.form_connection()
        try:
            connection.validate(require_model=False)
            secrets = self.form_secrets(connection)
            if secrets is None:
                secrets = self.store.credentials(connection)
        except ChatError as error:
            self.status.setText(str(error))
            return
        self.job = Job(lambda _cancel: discover_models(connection, secrets))
        self.job.signals.done.connect(self.catalog_done)
        self.set_busy(True)
        self.status.setText("Loading this region’s text model catalog…")
        QThreadPool.globalInstance().start(self.job)

    def catalog_done(self, result, error):
        self.job = None
        self.set_busy(False)
        if self.close_result is not None:
            self.done(self.close_result)
            return
        if error:
            self.status.setText(
                error + " You can still enter a model or inference-profile ID manually."
            )
            return
        current = self.model.currentText()
        self.model.clear()
        for model, provider in result:
            self.model.addItem(model)
            self.model.setItemData(self.model.count() - 1, provider, Qt.ItemDataRole.ToolTipRole)
        if current:
            self.model.setCurrentText(current)
        else:
            self.model.setCurrentIndex(-1)
        self.status.setText(
            getattr(result, "warning", "")
            or "Catalog loaded. For models requiring cross-Region inference, choose an "
            "inference-profile ID (such as us.… or global.…) instead of the base model ID."
        )

    def set_busy(self, busy):
        self.form_widget.setEnabled(not busy)
        self.connections.parentWidget().setEnabled(not busy)
        self.test_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        self.close_button.setEnabled(not busy)

    def test_connection(self):
        if self.job or not self.save():
            return
        connection = replace(self.connection)
        try:
            secrets = self.store.credentials(connection)
        except ChatError as error:
            self.status.setText(str(error))
            return
        body = {
            "messages": [{"role": "user", "content": [{"text": "Reply with OK."}]}],
            "inferenceConfig": connection.inference_config(),
        }
        import json

        extra = json.loads(connection.additional)
        if extra:
            body["additionalModelRequestFields"] = extra
        self.job = Job(lambda _cancel: bedrock_reply(connection, secrets, body))
        self.job.signals.done.connect(self.test_done)
        self.set_busy(True)
        self.status.setText("Testing connection…")
        QThreadPool.globalInstance().start(self.job)

    def test_done(self, result, error):
        self.job = None
        self.set_busy(False)
        self.status.setText(error or "Connected. This model responded successfully.")
        if self.close_result is not None:
            self.done(self.close_result)

    def done(self, result):
        if self.job:
            self.close_result = result
            self.job.cancelled.set()
            self.status.setText("Finishing the active connection request…")
            return
        self.close_result = None
        self.finished.emit(result)

    def accept(self):
        self.done(1)

    def closeEvent(self, event):
        self.done(0)
        if self.job:
            event.ignore()
        else:
            event.accept()

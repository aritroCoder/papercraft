"""Native paper conversations with on-demand sources and visible tool activity."""

import re
from dataclasses import replace

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from papercraft.ai import ChatError, Job
from papercraft.icons import icon
from papercraft.ocr import TextPreparation
from papercraft.paper_tools import PaperTools, paper_id, paper_reply, paper_request_body
from papercraft.rich_text import ChatText, warm_markdown
from papercraft.settings import plain_label
from papercraft.source_picker import SourceButton, SourcePicker
from papercraft.widgets import ComboBox as QComboBox
from papercraft.widgets import FlowLayout


class Composer(QPlainTextEdit):
    submitted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(54)
        self.textChanged.connect(self.schedule_size)

    def schedule_size(self):
        QTimer.singleShot(0, self, self.fit_height)

    def fit_height(self):
        block = self.document().begin()
        lines = 0
        while block.isValid():
            lines += max(1, block.layout().lineCount())
            block = block.next()
        height = max(54, min(130, lines * self.fontMetrics().lineSpacing() + 10))
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.schedule_size()

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submitted.emit()
        else:
            super().keyPressEvent(event)


class ChatPanel(QWidget):
    settings_requested = Signal()
    close_requested = Signal()
    page_requested = Signal(int)
    source_requested = Signal(str, int)
    idle = Signal()

    def __init__(self, store, settings, password_provider, parent=None):
        super().__init__(parent)
        self.copy_icon = icon("copy", self.palette().buttonText().color().name())
        self.store = store
        self.settings = settings
        self.password_provider = password_provider
        self.paper = None
        self.root = ""
        self.conversation = "library:"
        self.available_papers = []
        self.source_paths = set()
        self.activity_label = None
        self.activity_toggle = None
        self.response_status = False
        self.quote = None
        self.job = None
        self.pending = None
        self.drafts = {}
        self.text_preparation = TextPreparation(store.library, self)
        self.text_preparation.updated.connect(self.text_progress)
        self.setObjectName("chatPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(300)
        self.setMaximumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 16)
        layout.setSpacing(14)
        row = QHBoxLayout()
        title = plain_label("Ask Anything")
        title.setObjectName("chatTitle")
        row.addWidget(title, 1)
        self.clear_button = QPushButton(objectName="iconButton")
        self.clear_button.setFixedSize(28, 28)
        self.clear_button.setAccessibleName("New conversation")
        self.clear_button.setToolTip("Clear chat")
        self.clear_button.clicked.connect(self.clear_chat)
        row.addWidget(self.clear_button)
        close = QPushButton(objectName="iconButton")
        self.close_button = close
        close.setFixedSize(28, 28)
        close.setAccessibleName("Close chat")
        close.clicked.connect(self.close_requested)
        row.addWidget(close)
        layout.addLayout(row)
        self.paper_label = plain_label("Choose a paper to start a conversation.")
        self.paper_label.setObjectName("chatPaper")
        self.paper_label.hide()
        self.models = QComboBox(objectName="modelPicker")
        self.models.setMinimumWidth(60)
        self.models.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.models.setAccessibleName("Chat model connection")
        self.models.currentIndexChanged.connect(self.model_changed)
        self.settings_button = QPushButton(objectName="iconButton")
        self.settings_button.setFixedSize(30, 30)
        self.settings_button.setAccessibleName("AI connections")
        self.settings_button.setToolTip("AI connections")
        self.settings_button.clicked.connect(self.settings_requested)
        # Connection settings stay in the header; the model lives in the composer.
        layout.itemAt(0).layout().insertWidget(2, self.settings_button)
        self.source_button = SourceButton()
        self.source_picker = SourcePicker(self.source_button, self)
        self.source_button.clicked.connect(self.open_sources)
        self.source_picker.changed.connect(self.set_sources)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        self.quote_card = QFrame(objectName="quoteCard")
        quote_layout = QVBoxLayout(self.quote_card)
        top = QHBoxLayout()
        self.quote_source = plain_label("")
        top.addWidget(self.quote_source, 1)
        remove = QPushButton("×")
        remove.setFixedWidth(30)
        remove.setAccessibleName("Remove selected quote")
        remove.clicked.connect(self.remove_quote)
        top.addWidget(remove)
        quote_layout.addLayout(top)
        self.quote_text = plain_label("")
        self.quote_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        quote_layout.addWidget(self.quote_text)
        self.quote_card.hide()
        layout.addWidget(self.quote_card)
        composer_card = QFrame(objectName="composerCard")
        composer_layout = QVBoxLayout(composer_card)
        composer_layout.setContentsMargins(10, 10, 10, 8)
        composer_layout.setSpacing(6)
        self.composer = Composer()
        self.composer.setObjectName("chatComposer")
        self.composer.setPlaceholderText("Ask anything…")
        self.composer.setAccessibleName("Ask a question")
        self.composer.submitted.connect(self.send)
        composer_layout.addWidget(self.composer)
        layout.addWidget(composer_card)
        self.status = plain_label("")
        self.status.setAccessibleName("Chat status")
        self.status.setObjectName("chatStatus")
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.setSpacing(7)
        row.addWidget(self.source_button)
        self.models.setFixedHeight(26)
        row.addWidget(self.models, 1)
        row.addStretch()
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.hide()
        row.addWidget(self.stop_button)
        self.send_button = QPushButton(objectName="sendButton")
        self.send_button.setAccessibleName("Send question")
        self.send_button.setToolTip("Send · Enter")
        self.send_button.setFixedSize(26, 26)
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        composer_layout.addLayout(row)
        self.refresh_connections()
        self.render()

    def set_theme(self, theme):
        for button, name in (
            (self.close_button, "close"),
            (self.clear_button, "plus"),
            (self.settings_button, "settings"),
        ):
            button.setIcon(icon(name, theme.muted))
            button.setIconSize(QSize(15, 15))
        self.send_button.setIcon(icon("send_up", theme.paper))
        self.send_button.setIconSize(QSize(15, 15))
        self.source_picker.set_theme(theme)
        self.model_changed()
        self.copy_icon = icon("copy", theme.muted)
        for button in self.scroll.findChildren(QPushButton, "copyMessage"):
            button.setIcon(self.copy_icon)

    def refresh_connections(self):
        active = self.models.currentData() or self.settings.value("ai/connection", "")
        self.connections = self.store.connections()
        self.models.blockSignals(True)
        self.models.clear()
        for connection in self.connections:
            self.models.addItem(connection.name, connection.id)
        self.models.setCurrentIndex(max(0, self.models.findData(active)))
        self.models.blockSignals(False)
        self.model_changed()
        if self.connections and not self.job:
            self.status.clear()
        self.update_controls()

    def current_connection(self):
        return next((c for c in self.connections if c.id == self.models.currentData()), None)

    def model_changed(self):
        connection = self.current_connection()
        if connection:
            self.settings.setValue("ai/connection", connection.id)
            self.models.setToolTip(connection.model + " · " + connection.region)
            self.models.setMaximumWidth(
                min(190, self.models.fontMetrics().horizontalAdvance(connection.name) + 25)
            )

    def selected_papers(self):
        available = {p.path: p for p in self.available_papers}
        if self.paper:
            available.setdefault(self.paper.path, self.paper)
        return [p for path, p in available.items() if path in self.source_paths]

    def set_library(self, root, papers):
        self.root = root
        self.available_papers = list(papers)
        valid = {p.path for p in papers}
        if self.source_paths - valid:
            self.source_paths &= valid
            if self.quote and not any(
                paper_id(path) == self.quote.get("paper_id") for path in self.source_paths
            ):
                self.quote = None
                self.show_quote()
            self.store.save_sources(self.conversation, self.source_paths)
            if self.job:
                self.stop()
        self.source_button.set_sources(self.selected_papers())
        self.update_controls()

    def open_sources(self):
        if self.job:
            return
        papers = self.available_papers or ([self.paper] if self.paper else [])
        required = [
            p.path for p in papers if self.quote and paper_id(p.path) == self.quote.get("paper_id")
        ]
        self.source_picker.open(
            papers, self.source_paths, self.paper.path if self.paper else "", required
        )

    def set_sources(self, paths):
        available = self.available_papers or ([self.paper] if self.paper else [])
        self.source_paths = set(paths) & {p.path for p in available}
        if self.quote:
            self.source_paths.update(
                p.path for p in available if paper_id(p.path) == self.quote.get("paper_id")
            )
        self.store.save_sources(self.conversation, self.source_paths)
        self.source_button.set_sources(self.selected_papers())
        self.update_controls()

    def set_paper(self, paper, preserve_conversation=False):
        key = (
            self.conversation
            if preserve_conversation
            else (paper.path if paper else "library:" + self.root)
        )
        if key == self.conversation and self.paper and paper and self.paper.path == paper.path:
            self.paper = paper
            self.source_button.set_sources(self.selected_papers())
            return
        self.source_picker.hide()
        if key != self.conversation:
            if not (self.pending and self.pending[0] == self.conversation):
                self.drafts[self.conversation] = (self.composer.toPlainText(), self.quote)
            if self.job:
                self.stop()
            self.conversation = key
            stored = self.store.sources(key)
            available = {p.path for p in self.available_papers}
            if paper:
                available.add(paper.path)
            self.source_paths = (
                set(stored) & available if stored is not None else {paper.path} if paper else set()
            )
            draft, self.quote = self.drafts.get(key, ("", None))
            self.composer.setPlainText(draft)
        self.paper = paper
        self.paper_label.setText("A conversation with your papers")
        self.source_button.set_sources(self.selected_papers())
        self.response_status = False
        self.status.clear()
        self.show_quote()
        self.render()
        self.update_controls()
        if paper:
            self.prepare_text()
        else:
            self.text_preparation.cancel()

    def prepare_text(self):
        if not self.paper:
            return None
        try:
            return self.text_preparation.open(
                self.paper.path, self.password_provider(self.paper.path)
            )
        except (OSError, ChatError):
            self.status.setText("This PDF is unavailable. Refresh the library or reopen it.")
            return None

    def text_progress(self, path, message):
        if (
            self.paper
            and self.paper.path == path
            and not self.job
            and not self.response_status
            and self.connections
        ):
            self.status.setText(message)

    def attach_quote(self, text, page):
        if not self.paper:
            return
        if len(text) > 12_000:
            self.status.setText("Select a shorter passage (up to 12,000 characters).")
            return
        if self.job:
            self.status.setText(
                "Stop or finish the current answer before adding another selection."
            )
            return
        self.quote = {
            "text": text,
            "page": page if page else None,
            "paper_id": paper_id(self.paper.path),
            "title": self.paper.title,
        }
        self.set_sources(self.source_paths | {self.paper.path})
        self.show_quote()
        self.composer.setFocus()

    def remove_quote(self):
        if not self.job:
            self.quote = None
            self.show_quote()

    def show_quote(self):
        self.quote_card.setVisible(bool(self.quote))
        if self.quote:
            self.quote_source.setText(
                self.quote.get("title", "Selected text")
                + (f" · p. {self.quote['page']}" if self.quote["page"] else " · abstract")
            )
            text = self.quote["text"]
            self.quote_text.setText(text[:280] + ("…" if len(text) > 280 else ""))
            self.quote_text.setToolTip(text)

    def render(self, pending=None):
        body = QWidget(objectName="chatMessages")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(18)
        turns = self.store.turns(self.conversation)
        self.activity_label = None
        self.activity_toggle = None
        if not turns and not pending:
            intro = plain_label("What would you like to explore?")
            intro.setObjectName("chatPrompt")
            layout.addWidget(intro)
            for prompt in [
                "Summarize the main contribution.",
                "Explain the method simply.",
                "What are the limitations?",
            ]:
                button = QPushButton(prompt)
                button.setObjectName("suggestion")
                button.clicked.connect(
                    lambda _checked=False, p=prompt: self.composer.setPlainText(p)
                )
                layout.addWidget(button)
            help_text = plain_label(
                "Select a passage in the PDF and choose Add to chat to ask about it."
            )
            help_text.setProperty("muted", True)
            layout.addWidget(help_text)
        for turn in turns + ([pending] if pending else []):
            self.message(layout, "YOU", turn["question"], turn.get("quote"))
            if turn.get("tools") or not turn.get("answer"):
                self.tool_card(layout, turn.get("tools", []), bool(turn.get("answer")), turn)
            if turn.get("answer"):
                self.message(
                    layout,
                    turn.get("connection", "ASSISTANT"),
                    turn["answer"],
                    pages=turn.get("pages", []),
                    sources=turn.get("sources", []),
                )
                detail = plain_label(turn.get("context", ""))
                detail.setProperty("muted", True)
                layout.addWidget(detail)

        layout.addStretch()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(body)
        QTimer.singleShot(0, self, self.scroll_bottom)
        QTimer.singleShot(50, self, self.scroll_bottom)

    def message(self, layout, role, text, quote=None, pages=None, sources=None):
        card = QFrame(objectName="userMessage" if role == "YOU" else "assistantMessage")
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 12, 12, 12)
        name = plain_label(role)
        name.setObjectName("messageRole")
        header = QHBoxLayout()
        header.addWidget(name, 1)
        copy = QPushButton(objectName="copyMessage")
        copy.setIcon(self.copy_icon)
        copy.setIconSize(QSize(15, 15))
        copy.setFixedSize(28, 28)
        copy.setToolTip("Copy the original Markdown, including LaTeX")
        copy.setAccessibleName("Copy message as Markdown")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
        header.addWidget(copy)
        box.addLayout(header)
        if quote:
            source = f"p. {quote['page']}" if quote.get("page") else "abstract"
            excerpt = plain_label(f"“{quote['text']}”\n— {quote.get('title', '')} {source}")
            excerpt.setObjectName("messageQuote")
            box.addWidget(excerpt)
        content = ChatText()
        content.setObjectName("chatText")
        content.setAccessibleName(f"{role} message")
        reference_numbers = {
            source["paper_id"]: index for index, source in enumerate(sources or [], 1)
        }
        verified = {
            (source["paper_id"], page)
            for source in sources or []
            for page in source.get("pages", [])
        }
        display_text = re.sub(
            r"\[(paper_[a-f0-9]{16}) p\.\s*(\d+)\]",
            lambda match: (
                f"[Source {reference_numbers[match[1]]} · p. {match[2]}]"
                if (match[1], int(match[2])) in verified
                else "[Unverified citation]"
            ),
            text,
        )
        content.setText(display_text)
        box.addWidget(content)
        cited = sorted(set(int(n) for n in re.findall(r"\[p\.\s*(\d+)\]", text)))
        allowed = set(pages or [])
        if cited and allowed:
            row = FlowLayout()
            for page in [p for p in cited if p in allowed][:8]:
                button = QPushButton(f"p. {page}")
                button.setToolTip("Check this citation in the PDF")
                button.clicked.connect(lambda _checked=False, p=page: self.open_legacy_page(p - 1))
                row.addWidget(button)
            box.addLayout(row)
        references = {source["paper_id"]: source for source in sources or []}
        cited_sources = re.findall(r"\[(paper_[a-f0-9]{16}) p\.\s*(\d+)\]", text)
        if cited_sources:
            row = FlowLayout()
            for identifier, page_text in dict.fromkeys(cited_sources):
                source, page = references.get(identifier), int(page_text)
                if not source or page not in source.get("pages", []):
                    continue
                label = self.fontMetrics().elidedText(
                    source["title"], Qt.TextElideMode.ElideRight, 130
                )
                button = QPushButton(f"{label} · p. {page}")
                button.setToolTip(f"{source['title']} · p. {page}")
                button.setAccessibleName(f"Open {source['title']}, page {page}")
                button.clicked.connect(
                    lambda _checked=False, path=source["path"], p=page: self.source_requested.emit(
                        path, p - 1
                    )
                )
                row.addWidget(button)
            box.addLayout(row)
        layout.addWidget(card)

    def open_legacy_page(self, page):
        if self.paper and self.paper.path == self.conversation:
            self.page_requested.emit(page)
        elif not self.conversation.startswith("library:"):
            self.source_requested.emit(self.conversation, page)

    def scroll_bottom(self):
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())

    def tool_card(self, layout, events, complete, turn):
        card = QFrame(objectName="toolActivity")
        box = QVBoxLayout(card)
        box.setContentsMargins(10, 8, 10, 8)
        toggle = QToolButton()
        toggle.setCheckable(True)
        toggle.setChecked(not complete)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.DownArrow if not complete else Qt.ArrowType.RightArrow)
        toggle.setText(f"Tool activity · {len(events)} calls" if complete else "Checking sources…")
        box.addWidget(toggle)
        detail = plain_label(self.activity_text(events))
        detail.setObjectName("toolActivityText")
        detail.setVisible(not complete)
        box.addWidget(detail)
        toggle.toggled.connect(detail.setVisible)
        toggle.toggled.connect(
            lambda open: toggle.setArrowType(
                Qt.ArrowType.DownArrow if open else Qt.ArrowType.RightArrow
            )
        )
        if complete and any(event["state"] in {"error", "partial"} for event in events):
            retry = QPushButton("Retry question")
            retry.setObjectName("retryPaperTools")
            retry.setEnabled(not self.job)
            retry.clicked.connect(lambda: self.retry_turn(turn))
            box.addWidget(retry)
        layout.addWidget(card)
        if not complete:
            self.activity_label, self.activity_toggle = detail, toggle

    def retry_turn(self, turn):
        if self.job:
            return
        paths = {source["path"] for source in turn.get("sources", [])}
        available = {p.path for p in self.available_papers}
        if paths - available:
            self.status.setText("A source is unavailable. Refresh the library before retrying.")
            return
        self.quote = turn.get("quote")
        self.set_sources(paths)
        self.composer.setPlainText(turn["question"])
        self.show_quote()
        self.send()

    @staticmethod
    def activity_text(events):
        marks = {"running": "◌", "done": "✓", "partial": "!", "error": "!"}
        return (
            "\n\n".join(
                f"{marks.get(event['state'], '·')} {event['label']}"
                + ("\n" + event["detail"] if event.get("detail") else "")
                for event in events
            )
            or "Waiting for the model to choose which sources to read…"
        )

    def tool_progress(self, event):
        if not self.pending or self.job.cancelled.is_set():
            return
        key, pending = self.pending
        events = pending.setdefault("tools", [])
        for index, previous in enumerate(events):
            if previous["id"] == event["id"]:
                events[index] = event
                break
        else:
            events.append(event)
        if self.conversation == key:
            self.status.setText(event["label"])
            if self.activity_label:
                self.activity_label.setText(self.activity_text(events))
                self.activity_toggle.setText("Tool activity")
                QTimer.singleShot(0, self, self.scroll_bottom)

    def update_controls(self):
        busy = self.job is not None
        self.send_button.setEnabled(
            bool((self.source_paths or self.store.connectors.get().enabled) and self.connections)
            and not busy
        )
        self.composer.setEnabled(not busy)
        self.models.setEnabled(not busy)
        self.source_button.setEnabled(not busy)
        self.settings_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy)
        self.quote_card.setEnabled(not busy)
        self.stop_button.setVisible(busy)
        self.send_button.setVisible(not busy)
        if not self.connections:
            self.status.setText("Add a Bedrock connection in Settings to start chatting.")

    def send(self):
        if self.job:
            return
        question = self.composer.toPlainText().strip()
        connection = self.current_connection()
        if not question:
            return
        if len(question) > 12_000:
            self.status.setText("Please keep your question under 12,000 characters.")
            return
        if not self.source_paths and not self.store.connectors.get().enabled:
            self.open_sources()
            self.status.setText("Choose papers to ask about.")
            return
        if not connection:
            self.settings_requested.emit()
            return
        try:
            connection = replace(connection)
            secrets = self.store.credentials(connection)
        except ChatError as error:
            self.status.setText(str(error))
            return
        key = self.conversation
        quote = dict(self.quote) if self.quote else None
        papers = self.selected_papers()
        history = self.store.turns(key)
        passwords = {p.path: self.password_provider(p.path) for p in papers}
        web_search = self.store.connectors.search if self.store.connectors.get().enabled else None
        pending = {
            "question": question,
            "quote": quote,
            "connection": connection.name,
            "model": connection.model,
            "tools": [],
        }

        def run(cancelled):
            tools = PaperTools(
                self.store.library,
                papers,
                cancelled,
                passwords,
                job.signals.progress.emit,
                web_search,
            )
            if quote and quote.get("page"):
                tools.citations.add((quote["paper_id"], quote["page"]))
            for turn in history[-8:]:
                for source in turn.get("sources", []):
                    if source["paper_id"] in tools.papers:
                        tools.citations.update((source["paper_id"], p) for p in source["pages"])
            body = paper_request_body(connection, question, tools, quote, history)
            answer, usage = paper_reply(connection, secrets, body, tools)
            warm_markdown(answer, cancelled)
            return {
                **pending,
                "answer": answer,
                "tools": tools.events,
                "context": f"{len(papers)} sources · {len(tools.events)} tool calls",
                "sources": tools.references(),
                "usage": usage,
            }

        self.response_status = True
        self.pending = (key, pending)
        self.drafts[key] = (self.composer.toPlainText(), quote)
        job = self.job = Job(run)
        job.signals.done.connect(self.finished)
        job.signals.progress.connect(self.tool_progress)
        self.source_picker.hide()
        self.composer.clear()
        self.quote = None
        self.show_quote()
        self.update_controls()
        self.status.setText("Waiting for the model…")
        self.render(pending)
        QThreadPool.globalInstance().start(job)

    def stop(self):
        if self.job:
            self.job.cancelled.set()
            self.status.setText("Stopping… waiting for the current request to return.")
            self.stop_button.setEnabled(False)

    def finished(self, result, error):
        path, _pending = self.pending
        cancelled = self.job.cancelled.is_set()
        self.job = None
        self.pending = None
        self.stop_button.setEnabled(True)
        current = self.conversation == path
        if not error and not cancelled:
            self.store.append(path, result)
            self.drafts.pop(path, None)
            if current:
                self.composer.clear()
                self.quote = None
                self.show_quote()
                self.status.setText(result["context"])
        elif current:
            draft, self.quote = self.drafts.get(path, (_pending["question"], _pending["quote"]))
            self.composer.setPlainText(draft)
            self.show_quote()
            self.status.setText(
                "Stopped. Your question is ready to edit or retry."
                if cancelled or error == "Cancelled"
                else error
            )
        self.render()
        self.update_controls()
        self.idle.emit()

    def clear_chat(self):
        if (
            not self.job
            and QMessageBox.question(
                self,
                "Clear this conversation?",
                "Delete this conversation's saved chat history from this device?",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.store.clear(self.conversation)
            self.quote = None
            self.composer.clear()
            self.drafts.pop(self.conversation, None)
            self.set_sources({self.paper.path} if self.paper else set())
            self.show_quote()
            self.render()
            self.status.clear()

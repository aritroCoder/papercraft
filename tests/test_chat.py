import json
from threading import Event

import pytest
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QTextCursor

from papercraft.ai import ChatStore, Connection
from papercraft.indexing import index_folder
from papercraft.reader import Reader
from papercraft.settings import ConnectionSettings
from papercraft.themes import THEMES
from papercraft.window import MainWindow


def window_with_papers(qtbot, library, tmp_path, make_pdf):
    root = tmp_path / "papers"
    make_pdf(root / "a.pdf", title="A memory paper")
    make_pdf(root / "b.pdf", title="B different paper")
    index_folder(library, root)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(root))
    store = ChatStore(library)
    store.save_connection(Connection(name="Test deployment", model="test.model"))
    window = MainWindow(library, settings, auto_index=False, chat_store=store)
    qtbot.addWidget(window)
    window.show()
    window.chat_button.click()
    return window


def test_chat_send_quote_citation_and_history(qtbot, library, tmp_path, make_pdf, monkeypatch):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    captured = []

    def reply(connection, secrets, body):
        captured.append(body)
        return "The memory improves retrieval [p. 1]. <b>literal text</b>", {"outputTokens": 12}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    window.add_to_chat("A precise selected passage", 1)
    window.chat.composer.setPlainText("How does it work?")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    source = json.loads(captured[0]["messages"][-1]["content"][0]["text"].split("\n", 1)[1])
    assert source["selected_quote"] == {"text": "A precise selected passage", "page": 1}
    first = window.current.path
    turns = window.chat_store.turns(first)
    assert len(turns) == 1
    assert turns[0]["model"] == "test.model"
    assert not window.chat.composer.toPlainText()
    window.open_citation(0)
    assert window.stack.currentWidget() is window.reader
    window.paper_list.setCurrentRow(1)
    assert not window.chat_store.turns(window.current.path)
    window.paper_list.setCurrentRow(0)
    assert len(window.chat_store.turns(first)) == 1
    for theme in THEMES:
        window.set_theme(theme)
        assert window.chat.isVisible()


def test_switch_papers_cancels_response_and_preserves_draft(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    started, release = Event(), Event()

    def reply(*_args):
        started.set()
        assert release.wait(5)
        return "Wrong paper answer", {}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    first = window.current.path
    window.chat.composer.setPlainText("My first draft")
    window.chat.send()
    qtbot.waitUntil(started.is_set)
    window.paper_list.setCurrentRow(1)
    release.set()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert not window.chat_store.turns(first)
    assert not window.chat_store.turns(window.current.path)
    window.paper_list.setCurrentRow(0)
    assert window.chat.composer.toPlainText() == "My first draft"


@pytest.mark.parametrize("submit", ["enter", "button"])
def test_send_clears_composer_before_response(
    qtbot, library, tmp_path, make_pdf, monkeypatch, submit
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    release = Event()

    def reply(*_args):
        assert release.wait(5)
        return "Answer", {}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    window.chat.composer.setPlainText("Explain the paper")
    try:
        if submit == "enter":
            qtbot.keyClick(window.chat.composer, Qt.Key.Key_Return)
        else:
            window.chat.send_button.click()
        assert window.chat.job is not None
        assert not window.chat.composer.toPlainText()
        assert window.chat.pending[1]["question"] == "Explain the paper"
    finally:
        release.set()
        qtbot.waitUntil(lambda: window.chat.job is None)
    assert not window.chat.composer.toPlainText()
    assert window.chat_store.turns(window.current.path)[0]["question"] == "Explain the paper"


def test_selection_only_sends_no_other_paper_text(qtbot, library, tmp_path, make_pdf, monkeypatch):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    window.chat_store.append(
        window.current.path,
        {"question": "old", "answer": "oldanswer", "quote": {"text": "oldquote", "page": 2}},
    )
    captured = []

    def reply(_connection, _secrets, body):
        captured.append(body)
        return "Selected answer", {}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    window.add_to_chat("Only this exact text", 1)
    window.chat.scope.setCurrentText("Selection only")
    window.chat.composer.setPlainText("Explain")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert len(captured[0]["messages"]) == 1
    source = json.loads(captured[0]["messages"][0]["content"][0]["text"].split("\n", 1)[1])
    assert source["paper_passages"] == []
    assert source["selected_quote"]["text"] == "Only this exact text"


def test_settings_save_session_credentials_and_validation(qtbot, library):
    store = ChatStore(library)
    dialog = ConnectionSettings(store)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.auth.setCurrentIndex(dialog.auth.findData("api_key"))
    dialog.model.setCurrentText("any-provider.model-id")
    dialog.session_only.setChecked(True)
    dialog.secret_fields["api_key"].setText("test-only-api-key")
    dialog.additional.setPlainText("[]")
    assert not dialog.save()
    assert not store.connections()
    dialog.additional.setPlainText('{"top_k": 40}')
    assert dialog.save()
    connection = store.connections()[0]
    assert connection.temperature is None
    assert connection.session_only
    assert store.credentials(connection)["api_key"] == "test-only-api-key"
    field = dialog.secret_fields["api_key"]
    assert field.text() == "test-only-api-key"
    assert field.displayText() and "test-only-api-key" not in field.displayText()
    dialog.name.setText("Renamed connection")
    assert dialog.save()
    assert store.credentials(store.connections()[0])["api_key"] == "test-only-api-key"


@pytest.mark.parametrize("zoom,page", [("Fit width", 0), ("Fit page", 1), ("150%", 2)])
def test_pdf_drag_selection_tracks_zoom_and_scrolling(qtbot, tmp_path, make_pdf, zoom, page):
    reader = Reader()
    qtbot.addWidget(reader)
    reader.resize(850, 700)
    reader.show()
    path = make_pdf(tmp_path / "select.pdf")
    reader.open(str(path))
    reader.zoom.setCurrentText(zoom)
    reader.jump(page)
    qtbot.wait(30)
    view = reader.view
    # Known first line baseline y=780 in the reportlab fixture, measured in PDF points.
    page_height = reader.document.pagePointSize(page).height()
    rect, scale = view.viewport_page(page)
    start = rect.topLeft() + QPointF(50, page_height - 783) * scale
    end = rect.topLeft() + QPointF(240, page_height - 783) * scale
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start.toPoint())
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end.toPoint())
    assert "contextual memory" in view.selected_text()
    assert reader.add_quote.isEnabled()
    with qtbot.waitSignal(reader.quote_selected) as signal:
        reader.add_quote.click()
    assert signal.args[1] == page + 1
    # Render the highlight overlay too; catches polygon/painter API errors.
    assert not reader.grab().isNull()


def test_abstract_selection_can_be_attached(qtbot, library, tmp_path, make_pdf):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    cursor = window.abstract_label.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    window.abstract_label.setTextCursor(cursor)
    window.add_to_chat(cursor.selectedText(), 0)
    assert window.chat.quote["page"] is None
    assert "compact memory" in window.chat.quote["text"]


def test_error_keeps_quote_and_question_for_retry(qtbot, library, tmp_path, make_pdf, monkeypatch):
    from papercraft.ai import ChatError

    window = window_with_papers(qtbot, library, tmp_path, make_pdf)

    def reply(*_args):
        raise ChatError("Model access denied. Update Settings.")

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    window.add_to_chat("Keep my selection", 1)
    window.chat.composer.setPlainText("Keep my question")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert "access denied" in window.chat.status.text()
    assert window.chat.quote["text"] == "Keep my selection"
    assert window.chat.composer.toPlainText() == "Keep my question"
    assert window.chat.send_button.isEnabled()
    assert not window.chat_store.turns(window.current.path)


def test_catalog_loading_does_not_save_an_unfinished_connection(qtbot, library, monkeypatch):
    store = ChatStore(library)
    dialog = ConnectionSettings(store)
    qtbot.addWidget(dialog)
    dialog.show()
    monkeypatch.setattr(
        "papercraft.settings.discover_models",
        lambda *_args: [("provider-a.chat", "Provider A"), ("provider-b.chat", "Provider B")],
    )
    dialog.discover()
    qtbot.waitUntil(lambda: dialog.job is None)
    assert dialog.model.count() == 2
    assert not store.connections()
    dialog.model.setCurrentIndex(1)
    assert dialog.save()
    assert store.connections()[0].model == "provider-b.chat"


def test_model_markdown_and_math_render_and_copy(qtbot, library, tmp_path, make_pdf, monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton

    from papercraft.rich_text import ChatText

    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    answer = r"**Attention** uses $QK^T$ with scaling $\frac{1}{\sqrt{d_k}}$ [p. 1]."
    monkeypatch.setattr("papercraft.chat.bedrock_reply", lambda *_args: (answer, {}))
    window.chat.composer.setPlainText("Explain the equation")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    rendered = next(w for w in window.chat.findChildren(ChatText) if w.source == answer)
    assert len(rendered.equations) == 2 and not rendered.math_errors
    assert window.chat_store.turns(window.current.path)[0]["answer"] == answer
    copy = rendered.parentWidget().findChild(QPushButton, "copyMessage")
    copy.click()
    assert QApplication.clipboard().text() == answer


@pytest.mark.parametrize("busy", [False, True])
def test_refresh_losing_filtered_paper_clears_chat_and_reader(
    qtbot, library, tmp_path, make_pdf, monkeypatch, busy
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    removed = window.current.path
    remaining = next(p.path for p in window.all_papers if p.path != removed)
    window.search.setText(window.current.title)
    window.read_paper()
    window.notes_button.setChecked(True)
    window.notes_edit.setPlainText("Preserve the removed paper's pending notes")
    window.bookmark_button.setChecked(True)
    window.add_to_chat("Keep this quote with the original paper", 1)
    window.chat.composer.setPlainText("Keep my draft")
    started, release = Event(), Event()

    def reply(*_args):
        started.set()
        assert release.wait(5)
        return "A response that must be discarded", {}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", reply)
    try:
        if busy:
            window.chat.send()
            qtbot.waitUntil(started.is_set)
        # The indexer's membership reconciliation after a file disappears. This also
        # exercises open PDFs on systems that prevent deleting an open file directly.
        library.reconcile(window.root, {remaining})
        window.reload_library()
        assert len(window.all_papers) == 1 and window.paper_list.count() == 0
        assert window.current is None and window.chat.paper is None
        assert window.reader.path == ""
        assert window.stack.currentWidget() is window.empty
        assert window.empty_title.text() == "No matching papers."
        assert not window.bookmark_button.isEnabled()
        assert not window.bookmark_button.isChecked()
        assert not window.read_button.isEnabled()
        assert not window.notes_button.isEnabled()
        assert not window.notes_panel.isVisible()
        assert not window.notes_edit.toPlainText()
        assert not window.chat.send_button.isEnabled()
        assert not window.chat.composer.isEnabled()
        assert window.chat.quote is None
        assert window.chat.drafts[removed][0] == "Keep my draft"
        assert library.get(removed).notes == "Preserve the removed paper's pending notes"
        if busy:
            assert window.chat.job.cancelled.is_set()
    finally:
        release.set()
        if busy:
            qtbot.waitUntil(lambda: window.chat.job is None)
    assert not window.chat_store.turns(removed)
    window.search.clear()
    assert window.current.path == remaining and window.chat.paper.path == remaining
    assert window.read_button.isEnabled() and window.chat.send_button.isEnabled()
    assert not window.chat.composer.toPlainText()


@pytest.mark.parametrize("temperature", [0.0, 0.3])
def test_explicit_default_temperature_removes_override_from_saved_test_requests(
    qtbot, library, monkeypatch, temperature
):
    captured = []

    def reply(connection, _secrets, body):
        captured.append((connection.temperature, body["inferenceConfig"]))
        return "OK", {}

    monkeypatch.setattr("papercraft.settings.bedrock_reply", reply)
    store = ChatStore(library)
    panel = ConnectionSettings(store)
    qtbot.addWidget(panel)
    panel.show()
    panel.model.setCurrentText("test.model")
    assert panel.temperature_mode.currentText() == "Model default"
    panel.temperature_mode.setCurrentIndex(1)
    panel.temperature.setValue(temperature)
    panel.test_connection()
    qtbot.waitUntil(lambda: panel.job is None)
    assert captured[-1][0] == temperature
    assert captured[-1][1]["temperature"] == temperature
    assert panel.temperature_mode.currentText() == "Custom value"
    panel.temperature_mode.setCurrentIndex(0)
    assert not panel.temperature.isVisible()
    panel.test_connection()
    qtbot.waitUntil(lambda: panel.job is None)
    assert captured[-1][0] is None
    assert "temperature" not in captured[-1][1]
    reopened = ConnectionSettings(store)
    qtbot.addWidget(reopened)
    assert reopened.temperature_mode.currentText() == "Model default"
    assert store.connections()[0].temperature is None

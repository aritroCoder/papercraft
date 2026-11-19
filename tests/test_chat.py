import copy
import json
from threading import Event

import pytest
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QTextCursor

from papercraft.ai import ChatStore, Connection
from papercraft.indexing import index_folder
from papercraft.paper_tools import paper_id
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

    def reply(connection, secrets, body, _tools):
        captured.append(body)
        return "The memory improves retrieval [p. 1]. <b>literal text</b>", {"outputTokens": 12}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    window.add_to_chat("A precise selected passage", 1)
    window.chat.composer.setPlainText("How does it work?")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    source = json.loads(captured[0]["messages"][-1]["content"][0]["text"].split("\n", 1)[1])
    assert source["selected_quote"]["text"] == "A precise selected passage"
    assert source["selected_quote"]["page"] == 1
    assert source["selected_quote"]["paper_id"].startswith("paper_")
    assert source["selected_papers"]["total"] == 1
    assert "paper_passages" not in source
    first = window.chat.conversation
    turns = window.chat_store.turns(first)
    assert len(turns) == 1
    assert turns[0]["model"] == "test.model"
    assert not window.chat.composer.toPlainText()
    window.open_citation(0)
    assert window.stack.currentWidget() is window.reader
    window.paper_list.setCurrentRow(1)
    assert window.chat.conversation == first
    assert len(window.chat_store.turns(first)) == 1
    window.paper_list.setCurrentRow(0)
    assert len(window.chat_store.turns(first)) == 1
    for theme in THEMES:
        window.set_theme(theme)
        assert window.chat.isVisible()


@pytest.mark.parametrize("select_focus", [False, True])
def test_chat_reads_local_library_with_or_without_focus(
    qtbot, library, tmp_path, make_pdf, monkeypatch, select_focus
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    chat = window.chat
    focus, target = window.all_papers
    chat.set_sources({focus.path} if select_focus else set())
    identifier = paper_id(target.path)
    responses = []

    def converse(_connection, _secrets, _operation, body):
        step = len(responses)
        responses.append(copy.deepcopy(body))
        if step == 0:
            content = [
                {
                    "toolUse": {
                        "toolUseId": "find",
                        "name": "list_papers",
                        "input": {"query": "different"},
                    }
                }
            ]
        elif step == 1:
            content = [
                {
                    "toolUse": {
                        "toolUseId": "read",
                        "name": "read_paper",
                        "input": {"paper_id": identifier, "page": 1},
                    }
                }
            ]
        else:
            content = [{"text": f"The paper discusses retrieval [{identifier} p. 1]."}]
        return {"output": {"message": {"role": "assistant", "content": content}}}

    monkeypatch.setattr("papercraft.paper_tools.aws_call", converse)
    chat.composer.setPlainText("What does the different paper say?")
    chat.send()
    qtbot.waitUntil(lambda: chat.job is None)

    source_text = responses[0]["messages"][-1]["content"][0]["text"]
    context = json.loads(source_text.split("\n", 1)[1])
    assert context["local_library"] == {"total": 2}
    assert [p["paper_id"] for p in context["selected_papers"]["papers"]] == (
        [paper_id(focus.path)] if select_focus else []
    )
    assert target.title not in source_text
    found = responses[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
    assert [(p["paper_id"], p["selected"]) for p in found["papers"]] == [(identifier, False)]
    read = responses[2]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
    assert target.title in read["text"]
    turn = chat.store.turns(chat.conversation)[0]
    assert turn["selected_source_paths"] == ([focus.path] if select_focus else [])
    assert [s["pages"] for s in turn["sources"] if s["paper_id"] == identifier] == [[1]]


def test_switch_papers_preserves_running_global_conversation(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    started, release = Event(), Event()

    def reply(*_args):
        started.set()
        assert release.wait(5)
        return "Wrong paper answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    first = window.chat.conversation
    window.chat.composer.setPlainText("My first draft")
    window.chat.send()
    qtbot.waitUntil(started.is_set)
    window.paper_list.setCurrentRow(1)
    release.set()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert len(window.chat_store.turns(first)) == 1
    assert window.chat_store.turns(first)[0]["answer"] == "Wrong paper answer"
    assert window.chat.conversation == first
    window.paper_list.setCurrentRow(0)
    assert not window.chat.composer.toPlainText()


@pytest.mark.parametrize("submit", ["enter", "button"])
def test_send_clears_composer_before_response(
    qtbot, library, tmp_path, make_pdf, monkeypatch, submit
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    release = Event()

    def reply(*_args):
        assert release.wait(5)
        return "Answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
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
    assert window.chat_store.turns(window.chat.conversation)[0]["question"] == "Explain the paper"


def test_selection_includes_reference_and_tools_without_preloading_text(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    window.chat_store.append(
        window.chat.conversation,
        {"question": "old", "answer": "oldanswer", "quote": {"text": "oldquote", "page": 2}},
    )
    captured = []

    def reply(_connection, _secrets, body, _tools):
        captured.append(body)
        return "Selected answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    window.add_to_chat("Only this exact text", 1)
    window.chat.composer.setPlainText("Explain")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert len(captured[0]["messages"]) == 3
    assert "toolConfig" in captured[0]
    source = json.loads(captured[0]["messages"][-1]["content"][0]["text"].split("\n", 1)[1])
    assert "paper_passages" not in source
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
    assert dialog.max_iterations.value() == 20
    dialog.max_iterations.setValue(35)
    dialog.additional.setPlainText('{"top_k": 40}')
    assert dialog.save()
    connection = store.connections()[0]
    assert connection.temperature is None
    assert connection.max_iterations == 35
    reopened = ConnectionSettings(store)
    qtbot.addWidget(reopened)
    assert reopened.max_iterations.value() == 35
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

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    window.add_to_chat("Keep my selection", 1)
    window.chat.composer.setPlainText("Keep my question")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    assert "access denied" in window.chat.status.text()
    assert window.chat.quote["text"] == "Keep my selection"
    assert window.chat.composer.toPlainText() == "Keep my question"
    assert window.chat.send_button.isEnabled()
    assert window.chat_store.turns(window.chat.conversation)[0]["state"] == "error"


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
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_args: (answer, {}))
    window.chat.composer.setPlainText("Explain the equation")
    window.chat.send()
    qtbot.waitUntil(lambda: window.chat.job is None)
    rendered = next(w for w in window.chat.findChildren(ChatText) if w.source == answer)
    assert len(rendered.equations) == 2 and not rendered.math_errors
    assert window.chat_store.turns(window.chat.conversation)[0]["answer"] == answer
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

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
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
        assert window.chat.send_button.isEnabled() is not busy
        assert window.chat.composer.isEnabled() is not busy
        if not busy:
            assert window.chat.quote is None
            assert window.chat.composer.toPlainText() == "Keep my draft"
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
    assert window.chat.composer.toPlainText() == "Keep my draft"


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


@pytest.mark.parametrize("theme", THEMES)
def test_composer_dropup_selection_and_persistence(qtbot, library, tmp_path, make_pdf, theme):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QFrame

    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    window.set_theme(theme)
    panel = window.chat
    first = window.current.path
    assert panel.source_paths == {first}
    assert panel.source_button.parentWidget().objectName() == "composerCard"
    panel.source_button.click()
    picker = panel.source_picker
    qtbot.waitUntil(picker.isVisible)
    assert picker.y() + picker.height() <= panel.source_button.mapToGlobal(QPoint(0, 0)).y()
    assert picker.list.count() == 2
    picker.select_all()
    assert picker.isVisible() and len(panel.source_paths) == 2
    assert panel.source_button.text() == "2 papers"
    assert set(panel.store.sources(panel.conversation)) == panel.source_paths
    picker.search.setText("B different")
    assert picker.list.count() == 1
    qtbot.keyClick(picker.search, Qt.Key.Key_Escape)
    assert not picker.isVisible()
    panel.source_button.click()
    picker.close_picker()
    assert not picker.isVisible()
    # Changing themes must leave drafts and sources intact.
    panel.composer.setPlainText("Keep my draft")
    window.set_theme("Still")
    assert len(panel.source_paths) == 2 and panel.composer.toPlainText() == "Keep my draft"
    window.paper_list.setCurrentRow(1)
    assert len(panel.source_paths) == 2
    window.paper_list.setCurrentRow(0)
    assert len(panel.source_paths) == 2
    panel.set_paper(None)
    assert len(panel.source_paths) == 2
    panel.source_button.click()
    picker.select_all()
    assert panel.send_button.isEnabled()
    picker.clear_sources()
    assert panel.source_button.text() == "+" and panel.send_button.isEnabled()
    assert not panel.findChildren(QFrame, "sourceBar")
    picker.close_picker()


def test_quote_keeps_paper_reference_without_context_mode(qtbot, library, tmp_path, make_pdf):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    panel.set_sources(set())
    window.add_to_chat("Selected argument", 2)
    assert panel.source_paths == {window.current.path}
    panel.open_sources()
    panel.source_picker.clear_sources()
    assert panel.source_paths == {window.current.path}
    panel.source_picker.close_picker()
    panel.remove_quote()
    panel.open_sources()
    panel.source_picker.clear_sources()
    assert not panel.source_paths
    panel.source_picker.close_picker()
    assert not hasattr(panel, "scope")


def test_multi_paper_tool_progress_and_citation_preserve_conversation(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    import copy

    from PySide6.QtWidgets import QPushButton

    from papercraft.paper_tools import paper_id

    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    key = panel.conversation
    papers = window.all_papers
    panel.set_sources({p.path for p in papers})
    selected_ids = [paper_id(p.path) for p in papers]
    captured = []
    waiting, release = Event(), Event()

    def converse(_connection, _secrets, _operation, body):
        captured.append(copy.deepcopy(body))
        if len(captured) == 1:
            content = [
                {
                    "toolUse": {
                        "toolUseId": f"read-{i}",
                        "name": "read_paper",
                        "input": {"paper_id": identifier, "page": 1},
                    }
                }
                for i, identifier in enumerate(selected_ids)
            ]
        else:
            waiting.set()
            assert release.wait(5)
            content = [
                {
                    "text": f"Compared [{selected_ids[0]} p. 1] and "
                    f"[{selected_ids[1]} p. 1]. Unread page [{selected_ids[1]} p. 3]."
                }
            ]
        return {"output": {"message": {"role": "assistant", "content": content}}}

    monkeypatch.setattr("papercraft.paper_tools.aws_call", converse)
    panel.composer.setPlainText("Compare both papers")
    panel.send()
    try:
        qtbot.waitUntil(waiting.is_set)
        qtbot.waitUntil(lambda: panel.activity_label and "✓" in panel.activity_label.text())
        assert "Reading" in panel.activity_label.text()
        assert not panel.source_button.isEnabled()
        assert "compact memory" not in json.dumps(captured[0])
        assert "compact memory" in json.dumps(captured[1])
    finally:
        release.set()
        qtbot.waitUntil(lambda: panel.job is None)
    turn = panel.store.turns(key)[0]
    assert len(turn["tools"]) == 2
    assert all(s["pages"] == [1] for s in turn["sources"])
    citations = [
        b for b in panel.scroll.findChildren(QPushButton) if b.accessibleName().startswith("Open ")
    ]
    assert len(citations) == 2  # No navigable citation to the unread third page.
    citations[1].click()
    assert window.reader.path == papers[1].path
    assert panel.paper.path == papers[1].path
    assert panel.conversation == key and len(panel.store.turns(key)) == 1
    assert panel.source_paths == {p.path for p in papers}
    assert (
        "Compare both papers"
        in panel.scroll.widget()
        .findChildren(__import__("papercraft.rich_text", fromlist=["ChatText"]).ChatText)[0]
        .source
    )


def test_tool_error_is_visible_and_question_can_be_retried(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    from papercraft.paper_tools import paper_id

    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    calls = []

    def converse(_connection, _secrets, _operation, body):
        calls.append(body)
        if len(calls) == 1:
            content = [
                {
                    "toolUse": {
                        "toolUseId": "bad-page",
                        "name": "read_paper",
                        "input": {"paper_id": paper_id(window.current.path), "page": 999},
                    }
                }
            ]
        else:
            content = [{"text": "I could not check that page."}]
        return {"output": {"message": {"role": "assistant", "content": content}}}

    monkeypatch.setattr("papercraft.paper_tools.aws_call", converse)
    panel.composer.setPlainText("Check the evidence")
    panel.send()
    qtbot.waitUntil(lambda: panel.job is None)
    turn = panel.store.turns(panel.conversation)[0]
    assert turn["tools"][0]["state"] == "error"
    assert "outside" in turn["tools"][0]["detail"]
    assert turn["sources"][0]["pages"] == []


@pytest.mark.parametrize("legacy", [False, True])
def test_retry_question_retains_original_sources(
    qtbot, library, tmp_path, make_pdf, monkeypatch, legacy
):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    papers = window.all_papers
    panel.set_sources({papers[0].path})
    turn = {
        "question": "Retry the comparison",
        "quote": None,
        "sources": [
            {"path": p.path, "paper_id": paper_id(p.path), "title": p.title, "pages": []}
            for p in papers
        ],
    }
    if not legacy:
        turn["selected_source_paths"] = [papers[1].path]
    seen = []

    def reply(_connection, _secrets, _body, tools):
        seen.append(set(tools.selected_papers))
        assert set(tools.papers) == {paper_id(p.path) for p in papers}
        return "Retried", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    panel.retry_turn(turn)
    qtbot.waitUntil(lambda: panel.job is None)
    assert seen == [{paper_id(p.path) for p in (papers if legacy else papers[1:])}]
    assert panel.store.turns(panel.conversation)[0]["question"] == turn["question"]


def test_compact_picker_row_and_keyboard_interaction(qtbot, library, tmp_path, make_pdf):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    panel.set_sources(set())
    panel.open_sources()
    picker = panel.source_picker
    qtbot.keyClick(picker.search, Qt.Key.Key_Down)
    assert picker.list.currentRow() == 0
    qtbot.keyClick(picker.list, Qt.Key.Key_Space)
    assert len(panel.source_paths) == 1 and picker.isVisible()
    qtbot.keyClick(picker.list, Qt.Key.Key_Return)
    assert not panel.source_paths and picker.isVisible()
    item = picker.list.item(1)
    qtbot.mouseClick(
        picker.list.viewport(),
        Qt.MouseButton.LeftButton,
        pos=picker.list.visualItemRect(item).center(),
    )
    assert panel.source_paths == {item.data(Qt.ItemDataRole.UserRole)}
    qtbot.keyClick(picker.list, Qt.Key.Key_Escape)
    assert not picker.isVisible()
    window.add_to_chat("Selected evidence", 1)
    panel.open_sources()
    required = next(
        picker.list.item(i)
        for i in range(picker.list.count())
        if picker.list.item(i).data(Qt.ItemDataRole.UserRole + 2)
    )
    assert not required.flags() & Qt.ItemFlag.ItemIsEnabled
    assert "passage" in required.data(Qt.ItemDataRole.AccessibleDescriptionRole)
    picker.close_picker()


@pytest.mark.parametrize("width", [320, 420, 560])
def test_compact_composer_size_and_growth(qtbot, library, tmp_path, make_pdf, width):
    window = window_with_papers(qtbot, library, tmp_path, make_pdf)
    panel = window.chat
    panel.setFixedWidth(width)
    panel.composer.clear()
    qtbot.waitUntil(lambda: panel.composer.height() == 54)
    card = panel.source_button.parentWidget()
    assert 95 <= card.height() <= 112
    assert panel.models.parentWidget() is card
    assert panel.source_button.geometry().right() < panel.models.geometry().left()
    assert panel.models.geometry().right() < panel.send_button.geometry().left()
    panel.composer.setPlainText("One line\n" * 10)
    qtbot.waitUntil(lambda: panel.composer.height() == 130)
    qtbot.waitUntil(lambda: card.height() > 160)
    panel.composer.clear()
    qtbot.waitUntil(lambda: panel.composer.height() == 54)


def test_context_controls_have_readable_secondary_colors():
    from PySide6.QtGui import QColor

    from papercraft.themes import context_muted

    def lum(value):
        color = QColor(value)
        rgb = [color.redF(), color.greenF(), color.blueF()]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))

    for theme in THEMES.values():
        dark, light = sorted([lum(context_muted(theme)), lum(theme.paper)])
        assert (light + 0.05) / (dark + 0.05) >= 4.5

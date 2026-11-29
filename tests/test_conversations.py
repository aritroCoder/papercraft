import json
import sqlite3
from threading import Event

from PySide6.QtCore import QDate, QDateTime, QLocale, QSettings, Qt, QTime
from PySide6.QtWidgets import QPushButton

from papercraft.ai import ChatError, ChatStore, Connection
from papercraft.chat import ChatPanel
from papercraft.conversations import ACTIVE_CHAT, CHAT_ID, PREVIEW, TIMESTAMP, TemporaryChatStore
from papercraft.rich_text import ChatText
from papercraft.settings import ConnectionSettings


def panel_for(qtbot, library, tmp_path):
    store = ChatStore(library)
    connection = Connection(name="Research", model="response.model")
    store.save_connection(connection)
    settings = QSettings(str(tmp_path / "chats.ini"), QSettings.Format.IniFormat)
    panel = ChatPanel(store, settings, lambda _path: "")
    panel.resize(420, 800)
    qtbot.addWidget(panel)
    panel.show()
    return panel


def test_migrates_legacy_conversations_once_without_losing_sources(library):
    store = ChatStore(library)
    store.append("/first.pdf", {"question": "First question", "answer": "First answer"})
    store.append("library:/second", {"question": "Second question", "answer": "Second answer"})
    store.save_sources("/first.pdf", ["/first.pdf", "/another.pdf"])
    recovered = ChatStore(library)
    assert {c["id"] for c in recovered.conversations()} == {"/first.pdf", "library:/second"}
    assert recovered.conversation("/first.pdf")["title"] == "First question"
    assert recovered.sources("/first.pdf") == ["/another.pdf", "/first.pdf"]
    recovered.rename_conversation("/first.pdf", "My title")
    again = ChatStore(library)
    assert len(again.conversations()) == 2
    assert again.conversation("/first.pdf")["title"] == "My title"
    assert again.turns("library:/second")[0]["answer"] == "Second answer"


def test_new_chat_and_restart_preserve_draft_and_rich_context(qtbot, library, tmp_path):
    panel = panel_for(qtbot, library, tmp_path)
    first = panel.conversation
    panel.follow_up(
        {"text": "A claim", "markdown": "**A claim**"},
        False,
        {"conversation_id": first, "message_index": 0, "role": "assistant"},
    )
    panel.composer.setPlainText("My follow-up")
    panel.clear_chat()
    assert panel.conversation != first
    assert not panel.composer.toPlainText() and panel.quote is None
    assert panel.store.conversation(first)["draft"] == "My follow-up"
    panel.select_conversation(first)
    assert panel.composer.toPlainText() == "My follow-up"
    assert panel.quote["markdown"] == "**A claim**"
    reopened = ChatPanel(ChatStore(library), panel.settings, lambda _path: "")
    qtbot.addWidget(reopened)
    assert reopened.conversation == first
    assert reopened.composer.toPlainText() == "My follow-up"
    assert reopened.quote["text"] == "A claim"


def test_history_replaces_thread_and_keeps_a_saved_draft(qtbot, library, tmp_path):
    panel = panel_for(qtbot, library, tmp_path)
    first = panel.conversation
    panel.store.rename_conversation(first, "Saved research")
    panel.store.append(first, {"question": "First question", "answer": "Prior evidence"})
    panel.store.append(first, {"question": "Unique question", "answer": "Evidence"})
    panel.composer.setPlainText("Saved draft")
    panel.clear_chat()
    panel.history_button.click()
    history = panel.history
    assert history.isVisible() and not history.isWindow()
    assert history.geometry() == panel.thread.geometry()
    assert not panel.composer.isVisible()
    history.search.setText("Prior evidence")
    assert history.list.count() == 2  # Date heading and one match.
    row = history.list.item(1)
    assert row.icon().isNull()
    assert row.data(PREVIEW) == "Unique question"
    qtbot.keyClick(history.search, Qt.Key.Key_Down)
    qtbot.keyClick(history.list, Qt.Key.Key_Return)
    assert panel.conversation == first
    assert not history.isVisible() and panel.composer.isVisible()
    assert panel.composer.toPlainText() == "Saved draft"
    panel.history_button.click()
    qtbot.keyClick(history.search, Qt.Key.Key_Escape)
    assert panel.conversation == first and panel.composer.isVisible()
    panel.history_button.click()
    history.new_button.click()
    assert panel.conversation != first and panel.composer.isVisible()
    assert not panel.composer.toPlainText()


def test_history_groups_last_message_activity_in_local_time(qtbot, library, tmp_path, monkeypatch):
    panel = panel_for(qtbot, library, tmp_path)
    store = panel.store
    today = QDate.currentDate()
    clock = QTime(10, 42)
    now = QDateTime(today, clock).toSecsSinceEpoch()
    yesterday = QDateTime(today.addDays(-1), clock).toSecsSinceEpoch()
    earlier_date = today.addYears(-1)
    earlier = QDateTime(earlier_date, clock).toSecsSinceEpoch()

    with monkeypatch.context() as patch:
        patch.setattr("papercraft.ai.time.time", lambda: earlier)
        old = store.create_conversation()
        store.append(old, {"question": "Earlier question"})
        patch.setattr("papercraft.ai.time.time", lambda: yesterday)
        recent = store.create_conversation()
        turn_id = store.append(recent, {"question": "Yesterday’s question"})
        patch.setattr("papercraft.ai.time.time", lambda: now)
        store.rename_conversation(old, "Renamed today")
        store.save_draft(old, "Drafted today", None)
        store.update_turn(turn_id, {"question": "Yesterday’s question", "tools": []})
        store.append(panel.conversation, {"question": "Today’s question"})
        panel.history_button.click()
        rows = [panel.history.list.item(i) for i in range(panel.history.list.count())]
        assert [row.text() for row in rows[::2]] == ["TODAY", "YESTERDAY", "EARLIER"]
        assert [row.data(CHAT_ID) for row in rows[1::2]] == [panel.conversation, recent, old]
        assert rows[1].data(ACTIVE_CHAT)
        assert rows[3].data(TIMESTAMP) == QLocale().toString(clock, QLocale.FormatType.ShortFormat)
        assert rows[5].data(TIMESTAMP) == QLocale().toString(earlier_date, "MMM d, yyyy")
        store.update_turn(turn_id, {"question": "Yesterday’s question", "answer": "New answer"})

    assert store.conversation(recent)["updated"] == now
    assert store.conversation(old)["updated"] == earlier


def test_title_model_and_manual_title_race(qtbot, library, tmp_path, monkeypatch):
    panel = panel_for(qtbot, library, tmp_path)
    title_connection = Connection(name="Titles", model="default.title.model")
    panel.store.save_connection(title_connection)
    panel.store.set_preference("title_connection", title_connection.id)
    panel.store.set_preference("title_model", "chosen.title.model")
    panel.refresh_connections()
    title_started, release = Event(), Event()
    seen = []

    def title(connection, secrets, body):
        seen.append((connection, body))
        title_started.set()
        assert release.wait(5)
        return "Automatic title", {}

    monkeypatch.setattr("papercraft.chat.bedrock_reply", title)
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_args: ("Answer", {}))
    panel.composer.setPlainText("Question without a paper")
    panel.send()
    try:
        qtbot.waitUntil(title_started.is_set)
        panel.store.rename_conversation(panel.conversation, "User's title")
    finally:
        release.set()
        qtbot.waitUntil(lambda: panel.job is None and not panel.title_jobs)
    assert seen[0][0].model == "chosen.title.model"
    assert panel.title_label.text() == "User's title"
    assert panel.store.turns(panel.conversation)[0]["answer"] == "Answer"
    assert not panel.findChildren(ConnectionSettings)
    settings = ConnectionSettings(panel.store)
    qtbot.addWidget(settings)
    assert settings.title_model.text() == "chosen.title.model"
    assert settings.title_connection.currentData() == title_connection.id


def test_title_failure_falls_back_without_losing_answer(qtbot, library, tmp_path, monkeypatch):
    panel = panel_for(qtbot, library, tmp_path)
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_args: ("Retained answer", {}))

    def fail(*_args):
        raise ChatError("Title model unavailable")

    monkeypatch.setattr("papercraft.chat.bedrock_reply", fail)
    panel.composer.setPlainText("Question becomes a fallback title")
    panel.send()
    qtbot.waitUntil(lambda: panel.job is None and not panel.title_jobs)
    assert panel.title_label.text() == "Question becomes a fallback title"
    assert panel.store.turns(panel.conversation)[0]["answer"] == "Retained answer"


def test_submitted_question_is_durable_before_request_finishes(
    qtbot, library, tmp_path, monkeypatch
):
    panel = panel_for(qtbot, library, tmp_path)
    release = Event()

    def reply(*_args):
        assert release.wait(5)
        return "Answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    panel.composer.setPlainText("Save immediately")
    panel.send()
    try:
        saved = panel.store.turns(panel.conversation)
        assert len(saved) == 1 and saved[0]["question"] == "Save immediately"
        assert saved[0]["state"] == "pending"
        panel.stop()
    finally:
        release.set()
        qtbot.waitUntil(lambda: panel.job is None)
    saved = panel.store.turns(panel.conversation)
    assert len(saved) == 1 and saved[0]["state"] == "cancelled"
    assert panel.composer.toPlainText() == "Save immediately"


def test_selection_retains_tables_and_opens_temporary_pane(qtbot, library, tmp_path):
    panel = panel_for(qtbot, library, tmp_path)
    panel.store.append(
        panel.conversation,
        {
            "question": "Compare",
            "answer": "| Model | Result |\n|---|---|\n| A | 12 |",
        },
    )
    panel.render()
    content = next(c for c in panel.scroll.findChildren(ChatText) if "| Model" in c.source)
    content.selectAll()
    selected = content.selected_context()
    assert "Model" in selected["text"] and "12" in selected["markdown"]
    assert "<table" in selected["html"]
    content.follow_up.emit(selected, True)
    side = panel.side_pane
    assert side.isVisible() and side.isModal() is False
    assert side.panel.quote["conversation_id"] == panel.conversation
    assert side.panel.quote["role"] == "assistant"
    assert "Use as context" not in [b.text() for b in panel.findChildren(QPushButton)]
    panel.close_side()


def test_temporary_reply_and_draft_never_written_and_close_discards(
    qtbot, library, tmp_path, monkeypatch
):
    panel = panel_for(qtbot, library, tmp_path)
    panel.composer.setPlainText("Keep the main draft")
    before = panel.store.conversations()
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_args: ("TEMP_SECRET_ANSWER", {}))
    panel.open_side({"text": "TEMP_CONTEXT", "page": None, "title": "Origin"})
    side = panel.side_pane
    assert isinstance(side.panel.store, TemporaryChatStore)
    side.panel.composer.setPlainText("TEMP_SECRET_QUESTION")
    side.panel.send()
    qtbot.waitUntil(lambda: side.panel.job is None)
    assert side.panel.store.turns("temporary")[0]["answer"] == "TEMP_SECRET_ANSWER"
    assert panel.store.conversations() == before
    with library.connect() as db:
        dump = "\n".join(db.iterdump())
    assert "TEMP_SECRET" not in dump and "TEMP_CONTEXT" not in dump
    panel.close_side()
    assert not side.isVisible()
    assert not side.panel.store.data
    assert panel.composer.toPlainText() == "Keep the main draft"
    panel.open_side({"text": "New context", "page": None, "title": "Origin"})
    assert panel.side_pane.panel.store.turns("temporary") == []
    panel.close_side()


def test_closing_busy_side_chat_cancels_and_never_resurrects(qtbot, library, tmp_path, monkeypatch):
    panel = panel_for(qtbot, library, tmp_path)
    release = Event()

    def reply(*_args):
        assert release.wait(5)
        return "Must disappear", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    panel.open_side({"text": "Temporary", "page": None, "title": "Origin"})
    side = panel.side_pane
    side.panel.composer.setPlainText("A tangent")
    side.panel.send()
    try:
        panel.close_side()
        assert side.panel.job.cancelled.is_set()
        assert not side.isVisible()
    finally:
        release.set()
        qtbot.waitUntil(lambda: side.panel.job is None)
    assert side.panel.store.data == []
    assert panel.store.turns(panel.conversation) == []


def test_save_failure_retains_answer_for_retry(qtbot, library, tmp_path, monkeypatch):
    panel = panel_for(qtbot, library, tmp_path)
    monkeypatch.setattr("papercraft.chat.paper_reply", lambda *_args: ("Keep this answer", {}))
    update = panel.store.update_turn

    def unavailable(*_args):
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(panel.store, "update_turn", unavailable)
    panel.composer.setPlainText("A question")
    panel.send()
    qtbot.waitUntil(lambda: panel.job is None)
    assert panel.unsaved_turn[1]["answer"] == "Keep this answer"
    assert panel.retry_save_button.isVisible()
    monkeypatch.setattr(panel.store, "update_turn", update)
    panel.retry_save_button.click()
    assert panel.store.turns(panel.conversation)[0]["answer"] == "Keep this answer"
    assert panel.unsaved_turn is None
    assert panel.send_button.isEnabled()


def test_mentions_and_side_chat_pass_thread_ids_and_read_parent(
    qtbot, library, tmp_path, monkeypatch
):
    panel = panel_for(qtbot, library, tmp_path)
    store = panel.store
    other = store.create_conversation()
    store.rename_conversation(other, "Transformer notes")
    for index in range(5):
        store.append(other, {"question": f"Q{index}", "answer": f"A{index}"})
    sent = []

    def reply(_connection, _secrets, body, tools):
        sent.append((body, tools))
        return "Answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    qtbot.keyClicks(panel.composer, "Compare with @trans")
    assert panel.composer.completer.popup().isVisible()
    qtbot.keyClick(panel.composer.completer.popup(), Qt.Key.Key_Return)
    assert panel.composer.toPlainText() == "Compare with @Transformer notes "
    panel.send()
    qtbot.waitUntil(lambda: panel.job is None)
    body, tools = sent[-1]
    source = json.loads(body["messages"][-1]["content"][0]["text"].split("\n", 1)[1])
    assert source["current_thread_id"] == panel.conversation
    assert source["mentioned_chats"] == [{"thread_id": other, "title": "Transformer notes"}]
    assert store.turns(panel.conversation)[0]["mentions"] == source["mentioned_chats"]
    assert not panel.composer.mentions
    panel.composer.mentions.update({"@Notes": "short", "@Notes from Friday": "long"})
    assert panel.composer.mentioned("See @Notes from Friday") == [
        {"thread_id": "long", "title": "Notes from Friday"}
    ]
    read = tools.read_chat({"thread_id": other})
    assert [t["question"] for t in read["turns"]] == ["Q2", "Q3", "Q4"]
    assert read["next_before"] == 2

    panel.follow_up(
        {"text": "Context"},
        True,
        {"conversation_id": panel.conversation, "message_index": 0, "role": "assistant"},
    )
    side = panel.side_pane.panel
    side.composer.setPlainText("Tangent")
    side.send()
    qtbot.waitUntil(lambda: side.job is None)
    body, tools = sent[-1]
    source = json.loads(body["messages"][-1]["content"][0]["text"].split("\n", 1)[1])
    assert source["parent_thread"]["thread_id"] == panel.conversation
    assert source["current_thread_id"] is None
    assert source["selected_quote"]["message_index"] == 0
    assert any("before=message_index + 1" in s["text"] for s in body["system"])
    read = tools.read_chat({"thread_id": panel.conversation, "before": 1})
    assert [t["answer"] for t in read["turns"]] == ["Answer"]
    side.composer.setPlainText("Follow-up")
    side.send()
    qtbot.waitUntil(lambda: side.job is None)
    assert not any("parent_thread.thread_id" in s["text"] for s in sent[-1][0]["system"])
    panel.close_side()

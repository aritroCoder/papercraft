import json
from dataclasses import replace
from threading import Barrier, Event

import httpx
import pytest
from PySide6.QtCore import QSettings

from papercraft import connectors, paper_tools
from papercraft.ai import ChatError, ChatStore, Connection
from papercraft.chat import ChatPanel
from papercraft.connectors import Connector, ConnectorStore, tavily_search
from papercraft.paper_tools import PaperTools, paper_reply, paper_request_body
from papercraft.settings import ConnectionSettings


class MemoryVault:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key, {})

    def set(self, key, value):
        self.values[key] = dict(value)

    def delete(self, key):
        self.values.pop(key, None)


@pytest.fixture
def store(library):
    return ChatStore(library, MemoryVault())


def mock_http(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(
        connectors.httpx,
        "Client",
        lambda **kwargs: client(
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )


def test_connector_key_storage_migration_expiry_and_removal(store):
    settings = store.connectors
    assert not settings.get().enabled
    settings.save(Connector(enabled=True), "tvly-test-secret")
    persisted = ConnectorStore(store.library, store.vault)
    assert persisted.get().enabled
    assert persisted.credentials(persisted.get()) == {"api_key": "tvly-test-secret"}
    with store.library.connect() as db:
        assert "tvly-test-secret" not in "\n".join(db.iterdump())
    settings.save(Connector(enabled=True, session_only=True))
    assert "connector:tavily" not in store.vault.values
    assert settings.credentials(settings.get())["api_key"] == "tvly-test-secret"
    assert persisted.credentials(persisted.get()) == {}
    settings.save(Connector(enabled=True))
    assert persisted.credentials(persisted.get())["api_key"] == "tvly-test-secret"
    settings.forget()
    assert not settings.get().enabled
    assert not store.vault.values and not settings.session_secrets


def test_session_only_works_without_os_keyring_and_failed_save_does_not_enable(store, monkeypatch):
    def unavailable(*_):
        raise ChatError("Keyring unavailable")

    monkeypatch.setattr(store.vault, "get", unavailable)
    monkeypatch.setattr(store.vault, "set", unavailable)
    monkeypatch.setattr(store.vault, "delete", unavailable)
    store.connectors.save(Connector())  # Saving disabled defaults needs no keyring.
    with pytest.raises(ChatError, match="API key"):
        store.connectors.save(Connector(enabled=True))
    with pytest.raises(ChatError, match="Keyring"):
        store.connectors.save(Connector(enabled=True), "secret")
    assert not store.connectors.get().enabled
    store.connectors.save(Connector(enabled=True, session_only=True), "secret")
    assert store.connectors.get().enabled
    store.connectors.forget()
    assert not store.connectors.get().enabled


def test_tavily_request_and_full_source_results(monkeypatch):
    content = "External evidence " * 5000

    def handler(request):
        assert str(request.url) == "https://api.tavily.com/search"
        assert request.headers["Authorization"] == "Bearer tvly-secret"
        assert json.loads(request.content) == {"query": "external research"}
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Research",
                        "url": "https://example.com/paper",
                        "content": content,
                    },
                    {"title": "Unsafe", "url": "file:///etc/passwd", "content": "ignored"},
                ]
            },
        )

    mock_http(monkeypatch, handler)
    result = tavily_search("external research", "tvly-secret", Event())
    assert len(result["results"]) == 1
    assert result["results"][0]["content"] == content
    assert "tvly-secret" not in json.dumps(result)


@pytest.mark.parametrize(
    "status,message",
    [
        (401, "API key"),
        (403, "API key"),
        (429, "limit"),
        (432, "limit"),
        (433, "limit"),
        (500, "failed"),
        (302, "failed"),
    ],
)
def test_tavily_errors_do_not_echo_key_or_raw_body(monkeypatch, status, message):
    mock_http(monkeypatch, lambda _: httpx.Response(status, text="tvly-secret diagnostics"))
    with pytest.raises(ChatError, match=message) as error:
        tavily_search("query", "tvly-secret", Event())
    assert "tvly-secret" not in str(error.value) and "diagnostics" not in str(error.value)


@pytest.mark.parametrize(
    "error, message",
    [
        (httpx.ReadTimeout("secret"), "timed out"),
        (httpx.ConnectError("secret"), "Could not reach"),
    ],
)
def test_tavily_network_errors_are_sanitized(monkeypatch, error, message):
    def handler(_):
        raise error

    mock_http(monkeypatch, handler)
    with pytest.raises(ChatError, match=message) as caught:
        tavily_search("query", "secret", Event())
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("data", [None, {}, {"results": [{}]}, {"results": "bad"}])
def test_tavily_malformed_response(monkeypatch, data):
    mock_http(monkeypatch, lambda _: httpx.Response(200, json=data))
    with pytest.raises(ChatError, match="unreadable"):
        tavily_search("query", "secret", Event())


def test_cancel_before_and_during_search(monkeypatch):
    cancelled = Event()
    requests = []

    def handler(request):
        requests.append(request)
        cancelled.set()
        return httpx.Response(200, json={"results": []})

    mock_http(monkeypatch, handler)
    cancelled.set()
    with pytest.raises(ChatError, match="Cancelled"):
        tavily_search("query", "secret", cancelled)
    assert not requests
    cancelled.clear()
    with pytest.raises(ChatError, match="Cancelled"):
        tavily_search("query", "secret", cancelled)
    assert len(requests) == 1


def test_disabled_connector_cannot_search_even_with_saved_key(store, monkeypatch):
    store.connectors.save(Connector(enabled=False), "secret")
    monkeypatch.setattr(connectors, "tavily_search", lambda *_: pytest.fail("Disabled search"))
    with pytest.raises(ChatError, match="disabled"):
        store.connectors.search("query", Event())
    tools = PaperTools(store.library, [], Event())
    result = tools.call({"name": "web_search", "input": {"query": "query"}, "toolUseId": "x"})
    assert result["toolResult"]["status"] == "error"
    body = paper_request_body(Connection(model="test.model"), "query", tools, None, [])
    assert "web_search" not in json.dumps(body)


def test_enabled_tool_parallel_search_pairing_progress_and_citations(store, monkeypatch):
    store.connectors.save(Connector(enabled=True), "secret")
    barrier = Barrier(2)
    progress, requests = [], []

    def handler(_):
        barrier.wait(timeout=5)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Research",
                        "url": "https://example.com/research",
                        "content": "Evidence",
                    }
                ]
            },
        )

    mock_http(monkeypatch, handler)
    tools = PaperTools(
        store.library, [], Event(), progress=progress.append, web_search=store.connectors.search
    )
    connection = Connection(model="test.model")
    body = paper_request_body(connection, "Look outside papers", tools, None, [])
    assert [t["toolSpec"]["name"] for t in body["toolConfig"]["tools"]][-1] == "web_search"
    assert "secret" not in json.dumps(body)
    assert "Markdown links" in body["system"][-1]["text"]

    def converse(*args):
        requests.append(args[-1])
        if len(requests) == 1:
            content = [
                {
                    "toolUse": {
                        "name": "web_search",
                        "input": {"query": f"research {i}"},
                        "toolUseId": str(i),
                    }
                }
                for i in range(2)
            ]
        else:
            results = args[-1]["messages"][-1]["content"]
            assert [r["toolResult"]["toolUseId"] for r in results] == ["0", "1"]
            assert all(r["toolResult"]["status"] == "success" for r in results)
            content = [{"text": "External evidence [Research](https://example.com/research)"}]
        return {"output": {"message": {"content": content}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    answer, _ = paper_reply(connection, {}, body, tools)
    assert "https://example.com/research" in answer
    for identifier in ("0", "1"):
        events = [e for e in progress if e["id"] == identifier]
        assert [e["state"] for e in events] == ["running", "done"]
        assert "Tavily" in events[-1]["label"]
    assert not tools.citations  # Web URLs are not paper-page citations.
    assert "secret" not in json.dumps(tools.events)


def test_connector_settings_navigation_and_key_persistence(qtbot, store):
    page = ConnectionSettings(store, page="connectors")
    qtbot.addWidget(page)
    page.show()
    assert page.connectors_button.isChecked()
    assert not page.connections_sidebar.isVisible()
    editor = page.connectors_page
    assert editor.categories.count() == 1
    assert editor.categories.item(0).text() == "Web search"
    assert editor.provider.count() == 1 and editor.provider.currentText() == "Tavily"
    editor.enabled.setChecked(True)
    assert not editor.save()
    editor.api_key.setText("tvly-test-key")
    assert "tvly-test-key" not in editor.api_key.displayText()
    assert editor.save()
    reopened = ConnectionSettings(ChatStore(store.library, store.vault), page="connectors")
    qtbot.addWidget(reopened)
    assert reopened.connectors_page.enabled.isChecked()
    assert reopened.connectors_page.api_key.text() == "tvly-test-key"
    editor.forget()
    assert not store.connectors.get().enabled
    assert not editor.api_key.text()


def test_chat_with_no_papers_receives_enabled_connector(qtbot, store, tmp_path, monkeypatch):
    store.save_connection(Connection(model="test.model"))
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    panel = ChatPanel(store, settings, lambda _: "")
    qtbot.addWidget(panel)
    assert not panel.send_button.isEnabled()
    store.connectors.save(Connector(enabled=True, session_only=True), "secret")
    panel.refresh_connections()
    assert panel.send_button.isEnabled()
    calls = []

    def reply(_connection, _secrets, body, tools):
        calls.append(body)
        assert tools.web_search is not None
        assert not tools.papers
        return "Web answer", {}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    panel.composer.setPlainText("Search outside my papers")
    panel.send()
    qtbot.waitUntil(lambda: panel.job is None)
    assert calls and "web_search" in json.dumps(calls[0])
    assert "secret" not in json.dumps(store.turns(panel.conversation))
    store.connectors.save(replace(store.connectors.get(), enabled=False))
    panel.refresh_connections()
    assert not panel.send_button.isEnabled()


def test_disabling_after_tool_exposure_prevents_network_call(store, monkeypatch):
    store.connectors.save(Connector(enabled=True), "secret")
    tools = PaperTools(store.library, [], Event(), web_search=store.connectors.search)
    store.connectors.save(Connector(enabled=False))
    monkeypatch.setattr(connectors, "tavily_search", lambda *_: pytest.fail("Disabled request"))
    result = tools.call({"toolUseId": "web", "name": "web_search", "input": {"query": "query"}})
    assert result["toolResult"]["status"] == "error"
    assert "disabled" in result["toolResult"]["content"][0]["json"]["error"]
    assert tools.events[-1]["state"] == "error"


def test_disabling_from_settings_does_not_require_rewriting_unchanged_key(
    qtbot, store, monkeypatch
):
    store.connectors.save(Connector(enabled=True), "secret")
    page = ConnectionSettings(store, page="connectors")
    qtbot.addWidget(page)

    def locked(*_):
        raise ChatError("Locked keyring")

    monkeypatch.setattr(store.vault, "get", locked)
    monkeypatch.setattr(store.vault, "set", locked)
    page.connectors_page.enabled.setChecked(False)
    assert page.connectors_page.save()
    assert not store.connectors.get().enabled

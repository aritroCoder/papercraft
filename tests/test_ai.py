import json
from dataclasses import replace
from threading import Event

import httpx
import pytest
from botocore.exceptions import ClientError

from papercraft import ai
from papercraft.ai import (
    ChatError,
    ChatStore,
    Connection,
    Vault,
    bedrock_reply,
    extract_context,
    request_body,
)


class MemoryVault:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key, {})

    def set(self, key, value):
        self.values[key] = dict(value)

    def delete(self, key):
        self.values.pop(key, None)


def test_credentials_not_in_database_and_session_expiration(library):
    vault = MemoryVault()
    store = ChatStore(library, vault)
    connection = Connection(auth="api_key", model="provider.model")
    store.save_connection(connection, {"api_key": "dummy-sensitive-key"})
    assert ChatStore(library, vault).credentials(connection)["api_key"] == "dummy-sensitive-key"
    with library.connect() as db:
        assert "dummy-sensitive-key" not in "\n".join(db.iterdump())
    session = replace(connection, session_only=True)
    store.save_connection(session, {"api_key": "temporary-key"}, session_only=True)
    assert connection.id not in vault.values
    assert store.credentials(session) == {"api_key": "temporary-key"}
    with pytest.raises(ChatError, match="expired"):
        ChatStore(library, vault).credentials(session)
    store.delete_connection(session)
    assert not store.connections()
    assert not store.session_secrets


def test_invalid_update_keeps_existing_credentials(library):
    vault = MemoryVault()
    store = ChatStore(library, vault)
    connection = Connection(auth="api_key", model="provider.model")
    store.save_connection(connection, {"api_key": "keep-me"})
    with pytest.raises(ChatError):
        store.save_connection(replace(connection, session_only=True), {"api_key": ""}, True)
    assert vault.get(connection.id)["api_key"] == "keep-me"
    assert not store.connections()[0].session_only


def test_insecure_keyring_is_rejected(monkeypatch):
    class PlaintextBackend:
        def get_password(self, *_args):
            raise AssertionError("Must not call an untrusted backend")

    monkeypatch.setattr(ai.keyring, "get_keyring", PlaintextBackend)
    with pytest.raises(ChatError, match="No OS credential store"):
        Vault().get("test")


def test_history_isolated_persistent_and_clearable(library):
    store = ChatStore(library, MemoryVault())
    turn = {
        "question": "Question",
        "answer": "Answer [p. 2]",
        "quote": {"page": 2, "text": "exact quotation"},
    }
    store.append("one.pdf", turn)
    assert ChatStore(library).turns("one.pdf") == [turn]
    assert store.turns("two.pdf") == []
    store.append("two.pdf", turn)
    store.clear("one.pdf")
    assert not store.turns("one.pdf")
    assert store.turns("two.pdf") == [turn]


def test_context_extracts_pdf_pages_and_selection_only_never_opens_file(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "paper.pdf")
    passages, status = extract_context(path, "compact memory", "Relevant passages", None, Event())
    assert {p["page"] for p in passages} == {1, 2, 3}
    assert "compact memory" in passages[0]["text"]
    assert "3 pages" in status
    quote = {"text": "Selected exactly", "page": 2}
    assert extract_context("missing.pdf", "why", "Selection only", quote, Event())[0] == []
    with pytest.raises(ChatError, match="Select text"):
        extract_context(path, "why", "Selection only", None, Event())
    cancelled = Event()
    cancelled.set()
    with pytest.raises(ChatError, match="Cancelled"):
        extract_context(path, "why", "Whole paper", None, cancelled)


def test_locked_context_uses_memory_password(make_pdf, tmp_path):
    from pypdf import PdfReader, PdfWriter

    path = make_pdf(tmp_path / "locked.pdf")
    writer = PdfWriter(clone_from=PdfReader(path))
    writer.encrypt("not-stored", algorithm="AES-256")
    writer.write(path)
    with pytest.raises(ChatError, match="unlock"):
        extract_context(path, "why", "Whole paper", None, Event())
    context, _ = extract_context(path, "why", "Whole paper", None, Event(), "not-stored")
    assert context


def test_prompt_preserves_quote_and_provider_specific_fields():
    connection = Connection(model="custom-model", additional='{"top_k": 20}')
    quote = {"page": 4, "text": "Exact\nquoted text <script> & punctuation."}
    body = request_body(
        connection,
        "Explain this",
        [{"page": 1, "text": "Paper text"}],
        quote,
        [{"question": "Previous?", "answer": "Previous answer"}],
    )
    assert body["additionalModelRequestFields"] == {"top_k": 20}
    assert "temperature" not in body["inferenceConfig"]
    source = body["messages"][-1]["content"][0]["text"].split("\n", 1)[1]
    assert json.loads(source)["selected_quote"] == quote
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]


def test_bearer_request_uses_encoded_arn_and_per_connection_key(monkeypatch):
    captured = []

    def transport(request):
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "output": {"message": {"content": [{"text": "Answer"}]}},
                "usage": {"outputTokens": 2},
            },
        )

    client = httpx.Client
    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(transport), **kw)
    )
    arn = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/example"
    connection = Connection(auth="api_key", model=arn)
    for key in ["key-one", "key-two"]:
        answer, usage = bedrock_reply(connection, {"api_key": key}, {"messages": []})
        assert answer == "Answer"
        assert usage["outputTokens"] == 2
    assert [r.headers["authorization"] for r in captured] == ["Bearer key-one", "Bearer key-two"]
    assert "%3A" in captured[0].url.raw_path.decode()
    assert captured[0].url.host == "bedrock-runtime.us-east-1.amazonaws.com"


def test_iam_profile_uses_model_and_region_without_provider_switch(monkeypatch):
    captured = {}

    class Client:
        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def converse(self, **kwargs):
            captured["request"] = kwargs
            return {
                "output": {"message": {"content": [{"text": "Response"}]}},
                "stopReason": "max_tokens",
            }

    class Session:
        def __init__(self, **kwargs):
            captured["session"] = kwargs

        def client(self, service, config):
            captured["service"] = service
            captured["config"] = config
            return Client()

    monkeypatch.setattr(ai.boto3, "Session", Session)
    connection = Connection(model="other-provider.model", region="eu-west-1", profile="research")
    answer, _ = bedrock_reply(connection, {}, {"messages": []})
    assert captured["session"] == {"region_name": "eu-west-1", "profile_name": "research"}
    assert captured["request"]["modelId"] == "other-provider.model"
    assert captured["config"].auth_scheme_preference == "sigv4"
    assert "Output limit reached" in answer


def test_service_error_never_echoes_secret_or_prompt(monkeypatch):
    class Session:
        def __init__(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {
                        "Code": "AccessDeniedException",
                        "Message": "sensitive-key and private paper",
                    }
                },
                "Converse",
            )

    monkeypatch.setattr(ai.boto3, "Session", Session)
    with pytest.raises(ChatError) as error:
        bedrock_reply(Connection(model="model"), {}, {})
    assert "sensitive-key" not in str(error.value)
    assert "private paper" not in str(error.value)
    assert "permissions" in str(error.value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("additional", "[]"),
        ("additional", "broken"),
        ("region", "https://example.com"),
        ("model", ""),
    ],
)
def test_invalid_configuration_rejected(field, value):
    with pytest.raises(ChatError):
        replace(Connection(model="model"), **{field: value}).validate()


def test_real_sdk_signs_iam_even_with_ambient_bearer_token(monkeypatch):
    """Exercise botocore's actual request/auth machinery, without sending network traffic."""
    from botocore.awsrequest import AWSResponse

    captured = []
    original_session = ai.boto3.Session

    class ResponseBytes:
        def stream(self, *_args, **_kwargs):
            yield json.dumps(
                {
                    "output": {
                        "message": {"role": "assistant", "content": [{"text": "SDK response"}]}
                    },
                    "stopReason": "end_turn",
                    "usage": {"inputTokens": 1, "outputTokens": 2, "totalTokens": 3},
                    "metrics": {"latencyMs": 1},
                }
            ).encode()

    class Session:
        def __init__(self, **kwargs):
            self.session = original_session(**kwargs)

        def client(self, service, config):
            client = self.session.client(service, config=config)

            def send(request):
                captured.append(request)
                return AWSResponse(
                    request.url, 200, {"content-type": "application/json"}, ResponseBytes()
                )

            monkeypatch.setattr(client._endpoint.http_session, "send", send)
            return client

    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "must-not-be-used")
    monkeypatch.setattr(ai.boto3, "Session", Session)
    connection = Connection(model="provider.model", auth="access_keys")
    body = request_body(connection, "Question", [{"page": 1, "text": "Source"}], None, [])
    answer, _ = bedrock_reply(
        connection,
        {
            "access_key": "testing-key",
            "secret_key": "testing-secret",
            "session_token": "temporary-session",
        },
        body,
    )
    assert answer == "SDK response"
    assert captured[0].headers["Authorization"].startswith(b"AWS4-HMAC-SHA256")
    assert captured[0].headers["X-Amz-Security-Token"] == b"temporary-session"
    assert b"must-not-be-used" not in captured[0].headers["Authorization"]

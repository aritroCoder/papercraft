import json
import struct
import zlib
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


def frame(headers, payload):
    """Encode one AWS event-stream message with string headers."""
    head = b"".join(
        bytes([len(k)]) + k.encode() + b"\x07" + struct.pack(">H", len(v)) + v.encode()
        for k, v in headers.items()
    )
    prelude = struct.pack(">II", 16 + len(head) + len(payload), len(head))
    message = prelude + struct.pack(">I", zlib.crc32(prelude)) + head + payload
    return message + struct.pack(">I", zlib.crc32(message))


def event_stream(*events):
    return b"".join(
        frame(
            {":message-type": "event", ":event-type": name, ":content-type": "application/json"},
            json.dumps(payload).encode(),
        )
        for event in events
        for name, payload in event.items()
    )


def text_events(text, stop="end_turn", usage=None):
    return [
        {"messageStart": {"role": "assistant"}},
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}},
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": stop}},
        {"metadata": {"usage": usage or {}, "metrics": {"latencyMs": 1}}},
    ]


def stream_response(*events):
    return httpx.Response(
        200,
        headers={"content-type": "application/vnd.amazon.eventstream"},
        content=event_stream(*events),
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
        return stream_response(*text_events("Answer", usage={"outputTokens": 2}))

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
    assert captured[0].url.path.endswith("/converse-stream")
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

        def converse_stream(self, **kwargs):
            captured["request"] = kwargs
            return {"stream": text_events("Response", stop="max_tokens")}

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
            yield event_stream(*text_events("SDK response"))

    class Session:
        def __init__(self, **kwargs):
            self.session = original_session(**kwargs)

        def client(self, service, config):
            client = self.session.client(service, config=config)

            def send(request):
                captured.append(request)
                return AWSResponse(
                    request.url,
                    200,
                    {"content-type": "application/vnd.amazon.eventstream"},
                    ResponseBytes(),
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


@pytest.mark.parametrize("header", [True, False])
def test_bearer_validation_identifies_profile_requirement_without_echoing_data(monkeypatch, header):
    def transport(_request):
        return httpx.Response(
            400,
            headers={"x-amzn-errortype": "ValidationException"} if header else {},
            json={"message": "Use an inference profile instead. sensitive-key private paper"},
        )

    client = httpx.Client
    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(transport), **kw)
    )
    with pytest.raises(ChatError) as error:
        bedrock_reply(Connection(auth="api_key", model="model"), {"api_key": "dummy"}, {})
    assert "requires an inference profile" in str(error.value)
    assert "sensitive-key" not in str(error.value)
    assert "private paper" not in str(error.value)


def test_bearer_converse_retries_transient_errors_but_not_timeouts(monkeypatch):
    in_stream_error = httpx.Response(
        200,
        content=frame(
            {":message-type": "exception", ":exception-type": "modelStreamErrorException"},
            b'{"message": "private text"}',
        ),
    )
    responses = [
        httpx.Response(503, headers={"x-amzn-errortype": "ServiceUnavailableException"}),
        in_stream_error,
        stream_response(*text_events("Recovered")),
    ]
    requests = []

    def transport(request):
        requests.append(request)
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    client = httpx.Client
    monkeypatch.setattr(ai.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(transport), **kw)
    )
    connection = Connection(auth="api_key", model="model")
    assert bedrock_reply(connection, {"api_key": "dummy"}, {})[0] == "Recovered"
    assert len(requests) == 3

    responses[:] = [httpx.ReadTimeout("slow"), httpx.Response(200)]
    with pytest.raises(ChatError, match="stopped responding"):
        bedrock_reply(connection, {"api_key": "dummy"}, {})
    assert len(requests) == 4


def test_stream_rebuilds_tool_use_and_reasoning_and_stops_on_cancel():
    events = [
        {"messageStart": {"role": "assistant"}},
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"reasoningContent": {"text": "Th"}},
            }
        },
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"reasoningContent": {"text": "ink", "signature": "sig"}},
            }
        },
        {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": ""}}},
        {
            "contentBlockStart": {
                "contentBlockIndex": 2,
                "start": {"toolUse": {"toolUseId": "t1", "name": "read_paper"}},
            }
        },
        {"contentBlockDelta": {"contentBlockIndex": 2, "delta": {"toolUse": {"input": '{"pa'}}}},
        {"contentBlockDelta": {"contentBlockIndex": 2, "delta": {"toolUse": {"input": 'ge": 3}'}}}},
        {"messageStop": {"stopReason": "tool_use"}},
        {"metadata": {"usage": {"inputTokens": 5}}},
    ]
    result = ai.converse_result(events)
    assert result["output"]["message"]["content"] == [
        {"reasoningContent": {"reasoningText": {"text": "Think", "signature": "sig"}}},
        {"toolUse": {"toolUseId": "t1", "name": "read_paper", "input": {"page": 3}}},
    ]
    assert result["stopReason"] == "tool_use"
    assert result["usage"] == {"inputTokens": 5}

    cancelled = Event()

    def stream():
        yield events[0]
        cancelled.set()
        yield events[1]
        raise AssertionError("Must stop reading after cancellation")

    with pytest.raises(ChatError, match="Cancelled"):
        ai.converse_result(stream(), cancelled)


def test_temperature_validation_suggests_model_default_without_echoing_server_data():
    error = ai.service_error("ValidationException", "temperature unsupported; secret private text")
    assert "Model default" in str(error)
    assert "secret" not in str(error)
    assert "private text" not in str(error)


def test_bearer_catalog_includes_paginated_profiles_and_application_arns(monkeypatch):
    requests = []
    arn = "arn:aws:bedrock:us-east-1:123456789012:application-inference-profile/project"

    def transport(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.headers["authorization"] == "Bearer dummy"
        assert not request.content
        if request.url.path == "/foundation-models":
            return httpx.Response(
                200,
                json={
                    "modelSummaries": [
                        {
                            "modelId": "provider.base",
                            "providerName": "Provider",
                            "outputModalities": ["TEXT"],
                        },
                        {"modelId": "provider.image", "outputModalities": ["IMAGE"]},
                    ]
                },
            )
        assert request.url.path == "/inference-profiles"
        if "nextToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "nextToken": "page+/=2",
                    "inferenceProfileSummaries": [
                        {
                            "inferenceProfileId": "us.provider.base",
                            "inferenceProfileName": "US Provider",
                            "status": "ACTIVE",
                            "type": "SYSTEM_DEFINED",
                        },
                    ],
                },
            )
        assert request.url.params["nextToken"] == "page+/=2"
        return httpx.Response(
            200,
            json={
                "inferenceProfileSummaries": [
                    {
                        "inferenceProfileId": "project",
                        "inferenceProfileArn": arn,
                        "inferenceProfileName": "Project",
                        "status": "ACTIVE",
                        "type": "APPLICATION",
                    },
                    {
                        "inferenceProfileId": "inactive",
                        "status": "INACTIVE",
                        "type": "SYSTEM_DEFINED",
                    },
                ]
            },
        )

    client = httpx.Client
    monkeypatch.setattr(
        ai.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(transport), **kw)
    )
    catalog = ai.discover_models(Connection(auth="api_key"), {"api_key": "dummy"})
    assert dict(catalog) == {
        "us.provider.base": "US Provider",
        arn: "Project",
        "provider.base": "Provider",
    }
    assert not catalog.warning
    assert len(requests) == 3


def test_catalog_keeps_foundation_models_when_profile_listing_is_denied(monkeypatch):
    def call(_connection, _secrets, operation, body=None):
        if operation == "list_inference_profiles":
            raise ChatError("Check IAM permissions.")
        return {"modelSummaries": [{"modelId": "model", "outputModalities": ["TEXT"]}]}

    monkeypatch.setattr(ai, "aws_call", call)
    catalog = ai.discover_models(Connection(), {})
    assert list(catalog) == [("model", "")]
    assert "permissions" in catalog.warning
    assert "manually" in catalog.warning


def test_iam_catalog_passes_profile_pagination_to_sdk(monkeypatch):
    captured = []

    class Client:
        def close(self):
            pass

        def list_inference_profiles(self, **kwargs):
            captured.append(kwargs)
            return {"inferenceProfileSummaries": []}

    class Session:
        def __init__(self, **_kwargs):
            pass

        def client(self, service, config):
            assert service == "bedrock"
            return Client()

    monkeypatch.setattr(ai.boto3, "Session", Session)
    ai.aws_call(Connection(), {}, "list_inference_profiles", {"nextToken": "page2"})
    assert captured == [{"nextToken": "page2"}]


def test_older_connections_default_to_twenty_iterations(library):
    store = ChatStore(library)
    with library.connect() as db:
        db.execute(
            "INSERT INTO ai_connections VALUES (?, ?)",
            (
                "old",
                json.dumps({"id": "old", "model": "test.model"}),
            ),
        )
    connection = store.connections()[0]
    assert connection.max_iterations == 20
    connection.validate()
    assert "max_iterations" not in connection.inference_config()


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "20", None])
def test_iteration_limit_must_be_positive_integer(value):
    with pytest.raises(ChatError, match="positive integer"):
        Connection(model="test.model", max_iterations=value).validate()

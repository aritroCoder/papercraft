import copy
import json
from threading import Barrier, Event

import httpx
import pytest

from papercraft import paper_tools
from papercraft.ai import ChatError, Connection
from papercraft.library import Paper
from papercraft.ocr import PaperText
from papercraft.paper_tools import PaperTools, paper_id, paper_reply, paper_request_body
from papercraft.references import MetadataResolver


def tool(name, args, identifier="call1"):
    return {"toolUseId": identifier, "name": name, "input": args}


def payload(result):
    return result["toolResult"]["content"][0]["json"]


@pytest.fixture
def sources(library, tmp_path, monkeypatch):
    papers = []
    for index in range(2):
        path = tmp_path / f"paper{index}.pdf"
        path.write_bytes(b"local PDF fixture")
        papers.append(Paper(str(path), f"Research {index}", pages=2))
    monkeypatch.setattr(
        paper_tools,
        "prepare_text",
        lambda *_: PaperText(
            [
                "Memory evidence. " + "x" * 10_000,
                "Retrieval preserves evidence from the original paper.",
            ]
        ),
    )
    return papers


def test_initial_request_only_has_paginated_metadata_and_explicit_quote(library, monkeypatch):
    papers = [Paper(f"/private/papers/{i}.pdf", f"Title {i}") for i in range(1000)]
    tools = PaperTools(library, papers[:25], Event(), library_papers=papers)
    monkeypatch.setattr(paper_tools, "prepare_text", lambda *_: pytest.fail("Eager text read"))
    quote = {
        "text": "User selected words",
        "page": 2,
        "paper_id": paper_id(papers[0].path),
        "title": papers[0].title,
    }
    body = paper_request_body(Connection(model="test.model"), "Compare", tools, quote, [])
    raw = json.dumps(body)
    source = json.loads(body["messages"][0]["content"][0]["text"].split("\n", 1)[1])
    assert source["selected_quote"] == quote
    assert source["local_library"] == {"total": 1000}
    assert source["selected_papers"]["total"] == 25
    assert len(source["selected_papers"]["papers"]) == 20
    assert source["selected_papers"]["next_offset"] == 20
    assert "/private/" not in raw and "paper_passages" not in raw
    assert len(raw) < 15_000
    assert {tool["toolSpec"]["name"] for tool in body["toolConfig"]["tools"]} == {
        "list_papers",
        "read_paper",
        "search_papers",
        "search_research",
    }
    selected = payload(tools.call(tool("list_papers", {"offset": 20, "scope": "selected"})))
    assert selected["papers"][0]["title"] == "Title 20"
    assert selected["next_offset"] is None
    assert len(selected["papers"]) == 5
    page = payload(tools.call(tool("list_papers", {"offset": 50})))
    assert page["papers"][0]["title"] == "Title 50"
    assert page["next_offset"] == 100
    assert len(page["papers"]) == 50
    assert not page["papers"][0]["selected"]


def test_full_pages_and_repeated_reads_have_no_size_or_call_cap(library, sources):
    tools = PaperTools(library, sources, Event())
    identifier = paper_id(sources[0].path)
    for _ in range(40):
        result = tools.call(tool("read_paper", {"paper_id": identifier, "page": 1}))
        assert result["toolResult"]["status"] == "success"
        assert len(payload(result)["text"]) == 10_017
        assert payload(result)["next_offset"] is None
    assert tools.references()[0]["pages"] == [1]
    assert tools.references()[1]["pages"] == []


@pytest.mark.parametrize(
    "name,args",
    [
        ("read_paper", {"paper_id": "/etc/passwd", "page": 1}),
        ("read_paper", {"paper_id": "selected", "page": 0}),
        ("read_paper", {"paper_id": "selected", "page": True}),
        ("read_paper", {"paper_id": "selected", "page": 30}),
        ("read_paper", {"paper_id": "selected", "page": 1, "path": "/etc/passwd"}),
        ("search_papers", {"paper_ids": [], "query": "memory"}),
        ("search_papers", {"paper_ids": ["selected"], "query": ""}),
        ("list_papers", {"scope": "other"}),
        ("list_papers", {"query": "  "}),
        ("search_research", {"query": "  "}),
        ("search_research", {"query": "x" * 501}),
        ("search_research", {"query": "retrieval", "limit": True}),
        ("search_research", {"query": "retrieval", "limit": 11}),
        ("run_shell", {"command": "anything"}),
        ("read_paper", "not an object"),
    ],
)
def test_invalid_requests_return_tool_errors_not_access(library, sources, name, args):
    if isinstance(args, dict):
        args = {k: paper_id(sources[0].path) if v == "selected" else v for k, v in args.items()}
        if "paper_ids" in args:
            args["paper_ids"] = [paper_id(sources[0].path)] * len(args["paper_ids"])
    tools = PaperTools(library, sources, Event())
    result = tools.call(tool(name, args))
    assert result["toolResult"]["status"] == "error"
    assert "error" in payload(result)
    assert not tools.citations


def test_search_returns_full_evidence_and_reports_missing_sources(library, sources):
    from pathlib import Path

    Path(sources[1].path).unlink()
    tools = PaperTools(library, sources, Event())
    result = payload(
        tools.call(
            tool(
                "search_papers",
                {
                    "paper_ids": [paper_id(p.path) for p in sources],
                    "query": "retrieval evidence",
                },
            )
        )
    )
    assert len(result["matches"]) == 2
    assert max(len(m["text"]) for m in result["matches"]) == 10_017
    assert result["errors"][0]["paper_id"] == paper_id(sources[1].path)
    assert tools.events[0]["state"] == "partial"
    assert tools.references()[1]["pages"] == []


def test_converse_loop_pairs_tools_preserves_reasoning_and_accumulates_usage(
    library, sources, monkeypatch
):
    calls, progress = [], []
    identifier = paper_id(sources[0].path)
    reasoning = {"reasoningContent": {"reasoningText": {"text": "opaque", "signature": "sig"}}}

    def converse(_connection, _secrets, operation, body, **_):
        assert operation == "converse"
        calls.append(copy.deepcopy(body))
        if len(calls) == 1:
            content = [
                reasoning,
                {"toolUse": tool("list_papers", {}, "list")},
                {
                    "toolUse": tool(
                        "search_papers", {"paper_ids": [identifier], "query": "memory"}, "search"
                    )
                },
            ]
        elif len(calls) == 2:
            content = [{"toolUse": tool("read_paper", {"paper_id": identifier, "page": 2})}]
        else:
            content = [{"text": f"Evidence [{identifier} p. 2]"}]
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "usage": {"inputTokens": 10, "outputTokens": 2},
        }

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    tools = PaperTools(library, sources, Event(), progress=progress.append)
    body = paper_request_body(Connection(model="test.model"), "Explain", tools, None, [])
    answer, usage = paper_reply(Connection(model="test.model"), {}, body, tools)
    assert "Evidence" in answer and usage == {"inputTokens": 30, "outputTokens": 6}
    assert len(calls) == 3 and len(body["messages"]) == 1
    assert calls[1]["messages"][-2]["content"][0] == reasoning
    results = calls[1]["messages"][-1]["content"]
    assert [r["toolResult"]["toolUseId"] for r in results] == ["list", "search"]
    assert calls[2]["messages"][-1]["content"][0]["toolResult"]["toolUseId"] == "call1"
    for call_id in ("list", "search", "call1"):
        assert [e["state"] for e in progress if e["id"] == call_id] == ["running", "done"]
    assert 2 in tools.references()[0]["pages"]


def test_research_search_in_chat_without_pdfs_falls_back_and_returns_citable_works(
    library, monkeypatch
):
    hosts = []

    def metadata(request):
        host = request.url.host
        hosts.append(host)
        if host == "api.crossref.org":
            return httpx.Response(429, headers={"Retry-After": "3600"})
        if host == "api.datacite.org":
            return httpx.Response(200, json={"data": []})
        if host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W1",
                            "doi": "https://doi.org/10.1234/retrieval",
                            "title": "Retrieval with evidence",
                            "authorships": [{"author": {"display_name": "Maya Chen"}}],
                            "publication_year": 2024,
                            "abstract_inverted_index": {"Verified": [0], "evidence": [1]},
                        },
                        {"id": "https://openalex.org/W2", "title": "Retrieval methods"},
                    ]
                },
            )
        if host == "export.arxiv.org":
            return httpx.Response(404)
        assert host == "api.semanticscholar.org"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"externalIds": {"DOI": "10.1234/retrieval"}, "title": "Duplicate"},
                    {"externalIds": {"DOI": "10.1234/another"}, "title": "Retrieval review"},
                ]
            },
        )

    def resolver(store, cancel):
        client = httpx.Client(transport=httpx.MockTransport(metadata))
        return MetadataResolver(store, cancel, client=client, interval=0)

    def converse(_connection, _secrets, _operation, body, **_):
        assert "search_research" in {t["toolSpec"]["name"] for t in body["toolConfig"]["tools"]}
        if len(body["messages"]) == 1:
            content = [{"toolUse": tool("search_research", {"query": "retrieval", "limit": 3})}]
        else:
            result = payload(body["messages"][-1]["content"][0])
            assert [r["url"] for r in result["results"]] == [
                "https://doi.org/10.1234/retrieval",
                "https://openalex.org/W2",
                "https://doi.org/10.1234/another",
            ]
            assert result["results"][0]["authors"] == "Maya Chen"
            assert result["results"][0]["year"] == "2024"
            assert result["results"][0]["abstract_excerpt"] == "Verified evidence"
            assert "Crossref" in result["errors"][0]["error"]
            content = [
                {"text": "Try [Retrieval with evidence](https://doi.org/10.1234/retrieval)."}
            ]
        return {"output": {"message": {"content": content}}}

    monkeypatch.setattr(paper_tools, "MetadataResolver", resolver)
    monkeypatch.setattr(paper_tools, "aws_call", converse)
    tools = PaperTools(library, [], Event())
    connection = Connection(model="test.model")
    body = paper_request_body(connection, "Find research on retrieval", tools, None, [])
    answer, _ = paper_reply(connection, {}, body, tools)
    assert "https://doi.org/10.1234/retrieval" in answer
    assert hosts.count("api.crossref.org") == 1
    assert tools.events[0]["state"] == "partial"
    assert "3 research results" in tools.events[0]["detail"]
    assert not tools.citations


def test_cancel_after_model_response_prevents_tools_and_next_request(library, sources, monkeypatch):
    cancelled = Event()

    def converse(*_, **__):
        cancelled.set()
        return {"output": {"message": {"content": [{"toolUse": tool("list_papers", {})}]}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    tools = PaperTools(library, sources, cancelled)
    with pytest.raises(ChatError, match="Cancelled"):
        paper_reply(Connection(model="test.model"), {}, {}, tools)
    assert tools.calls == 0


@pytest.mark.parametrize("limit", [1, 3, 20, 23])
def test_configurable_iteration_limit_requests_final_answer(library, sources, monkeypatch, limit):
    tools = PaperTools(library, sources, Event())
    calls = []

    def converse(*args, **_):
        calls.append(copy.deepcopy(args[-1]))
        return {"output": {"message": {"content": [{"toolUse": tool("list_papers", {})}]}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    with pytest.raises(ChatError, match=f"{limit}-iteration limit"):
        paper_reply(
            Connection(model="test.model", max_iterations=limit), {}, {"messages": []}, tools
        )
    assert len(calls) == limit
    assert tools.calls == limit - 1
    assert "final iteration" in calls[-1]["system"][-1]["text"]


def test_final_iteration_can_return_answer(library, sources, monkeypatch):
    def converse(*args, **_):
        body = args[-1]
        if body.get("system"):
            content = [{"text": "Answer from available evidence"}]
        else:
            content = [{"toolUse": tool("list_papers", {})}]
        return {"output": {"message": {"content": content}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    answer, _ = paper_reply(
        Connection(model="test.model", max_iterations=2),
        {},
        {"messages": []},
        PaperTools(library, sources, Event()),
    )
    assert answer == "Answer from available evidence"


def test_large_batch_runs_concurrently_preserves_pairing_and_shared_cache(
    library, sources, monkeypatch
):
    tools = PaperTools(library, sources, Event())
    barrier = Barrier(40)
    execute = tools.execute
    preparations = []
    prepare = paper_tools.prepare_text

    def extract(*args):
        preparations.append(args[1])
        return prepare(*args)

    def concurrent_execute(*args):
        barrier.wait(timeout=10)  # Sequential execution cannot pass this barrier.
        return execute(*args)

    monkeypatch.setattr(paper_tools, "prepare_text", extract)
    monkeypatch.setattr(tools, "execute", concurrent_execute)
    requests = []

    def converse(*args, **_):
        requests.append(copy.deepcopy(args[-1]))
        if len(requests) == 1:
            content = [
                {
                    "toolUse": tool(
                        "read_paper",
                        {
                            "paper_id": paper_id(sources[i % 2].path),
                            "page": 1,
                        },
                        str(i),
                    )
                }
                for i in range(40)
            ]
        else:
            content = [{"text": "Read all requested evidence"}]
        return {"output": {"message": {"content": content}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    paper_reply(Connection(model="test.model"), {}, {"messages": []}, tools)
    results = requests[-1]["messages"][-1]["content"]
    assert [r["toolResult"]["toolUseId"] for r in results] == [str(i) for i in range(40)]
    assert all(r["toolResult"]["status"] == "success" for r in results)
    assert len(preparations) == 2  # Each PDF prepared once, despite simultaneous calls.
    assert all(r["pages"] == [1] for r in tools.references())
    assert len(tools.events) == tools.calls == 40


def test_search_has_no_paper_query_cap_and_a_model_adjustable_result_limit(
    library, tmp_path, monkeypatch
):
    papers = []
    for i in range(12):
        path = tmp_path / f"{i}.pdf"
        path.write_bytes(b"pdf")
        papers.append(Paper(str(path), str(i)))
    monkeypatch.setattr(paper_tools, "prepare_text", lambda *_: PaperText(["evidence " * 1000] * 9))
    tools = PaperTools(library, papers, Event())

    def search(**extra):
        args = {"paper_ids": [paper_id(p.path) for p in papers], "query": "evidence " * 100}
        return tools.call(tool("search_papers", {**args, **extra}))

    result = search()
    assert result["toolResult"]["status"] == "success"
    assert len(payload(result)["matches"]) == paper_tools.SEARCH_LIMIT
    assert payload(result)["total_matches"] == 108
    assert all(len(m["text"]) == 9000 for m in payload(result)["matches"])
    assert len(payload(search(limit=50))["matches"]) == 50
    assert len(payload(search(limit=2))["matches"]) == 2
    assert search(limit=51)["toolResult"]["status"] == "error"


def test_parallel_failure_does_not_erase_successful_citations(library, sources, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    tools = PaperTools(library, sources, Event())
    complete = Event()
    execute = tools.execute

    def mixed(name, args, event):
        if name == "bad":
            assert complete.wait(5)
            raise ChatError("Unavailable source")
        return execute(name, args, event)

    def progress(event):
        if event["state"] == "done":
            complete.set()

    monkeypatch.setattr(tools, "execute", mixed)
    tools.progress = progress
    with ThreadPoolExecutor(max_workers=2) as executor:
        failure = executor.submit(tools.call, tool("bad", {}, "bad"))
        success = executor.submit(
            tools.call,
            tool(
                "read_paper",
                {
                    "paper_id": paper_id(sources[0].path),
                    "page": 1,
                },
                "good",
            ),
        )
    assert success.result()["toolResult"]["status"] == "success"
    assert failure.result()["toolResult"]["status"] == "error"
    assert tools.references()[0]["pages"] == [1]


def test_changed_file_cannot_reuse_stale_evidence(library, sources):
    from pathlib import Path

    tools = PaperTools(library, sources, Event())
    use = tool("read_paper", {"paper_id": paper_id(sources[0].path), "page": 1})
    tools.call(use)
    Path(sources[0].path).write_bytes(b"Replacement content")
    result = tools.call(use)
    assert "changed" in payload(result)["error"]


def test_ocr_failure_is_a_tool_result_not_an_aborted_conversation(library, sources, monkeypatch):
    def fail(*_args):
        raise RuntimeError("internal file and engine diagnostics")

    monkeypatch.setattr(paper_tools, "prepare_text", fail)
    tools = PaperTools(library, sources, Event())
    result = tools.call(tool("read_paper", {"paper_id": paper_id(sources[0].path), "page": 1}))
    assert result["toolResult"]["status"] == "error"
    assert "Local text recognition failed" in payload(result)["error"]
    assert "diagnostics" not in json.dumps(result)
    assert tools.events[-1]["state"] == "error"


def test_cancellation_during_parallel_batch_stops_next_model_request(library, sources, monkeypatch):
    tools = PaperTools(library, sources, Event())
    barrier = Barrier(4)
    requests = []

    def execute(*_):
        barrier.wait(timeout=5)
        tools.cancelled.set()
        paper_tools.check_cancelled(tools.cancelled)

    def converse(*args, **_):
        requests.append(args)
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": tool("list_papers", {}, str(i))} for i in range(4)]
                }
            }
        }

    monkeypatch.setattr(tools, "execute", execute)
    monkeypatch.setattr(paper_tools, "aws_call", converse)
    with pytest.raises(ChatError, match="Cancelled"):
        paper_reply(Connection(model="test.model"), {}, {"messages": []}, tools)
    assert len(requests) == 1


def test_read_chat_pages_back_from_the_latest_turns(library):
    from papercraft.ai import ChatStore

    store = ChatStore(library)
    key = store.create_conversation()
    for index in range(25):
        store.append(key, {"question": f"Q{index}", "answer": f"A{index}"})
    tools = PaperTools(library, [], Event(), chats=store)
    latest = payload(tools.call(tool("read_chat", {"thread_id": key})))
    assert [t["index"] for t in latest["turns"]] == [22, 23, 24]
    assert latest["total_turns"] == 25 and latest["next_before"] == 22
    older = payload(tools.call(tool("read_chat", {"thread_id": key, "limit": 20, "before": 22})))
    assert [t["index"] for t in older["turns"]] == list(range(2, 22))
    first = payload(tools.call(tool("read_chat", {"thread_id": key, "before": 2})))
    assert [t["answer"] for t in first["turns"]] == ["A0", "A1"]
    assert first["next_before"] is None
    for args in ({"thread_id": "missing"}, {"thread_id": key, "limit": 21}):
        assert "error" in payload(tools.call(tool("read_chat", args)))
    no_chats = PaperTools(library, [], Event())
    assert "error" in payload(no_chats.call(tool("read_chat", {"thread_id": key})))

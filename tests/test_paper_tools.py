import copy
import json
from threading import Event

import pytest

from papercraft import paper_tools
from papercraft.ai import ChatError, Connection
from papercraft.library import Paper
from papercraft.ocr import PaperText
from papercraft.paper_tools import PaperTools, paper_id, paper_reply, paper_request_body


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
    tools = PaperTools(library, papers, Event())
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
    assert source["selected_papers"]["total"] == 1000
    assert len(source["selected_papers"]["papers"]) == 20
    assert source["selected_papers"]["next_offset"] == 20
    assert "/private/" not in raw and "paper_passages" not in raw
    assert len(raw) < 15_000
    assert len(body["toolConfig"]["tools"]) == 3
    page = payload(tools.call(tool("list_papers", {"offset": 20})))
    assert page["papers"][0]["title"] == "Title 20"
    assert page["next_offset"] == 40


def test_read_pages_are_bounded_and_long_pages_are_reachable(library, sources):
    tools = PaperTools(library, sources, Event())
    identifier = paper_id(sources[0].path)
    first = payload(tools.call(tool("read_paper", {"paper_id": identifier, "page": 1})))
    assert len(first["text"]) == 8000 and first["next_offset"] == 8000
    rest = payload(
        tools.call(
            tool("read_paper", {"paper_id": identifier, "page": 1, "offset": first["next_offset"]})
        )
    )
    assert rest["next_offset"] is None
    assert len(first["text"] + rest["text"]) == 10_017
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
        ("search_papers", {"paper_ids": ["selected"] * 9, "query": "memory"}),
        ("search_papers", {"paper_ids": ["selected"], "query": ""}),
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


def test_search_returns_bounded_evidence_and_reports_missing_sources(library, sources):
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
    assert result["matches"] and len(result["matches"]) <= 6
    assert all(len(m["text"]) <= 800 for m in result["matches"])
    assert result["errors"][0]["paper_id"] == paper_id(sources[1].path)
    assert tools.events[0]["state"] == "partial"
    assert tools.references()[1]["pages"] == []


def test_converse_loop_pairs_tools_preserves_reasoning_and_accumulates_usage(
    library, sources, monkeypatch
):
    calls, progress = [], []
    identifier = paper_id(sources[0].path)
    reasoning = {"reasoningContent": {"reasoningText": {"text": "opaque", "signature": "sig"}}}

    def converse(_connection, _secrets, operation, body):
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
    assert [e["state"] for e in progress] == ["running", "done"] * 3
    assert 2 in tools.references()[0]["pages"]


def test_cancel_after_model_response_prevents_tools_and_next_request(library, sources, monkeypatch):
    cancelled = Event()

    def converse(*_):
        cancelled.set()
        return {"output": {"message": {"content": [{"toolUse": tool("list_papers", {})}]}}}

    monkeypatch.setattr(paper_tools, "aws_call", converse)
    tools = PaperTools(library, sources, cancelled)
    with pytest.raises(ChatError, match="Cancelled"):
        paper_reply(Connection(model="test.model"), {}, {}, tools)
    assert tools.calls == 0


def test_result_budget_and_round_limit(library, sources, monkeypatch):
    tools = PaperTools(library, sources, Event())
    monkeypatch.setattr(paper_tools, "MAX_RESULT_CHARACTERS", 100)
    result = tools.call(tool("read_paper", {"paper_id": paper_id(sources[0].path), "page": 1}))
    assert result["toolResult"]["status"] == "error" and not tools.citations
    monkeypatch.setattr(paper_tools, "MAX_ROUNDS", 2)
    monkeypatch.setattr(
        paper_tools,
        "aws_call",
        lambda *_: {"output": {"message": {"content": [{"toolUse": tool("list_papers", {})}]}}},
    )
    with pytest.raises(ChatError, match="too many"):
        paper_reply(Connection(model="test.model"), {}, {"messages": []}, tools)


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

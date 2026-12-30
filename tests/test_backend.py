import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from papercraft.backend import Service, UserError


class Recorder:
    def __init__(self):
        self.events = []
        self.changed = threading.Condition()

    def __call__(self, event, data):
        with self.changed:
            self.events.append((event, data))
            self.changed.notify_all()

    def first(self, name, timeout=20):
        deadline = time.monotonic() + timeout
        with self.changed:
            while time.monotonic() < deadline:
                for event, data in self.events:
                    if event == name:
                        return data
                self.changed.wait(0.1)
        raise TimeoutError(name)

    def done(self, job_id, timeout=20):
        deadline = time.monotonic() + timeout
        with self.changed:
            while time.monotonic() < deadline:
                for event, data in self.events:
                    if event == "job.done" and data["id"] == job_id:
                        return data
                self.changed.wait(0.1)
        raise TimeoutError(job_id)


@pytest.fixture
def service(tmp_path, make_pdf):
    folder = tmp_path / "papers"
    make_pdf(folder / "memory.pdf", title="Compact memory for retrieval")
    make_pdf(folder / "nested" / "graphs.pdf", title="Graph attention at scale")
    events = Recorder()
    service = Service(tmp_path / "data", events)
    service.events = events
    state = service.rpc_library_open(str(folder))
    index = next(data for event, data in events.events if event == "library.indexing")
    assert events.done(index["job"])["result"]["total"] == 2
    service.folder = folder
    assert state["root"] == str(folder.resolve())
    return service


def test_library_state_tags_shelves_and_recent(service):
    state = service.rpc_library_state()
    titles = sorted(p["title"] for p in state["papers"])
    assert titles == ["Compact memory for retrieval", "Graph attention at scale"]
    path = next(p["path"] for p in state["papers"] if p["title"].startswith("Compact"))

    tag = service.rpc_tags_save("Retrieval", "#3368dc")
    service.rpc_tags_assign(path, [tag["id"]])
    service.rpc_library_setSeed([path], True)
    service.rpc_library_setPage(path, 2)
    state = service.rpc_library_state()
    paper = next(p for p in state["papers"] if p["path"] == path)
    assert [t["name"] for t in paper["tags"]] == ["Retrieval"]
    assert paper["seed"] and paper["page"] == 2
    assert state["recent"] == [path]
    assert state["tags"][0]["count"] == 1
    # Reopening the service keeps the folder and reading position.
    restarted = Service(service.data_dir, lambda *_: None)
    assert restarted.rpc_app_init()["root"] == str(service.folder.resolve())
    assert next(p for p in restarted.papers if p.path == path).page == 2


def test_ai_tag_suggestions_use_topic_tags_and_the_chosen_connection(service, monkeypatch):
    from papercraft import ai

    paper = next(p for p in service.papers if p.title.startswith("Compact"))
    agents = service.rpc_tags_save("Agent Graphs", "#3368dc")
    unread = service.rpc_tags_save("To read", "#ca8b59")
    memory = service.rpc_tags_save("Memory", "#6292c9")
    service.rpc_tags_setProgress(unread["id"], True)
    service.rpc_tags_assign(paper.path, [memory["id"]])
    assert {t["name"]: t["progress"] for t in service.rpc_library_state()["tags"]} == {
        "Agent Graphs": False,
        "Memory": False,
        "To read": True,
    }
    with pytest.raises(UserError, match="Add a Bedrock connection"):
        service.rpc_tags_suggest(paper.path)
    for name in ("Chat", "Tagger"):
        service.rpc_ai_save({"name": name, "auth": "profile", "model": name.lower()})
    tagger = next(c for c in service.chat_store.connections() if c.name == "Tagger")
    service.rpc_ai_setTagConnection(tagger.id)
    assert service.rpc_ai_list()["tagConnection"] == tagger.id
    seen = {}

    def reply(connection, secrets, body):
        seen["model"] = connection.model
        seen["prompt"] = "\n".join(part["text"] for part in body["messages"][0]["content"])
        answer = '["agent graphs", "To Read", "memory", "Retrieval", "retrieval", "", 7]'
        return "Sure:\n```json\n" + answer + "\n```", {}

    monkeypatch.setattr(ai, "bedrock_reply", reply)
    job = service.rpc_tags_suggest(paper.path)["job"]
    result = service.events.done(job)["result"]
    assert seen["model"] == "tagger"
    assert '["Agent Graphs", "Memory"]' in seen["prompt"]  # Progress tags stay private.
    assert "Compact memory for retrieval" in seen["prompt"]
    # Existing spelling and colors are kept; progress and already-assigned tags are dropped.
    assert result == [
        {"name": "Agent Graphs", "id": agents["id"], "color": "#3368dc"},
        {"name": "Retrieval", "id": None, "color": None},
    ]
    limited = '["Graph  Attention"]\n\n[Output limit reached.]'
    assert ai.parse_tags(limited, ["Graph  Attention"]) == ["Graph  Attention"]
    with pytest.raises(ai.ChatError, match="no usable tags"):
        ai.parse_tags("I cannot help with that.", [])


def test_tag_counts_cover_only_the_open_folder(service, make_pdf, tmp_path):
    tag = service.rpc_tags_save("Retrieval", "#3368dc")
    for paper in service.papers:
        service.rpc_tags_assign(paper.path, [tag["id"]])
    assert service.rpc_library_state()["tags"][0]["count"] == 2
    other = tmp_path / "other"
    make_pdf(other / "solo.pdf", title="An untagged paper")
    service.rpc_library_open(str(other))
    index = [data for event, data in service.events.events if event == "library.indexing"][-1]
    service.events.done(index["job"])
    assert service.rpc_library_state()["tags"][0]["count"] == 0


def test_thumbnails_render_once_and_are_cached(service):
    path = service.papers[0].path
    assert service.rpc_thumbs_get([path]) == {}
    ready = service.events.first("thumb.ready")
    assert ready["path"] == path
    assert (service.thumbs / ready["name"]).stat().st_size > 1000
    assert service.rpc_thumbs_get([path]) == {path: ready["name"]}


def test_annotations_round_trip_with_recovery_draft(service):
    path = service.papers[0].path
    opened = service.rpc_pdf_open(path)
    assert opened["marks"] == [] and opened["readOnly"] == "" and opened["view"] == path
    ink = {
        "id": "papercraft-ink",
        "page": 0,
        "kind": "ink",
        "color": "#245ace",
        "width": 2,
        "opacity": 1,
        "paths": [[[72, 100], [140, 110]]],
        "quads": [],
    }
    highlight = {
        **ink,
        "id": "papercraft-highlight",
        "kind": "highlight",
        "color": "#ffd32d",
        "opacity": 0.45,
        "paths": [],
        "quads": [[[50, 60], [200, 60], [200, 74], [50, 74]]],
    }
    service.rpc_pdf_draft(path, [ink])
    assert service.rpc_pdf_open(path)["draft"][0]["id"] == "papercraft-ink"
    saved = service.rpc_pdf_save(path, [ink, highlight])
    assert {m["id"] for m in saved["marks"]} == {"papercraft-ink", "papercraft-highlight"}
    assert saved["draft"] is None and saved["view"] != path
    with pytest.raises(ValueError):
        service.rpc_pdf_save(path, [{**ink, "page": 9}])


def test_recovery_draft_saves_only_onto_the_pdf_it_was_made_for(service):
    path = service.papers[0].path
    service.rpc_pdf_open(path)
    ink = {
        "id": "papercraft-late",
        "page": 0,
        "kind": "ink",
        "color": "#245ace",
        "width": 2,
        "opacity": 1,
        "paths": [[[72, 100], [140, 110]]],
        "quads": [],
    }
    service.rpc_pdf_draft(path, [ink])
    service.rpc_pdf_close(path)
    original = Path(path).read_bytes()
    Path(path).write_bytes(original + b"\n%changed elsewhere\n")
    with pytest.raises(ValueError, match="older PDF"):
        service.rpc_pdf_saveDraft(path)
    Path(path).write_bytes(original)
    assert service.rpc_pdf_saveDraft(path) is True
    assert [m["id"] for m in service.rpc_pdf_open(path)["marks"]] == ["papercraft-late"]


def test_notes_reviews_and_citations(service):
    note = service.rpc_notes_create("Reading list", "- [ ] [Memory · p.1](file:///x#page=1)")
    service.rpc_notes_save(note["id"], {"title": "Weekly reading", "ignored": "x"})
    assert [n["title"] for n in service.rpc_notes_list()] == ["Weekly reading"]

    state = service.rpc_review_state()
    assert state["reviews"][0]["name"] == "Default review" and len(state["entries"]) == 2
    first = state["entries"][0]["source"]
    service.rpc_review_update([first], decision="Included", note="Core")
    entry = next(e for e in service.rpc_review_state()["entries"] if e["source"] == first)
    assert (entry["decision"], entry["note"]) == ("Included", "Core")
    with pytest.raises(UserError):
        service.rpc_review_update([first], decision="Accepted")
    assert service.rpc_review_format([first], "BibTeX").startswith("@misc{")
    assert service.rpc_review_citePaper(service.papers[0].path, "LaTeX").startswith(r"\cite{")
    assert len(service.rpc_review_remove([first])["entries"]) == 2, "Default keeps folder papers"
    created = service.rpc_review_create("Memory survey")
    assert created["reviews"][-1]["name"] == "Memory survey" and created["entries"] == []
    service.rpc_review_add([entry["paper"]])
    service.rpc_review_update([first], note="Added by accident")
    assert service.rpc_review_remove([first])["entries"] == []
    added = service.rpc_review_add([entry["paper"]])
    assert added["ids"] == [first] and added["entries"][0]["note"] == ""


def test_chat_requires_a_connection_and_saves_drafts(service):
    conversation = service.rpc_chat_create()
    service.rpc_chat_saveDraft(conversation, "What is new here?", {"text": "quoted", "page": 1})
    loaded = service.rpc_chat_get(conversation)
    assert loaded["conversation"]["draft"] == "What is new here?"
    assert loaded["conversation"]["quote"]["text"] == "quoted"
    with pytest.raises(UserError, match="Bedrock connection"):
        service.rpc_chat_send(conversation, "Hello")


def test_note_ink_uses_the_notebook_stroke_format(service):
    note = service.rpc_notes_create("Sketch")
    strokes = [{"c": "#3569ce", "w": 2.2, "p": [[30, 40], [80, 45]]}]
    saved = service.rpc_notes_save(note["id"], {"ink": strokes})
    assert json.loads(saved["ink"]) == strokes
    with pytest.raises(UserError):
        service.rpc_notes_save(note["id"], {"ink": [{"c": "#000000"}]})


def test_side_chats_and_mentions_are_validated(service):
    assert service.clean_mentions(
        [{"thread_id": "abc", "title": "x" * 300}, {"title": "no id"}, "bad"]
    ) == [{"thread_id": "abc", "title": "x" * 120}]
    with pytest.raises(UserError, match="Bedrock connection"):
        service.rpc_chat_sendSide("pane", "Follow up", parent={"thread_id": "abc"})
    with pytest.raises(UserError, match="shorter passage"):
        service.rpc_chat_sendSide("pane", "Follow up", quote={"text": "x" * 12_001})


def test_preview_reports_papers_without_a_pdf(service, monkeypatch):
    def unavailable(*_args, **_kwargs):
        from papercraft.references import DiscoveryError

        raise DiscoveryError("No readable online PDF was found.")

    monkeypatch.setattr("papercraft.preview_pdf.prepare_preview", unavailable)
    started = service.rpc_paper_preview({"id": "doi:10.1/x", "title": "Elsewhere"})
    assert service.events.done(started["job"])["error"] == "No readable online PDF was found."


def test_alphaxiv_ids_come_from_links_pdfs_and_exact_arxiv_titles(service, monkeypatch):
    from papercraft.doi_matching import PdfEvidence

    paper = service.papers[0]
    found = lambda refresh=False: service.events.done(  # noqa: E731
        service.rpc_paper_arxiv(paper.path, refresh=refresh)["job"]
    )
    calls = 0

    def search(provider, _request, *, doi="", query=""):
        nonlocal calls
        calls += 1
        assert provider == "arxiv"
        if doi:
            return by_doi.get(doi, [])
        assert query == paper.title
        return results

    monkeypatch.setattr("papercraft.metadata_providers.lookup", search)
    by_doi = {
        "10.48550/arxiv.9999.00001": [
            {"DOI": "10.48550/arxiv.9999.00001", "title": ["Cited Other Paper With Long Title"]}
        ]
    }
    results = [
        {"DOI": "10.48550/arxiv.2401.00001", "title": [paper.title.upper()]},
        {"DOI": "10.48550/arxiv.2401.00002", "title": ["A different paper"]},
    ]
    # A body-text or title-page footnote citation to another arXiv paper must not hijack this paper.
    monkeypatch.setattr(
        "papercraft.doi_matching.pdf_evidence",
        lambda *_args: PdfEvidence(
            identifiers=["10.1/x", "10.48550/arxiv.9999.00001"],
            frontmatter="Companion note: Cited Other Paper With Long Title (arXiv:9999.00001)",
        ),
    )
    assert found()["result"] == {"id": "2401.00001", "manual": False}
    # A second lookup reuses the cached ID without hitting arXiv again.
    prior_calls = calls
    assert found()["result"] == {"id": "2401.00001", "manual": False}
    assert calls == prior_calls

    results.append({"DOI": "10.48550/arxiv.2401.00003", "title": [paper.title]})
    assert found(refresh=True)["result"] == {"id": "", "manual": False}

    # A front-page arXiv stamp identifies the paper directly.
    monkeypatch.setattr(
        "papercraft.doi_matching.pdf_evidence",
        lambda *_args: PdfEvidence(
            identifiers=["10.48550/arxiv.1706.03762"],
            frontmatter="arXiv:1706.03762v7 [cs.CL] 2 Aug 2023",
        ),
    )
    assert found(refresh=True)["result"] == {"id": "1706.03762", "manual": False}

    assert (
        service.rpc_paper_linkArxiv(paper.path, "https://arxiv.org/abs/2312.99999v3")
        == "2312.99999"
    )
    assert found()["result"] == {"id": "2312.99999", "manual": True}
    with pytest.raises(UserError, match="arXiv ID"):
        service.rpc_paper_linkArxiv(paper.path, "not an id")
    assert service.rpc_paper_linkArxiv(paper.path, "") == ""
    assert found()["result"] == {"id": "1706.03762", "manual": False}


def test_note_typed_before_switching_reviews_stays_in_its_review(service):
    first = service.rpc_review_state()
    source = first["entries"][0]["source"]
    other = service.rpc_review_create("Second", seeds=False)["current"]
    service.rpc_review_add([first["entries"][0]["paper"]])
    service.rpc_review_update([source], review=first["current"], note="Default note")
    assert next(e for e in service.rpc_review_state()["entries"])["note"] == ""
    service.rpc_review_select(first["current"])
    entry = next(e for e in service.rpc_review_state()["entries"] if e["source"] == source)
    assert entry["note"] == "Default note" and other != first["current"]


def test_instant_jobs_release_their_slot(tmp_path):
    events = Recorder()
    empty = tmp_path / "empty"
    empty.mkdir()
    service = Service(tmp_path / "data", events)
    service.rpc_library_open(str(empty))
    announced = events.first("library.indexing")
    events.done(announced["job"])
    assert service.index_job is None


def test_source_update_installs_from_a_check_result(service, monkeypatch):
    from papercraft.updates import Update

    found = Update("9.0.0", "v9.0.0", "https://example", "a" * 40, "b" * 40)
    monkeypatch.setattr("papercraft.updates.execute", lambda install=None, installed=False: found)
    checked = service.events.done(service.rpc_updates_check()["job"])["result"]
    assert checked["installer"] is False and checked["tag"] == "v9.0.0"

    installed = []
    monkeypatch.setattr("papercraft.updates.execute", lambda update=None: installed.append(update))
    started = service.rpc_updates_install(checked)
    assert service.events.done(started["job"])["error"] == ""
    assert installed == [found]


def test_installed_update_offer_is_for_electron_only(service, monkeypatch):
    from papercraft.updates import Update

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    found = Update(
        "9.0.0", "v9.0.0", "https://github.com/aritroCoder/papercraft/releases/tag/v9.0.0"
    )

    def check(installed):
        assert installed
        return found

    monkeypatch.setattr("papercraft.updates.execute", check)
    checked = service.events.done(service.rpc_updates_check()["job"])["result"]
    assert checked["installer"] and service.rpc_updates_offer() == checked
    with pytest.raises(UserError, match="desktop app"):
        service.rpc_updates_install(checked)
    monkeypatch.setattr("papercraft.backend.__version__", found.version)
    assert service.rpc_updates_offer() is None


def test_found_release_survives_restart_until_reached(service, monkeypatch):
    newer = {"version": "9.0.0", "tag": "v9.0.0", "installer": False}
    service.prefs.update(update=newer)
    assert service.rpc_app_init()["update"] == newer
    monkeypatch.setattr("papercraft.backend.__version__", "9.0.0")
    assert service.rpc_app_init()["update"] is None
    service.prefs.update(update={**newer, "installer": True}, updateChecked=1)
    monkeypatch.setattr("papercraft.backend.__version__", "0.0.1")
    assert service.rpc_app_init()["update"] is None
    service.prefs.update(update={**newer, "version": "9.1.0-rc1"})
    monkeypatch.setattr("papercraft.backend.__version__", "9.0.0")
    assert service.rpc_app_init()["update"] is None


def test_map_state_starts_from_seed_shelf(service):
    path = service.papers[0].path
    service.rpc_library_setSeed([path], True)
    graph = service.rpc_map_state(latest=True)
    assert [n["id"] for n in graph["nodes"]] == ["local:" + path]
    assert graph["levels"] == {"local:" + path: 0}


def test_stdio_protocol(tmp_path):
    process = subprocess.Popen(
        [sys.executable, "-m", "papercraft.backend", "--data-dir", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        # How the frozen Windows service opens stdio; requests are still UTF-8.
        env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252:surrogateescape"},
    )
    try:
        assert json.loads(process.stdout.readline())["event"] == "ready"
        for request in (
            {"id": 1, "method": "app.paths"},
            {"id": 2, "method": "no.such"},
            {"id": 3, "method": "notes.create"},
            {"id": 4, "method": "chat.saveDraft", "params": {"id": "x", "text": "“é”"}},
        ):
            process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        process.stdin.flush()
        replies = {}
        while len(replies) < 4:
            message = json.loads(process.stdout.readline())
            replies[message["id"]] = message
        assert replies[1]["result"]["dataDir"] == str(tmp_path.resolve())
        assert replies[2]["error"] == "Unknown method no.such"
        assert replies[3]["error"] == "Choose a library folder first."
        assert replies[4].get("result") is True, replies[4]
    finally:
        process.stdin.close()
        process.wait(10)


def research_chat(service, monkeypatch, **values):
    from papercraft import paper_tools

    service.rpc_ai_save(
        {"model": "research.test", "auth": "api_key", "max_iterations": 2, **values},
        {"api_key": "not-for-export"},
        sessionOnly=True,
    )
    monkeypatch.setattr(service, "title_config", lambda _: None)
    monkeypatch.setattr(
        paper_tools,
        "aws_call",
        lambda *a, **kw: {
            "output": {"message": {"role": "assistant", "content": [{"text": "answer"}]}},
            "usage": {"inputTokens": 12},
        },
    )
    return service.rpc_chat_create()


def test_research_collection_is_prospective_opt_in_and_switches_folders(
    service, monkeypatch, tmp_path
):
    from papercraft.research_data import FILENAME

    conversation = research_chat(service, monkeypatch)
    initial = service.rpc_research_status()
    assert not initial["enabled"]
    assert not Path(initial["folder"]).exists()

    def send(text):
        job = service.rpc_chat_send(conversation, text)
        assert service.events.done(job["job"])["result"]["answer"] == "answer"

    send("Before")
    assert not Path(initial["folder"]).exists()
    custom = tmp_path / "private data #1"
    custom.mkdir()
    (custom / "keep.txt").write_text("unrelated")
    service.rpc_research_configure({"folder": str(custom)})
    assert not (custom / FILENAME).exists()
    service.rpc_research_configure({"enabled": True})
    assert service.rpc_research_status()["count"] == 0
    send("New")
    restarted = Service(service.data_dir, lambda *_: None)
    status = restarted.rpc_research_status()
    assert status["folder"] == str(custom) and status["enabled"] and status["count"] == 1
    assert status["items"][0]["summary"] == "New"
    with pytest.raises(ValueError):
        service.rpc_research_configure({"folder": str(custom / "keep.txt")})
    assert service.rpc_research_status()["folder"] == str(custom)
    service.rpc_research_configure({"folder": initial["folder"]})
    send("Another")
    service.rpc_research_configure({"enabled": False})
    send("Off")
    assert service.rpc_research_status()["count"] == 1
    assert restarted.rpc_research_status()["items"] == status["items"]
    service.rpc_research_configure({"folder": str(custom)})
    assert service.rpc_research_delete()["count"] == 0
    assert (custom / "keep.txt").read_text() == "unrelated"
    assert len(service.rpc_chat_get(conversation)["turns"]) == 4


def test_research_collects_parallel_calls_reasoning_and_evidence(service, monkeypatch, tmp_path):
    from papercraft import ai, paper_tools

    conversation = research_chat(
        service,
        monkeypatch,
        additional='{"thinking":{"budget_tokens":2048},"apiKey":"also-private"}',
    )
    paper = service.papers[0]
    identifier = paper_tools.paper_id(paper.path)
    calls = [
        {"toolUseId": "a", "name": "read_paper", "input": {"paper_id": identifier, "page": 1}},
        {"toolUseId": "b", "name": "read_paper", "input": {"paper_id": identifier, "page": 999}},
    ]
    results = iter(
        [
            {
                "output": {
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "reasoningContent": {
                                    "reasoningText": {"text": "Plan", "signature": "private"}
                                }
                            },
                            {"reasoningContent": {"redactedContent": b"private"}},
                            *({"toolUse": call} for call in calls),
                        ],
                    }
                },
                "usage": {"inputTokens": 30, "reasoningTokens": 8},
                "stopReason": "tool_use",
            },
            {
                "output": {
                    "message": {
                        "role": "assistant",
                        "content": [{"text": f"Evidence [{identifier} p. 1]"}],
                    }
                },
                "stopReason": "end_turn",
                "usage": {"inputTokens": 50},
            },
        ]
    )
    monkeypatch.setattr(paper_tools, "aws_call", ai.aws_call)
    attempts = []

    def provider(*args):
        attempts.append(True)
        if len(attempts) == 1:
            raise ai.service_error("429", "please wait")
        return next(results)

    monkeypatch.setattr(ai, "aws_request", provider)
    monkeypatch.setattr(ai.time, "sleep", lambda _: None)
    service.rpc_research_configure({"enabled": True})
    job = service.rpc_chat_send(conversation, "Evidence?", sources=[paper.path])
    reply = service.events.done(job["job"])
    assert not reply["error"]
    (item,) = service.rpc_research_status()["items"]
    service.rpc_research_feedback(item["id"], 1, "Checked")
    record = service.rpc_research_read(item["id"])
    assert record["feedback"]["rating"] == 1 and record["feedback"]["correction"] == "Checked"
    assert record["episode_id"] == conversation
    assert record["answer"] == reply["result"]["answer"]
    assert record["usage"]["inputTokens"] == 80
    assert len(record["request"]["messages"]) == 1
    assert record["request"]["additionalModelRequestFields"] == {
        "thinking": {"budget_tokens": 2048}
    }
    assert record["request"]["toolConfig"]["tools"]
    first, last = record["steps"]
    assert first["retries"][0]["code"] == "429"
    assert last["reasoning_tokens"] is None and first["reasoning_tokens"] == 8
    assert first["message"]["content"][0]["reasoningContent"]["reasoningText"] == {"text": "Plan"}
    assert first["message"]["content"][1]["reasoningContent"] == {"redacted": True}
    assert [v["toolUse"] for v in first["message"]["content"][2:]] == calls
    assert last["system"][:-1] == first["system"]
    assert [t["id"] for t in first["tools"]] == ["a", "b"]
    success, failure = [t["result"]["toolResult"] for t in first["tools"]]
    assert "Abstract" in success["content"][0]["json"]["text"]
    assert failure["status"] == "error"
    assert "pages" not in record["documents"][0]
    target = tmp_path / "data.jsonl"
    service.rpc_research_export(str(target))
    assert json.loads(target.read_text()) == record
    for secret in ("private", "not-for-export", paper.path):
        assert secret not in target.read_text()
    assert service.rpc_research_delete(conversation)["count"] == 0


def test_research_side_activity_and_auxiliary_scopes(service, monkeypatch):
    from papercraft import ai, paper_tools

    research_chat(service, monkeypatch)
    monkeypatch.setattr(ai, "aws_call", paper_tools.aws_call)
    service.rpc_research_configure({"enabled": True})

    def side():
        job = service.rpc_chat_sendSide("panel", "Side question")
        assert not service.events.done(job["job"])["error"]

    path = service.papers[0].path
    side()
    service.rpc_library_setPage(path, 1)
    assert service.rpc_research_status()["count"] == 0
    service.rpc_research_configure({"activity": True, "sideChats": True})
    side()
    service.rpc_library_setPage(path, 2)
    job = service.rpc_ai_test({"model": "test"})
    assert not service.events.done(job["job"])["error"]
    test, reading, chat = service.rpc_research_status()["items"]
    assert test["kind"] == "connection_test"
    assert service.rpc_research_read(test["id"])["steps"][0]["usage"]["inputTokens"] == 12
    assert service.rpc_research_read(reading["id"])["page"] == 3
    assert chat["kind"] == "side_chat"
    assert not service.chat_store.turns("side:panel")


def test_research_handles_stop_disable_and_write_failure(service, monkeypatch):
    from papercraft import paper_tools
    from papercraft.ai import ChatError

    conversation = research_chat(service, monkeypatch)
    service.rpc_research_configure({"enabled": True})

    def cancelled(*args, **kwargs):
        kwargs["cancelled"].set()
        raise ChatError("Cancelled")

    original = paper_tools.aws_call
    monkeypatch.setattr(paper_tools, "aws_call", cancelled)
    job = service.rpc_chat_send(conversation, "Stop")
    service.events.done(job["job"])
    assert service.rpc_research_status()["items"][0]["state"] == "cancelled"

    def disable(*args, **kwargs):
        service.rpc_research_configure({"enabled": False})
        service.rpc_research_configure({"enabled": True})
        return original(*args, **kwargs)

    monkeypatch.setattr(paper_tools, "aws_call", disable)
    job = service.rpc_chat_send(conversation, "Disable")
    assert not service.events.done(job["job"])["error"]
    assert service.rpc_research_status()["count"] == 1

    monkeypatch.setattr(paper_tools, "aws_call", original)
    save = service.research.save

    def stop_while_saving(trace):
        for job in service.jobs.values():
            job.cancel.set()
        save(trace)

    monkeypatch.setattr(service.research, "save", stop_while_saving)
    job = service.rpc_chat_send(conversation, "Late stop")
    assert service.events.done(job["job"])["result"]["answer"] == "answer"
    monkeypatch.setattr(service.research, "save", save)

    service.research.path.unlink()
    job = service.rpc_chat_send(conversation, "Storage removed")
    assert not service.events.done(job["job"])["error"]
    assert service.events.first("research.error")
    assert service.rpc_research_status()["error"]
    assert not service.rpc_research_configure({"enabled": False})["enabled"]


def test_research_retention_shared_text_and_failed_attempts(service, monkeypatch, tmp_path):
    from papercraft import ai, paper_tools
    from papercraft.research_data import database

    conversation = research_chat(service, monkeypatch)
    service.rpc_research_configure({"enabled": True, "days": 1})
    text = "Long shared evidence. " * 300
    for key in (conversation, "other", "expired"):
        trace = service.research.begin("chat", episode=key, query=text)
        if key == "expired":
            trace.record["started"] -= 2 * 86400
        with trace.capture():
            pass
    assert service.rpc_research_status()["count"] == 2
    with database(service.research.path) as db:
        assert db.execute("SELECT count(*) FROM texts").fetchone()[0] == 1
    (parent,) = service.rpc_research_delete("other")["items"]
    assert service.rpc_research_read(parent["id"])["query"] == text

    def error(*args, **kwargs):
        def events():
            yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Half"}}}
            yield {"metadata": {"usage": {"outputTokens": 3}}}
            raise ai.ChatError("Do not export arbitrary provider exceptions")

        return ai.converse_result(events())

    monkeypatch.setattr(paper_tools, "aws_call", error)
    job = service.rpc_chat_send(conversation, "Retry")
    assert service.events.done(job["job"])["error"]
    record = service.rpc_research_read(service.rpc_research_status()["items"][0]["id"])
    assert record["state"] == "error" and record["error_type"] == "ChatError"
    assert record["parent_trajectory_id"] == parent["id"]
    assert record["steps"][0]["partial"] == [
        {"blocks": {"0": {"text": "Half"}}, "usage": {"outputTokens": 3}}
    ]
    assert "arbitrary provider exceptions" not in json.dumps(record)
    assert service.rpc_research_delete(conversation)["count"] == 0
    with database(service.research.path) as db:
        assert not db.execute("SELECT * FROM texts").fetchall()
    with pytest.raises(ValueError):
        service.rpc_research_export(str(tmp_path / "anything.pdf"))


def test_research_full_document_scope_and_encryption(service, monkeypatch):
    from papercraft import paper_tools
    from papercraft.ocr import PaperText

    conversation = research_chat(service, monkeypatch)
    service.rpc_research_configure({"enabled": True, "documents": True})
    paper = service.papers[0]
    key = paper_tools.paper_id(paper.path)
    call = {"toolUseId": "one", "name": "read_paper", "input": {"paper_id": key, "page": 1}}

    def model(connection, secrets, operation, body, cancelled):
        block = {"toolUse": call}
        if any("toolResult" in part for part in body["messages"][-1]["content"]):
            block = {"text": "Done"}
        return {"output": {"message": {"role": "assistant", "content": [block]}}}

    monkeypatch.setattr(paper_tools, "aws_call", model)
    for encrypted in (False, True):
        text = PaperText(["Read", "Extra page"], encrypted=encrypted)
        monkeypatch.setattr(paper_tools, "prepare_text", lambda *_, result=text: result)
        job = service.rpc_chat_send(conversation, "Read", sources=[paper.path])
        assert not service.events.done(job["job"])["error"]
        trace = service.rpc_research_read(service.rpc_research_status()["items"][0]["id"])
        assert trace["documents"][0].get("pages") == (None if encrypted else text.pages)

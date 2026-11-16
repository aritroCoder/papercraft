from threading import Event
from urllib.parse import unquote

import httpx
import pytest
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas

from papercraft import ocr
from papercraft.doi_matching import frontmatter_match
from papercraft.library import Paper
from papercraft.openalex import normalize_work
from papercraft.references import CrossrefClient, ReferenceStore, build_graph, parse_work

TITLE = "Reliable verification for distributed research agents"


def record(identity="W1", doi="10.1234/agents", title=TITLE, references=()):
    return {
        "id": "https://openalex.org/" + identity,
        "doi": "https://doi.org/" + doi if doi else None,
        "title": title,
        "authorships": [{"author": {"display_name": "Maya Chen"}}],
        "publication_year": 2024,
        "abstract_inverted_index": {"Reliable": [0], "agents": [1, 3], "verify": [2]},
        "referenced_works": ["https://openalex.org/" + value for value in references],
        "related_works": ["https://openalex.org/W999"],
    }


def client_for(library, results=(), records=None, crossref=None, failing=()):
    calls = []

    def handle(request):
        host, path = request.url.host, unquote(request.url.path)
        calls.append(request)
        if host in failing:
            raise httpx.ConnectError("offline", request=request)
        if host == "api.crossref.org":
            if path == "/works":
                return httpx.Response(200, json={"message": {"items": crossref or []}})
            return httpx.Response(404)
        if host == "api.datacite.org":
            return (
                httpx.Response(200, json={"data": []}) if path == "/dois" else httpx.Response(404)
            )
        if host != "api.openalex.org":
            return httpx.Response(404)
        if path == "/works":
            return httpx.Response(200, json={"results": list(results)})
        item = (records or {}).get(path.removeprefix("/works/"))
        return httpx.Response(200, json=item) if item else httpx.Response(404)

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    return client, calls


def test_openalex_title_fallback_returns_doi_abstract_and_cache(library):
    client, calls = client_for(library, [record()])
    paper = Paper("missing.pdf", TITLE, "Maya Chen", "2024")
    try:
        item = client.resolve(paper)
        assert item["DOI"] == "10.1234/agents"
        assert item["abstract"] == "Reliable agents verify agents"
        assert client.store.linked_doi(paper) == item["DOI"]
        count = len(calls)
        assert client.resolve(paper) == item
        assert len(calls) == count
        assert parse_work(item).source == "OpenAlex"
    finally:
        client.close()


def test_crossref_failure_still_uses_independent_provider(library):
    client, _ = client_for(library, [record()], failing={"api.crossref.org"})
    try:
        graph = build_graph([Paper("missing.pdf", TITLE)], 1, client, Event())
        assert graph.complete
        assert "doi:10.1234/agents" in graph.nodes
        assert not any(p.needs_doi for p in graph.nodes.values())
        assert any("Crossref" in message for message in graph.warnings)
    finally:
        client.close()


def test_enrichment_preserves_identity_and_only_fills_missing_fields(library):
    original = {"DOI": "10.1234/agents", "title": [TITLE], "abstract": "Publisher abstract"}
    client, _ = client_for(
        library,
        records={"https://doi.org/10.1234/agents": record(references=["W2"])},
        crossref=[original],
    )
    try:
        item = client.resolve(Paper("missing.pdf", TITLE))
        assert item["abstract"] == "Publisher abstract"
        assert item["reference"] == [{"_openalex_id": "W2"}]
        assert item["_registry"] == "Crossref + OpenAlex"
    finally:
        client.close()


def test_enrichment_rejects_different_doi(library):
    original = {"DOI": "10.1234/agents", "title": [TITLE]}
    client, _ = client_for(
        library,
        records={"https://doi.org/10.1234/agents": record(doi="10.1234/wrong")},
        crossref=[original],
    )
    try:
        item = client.resolve(Paper("missing.pdf", TITLE))
        assert not item.get("abstract")
        assert not item.get("reference")
        assert item["DOI"] == original["DOI"]
    finally:
        client.close()


@pytest.mark.parametrize("previously_checked", [False, True])
def test_openalex_fills_missing_authors_and_year_in_partial_publisher_metadata(
    library, previously_checked
):
    original = {
        "DOI": "10.1234/agents",
        "title": [TITLE],
        "abstract": "Publisher abstract",
        "reference": [{"DOI": "10.1234/cited"}],
        "_openalex_checked": previously_checked,
    }
    client, _ = client_for(
        library,
        records={"https://doi.org/10.1234/agents": record()},
        crossref=[original],
    )
    try:
        item = client.resolve(Paper("missing.pdf", TITLE))
        work = parse_work(item)
        assert work.authors == "Maya Chen" and work.year == "2024"
        assert work.abstract == original["abstract"]
        assert item["reference"] == original["reference"]
        assert work.doi == original["DOI"]
    finally:
        client.close()


def test_no_doi_papers_expand_and_shared_doi_references_deduplicate(library):
    root = record(doi="", references=["W2", "W3"])
    client, _ = client_for(
        library,
        [root],
        {
            "W2": record("W2", "10.1234/shared", references=["W4"]),
            "W3": record("W3", "10.1234/shared", references=["W4"]),
            "W4": record("W4", "", "Older research foundations"),
        },
    )
    try:
        graph = build_graph([Paper("missing.pdf", TITLE)], 2, client, Event())
        assert set(graph.nodes) == {"openalex:W1", "doi:10.1234/shared", "openalex:W4"}
        assert graph.levels["openalex:W4"] == 2
        assert not graph.warnings
        assert not any(p.needs_doi for p in graph.nodes.values())
        assert not client.store.linked_doi(Paper("missing.pdf", TITLE))
    finally:
        client.close()


@pytest.mark.parametrize(
    "results",
    [
        [record(), record("W2", "10.1234/other")],
        [record(title="Reliable verification for unrelated research agents")],
        [{**record(), "is_retracted": True}],
    ],
)
def test_ambiguous_wrong_or_retracted_matches_are_not_linked(library, results):
    client, _ = client_for(library, results)
    try:
        assert client.resolve(Paper("missing.pdf", TITLE, "Maya Chen")) is None
    finally:
        client.close()


def test_provider_failure_never_marks_papers_for_manual_linking(library):
    client, _ = client_for(library, failing={"api.openalex.org"})
    try:
        graph = build_graph([Paper("missing.pdf", TITLE)], 1, client, Event())
        assert not graph.complete
        assert not graph.nodes["local:missing.pdf"].needs_doi
    finally:
        client.close()


def test_frontmatter_match_requires_author_and_rejects_body_citations():
    item = normalize_work(record())
    assert frontmatter_match(item, TITLE + "\nMaya Chen\n2024")
    assert frontmatter_match(item, TITLE + "\nMayaChen\n2024")
    assert not frontmatter_match(item, TITLE + "\nUnknown Author")
    assert not frontmatter_match(item, TITLE + "\nMaya Chen", "2010")
    body = "Other research methods\nDifferent title continuation\nElias Weber\n" + TITLE + "\nChen"
    assert not frontmatter_match(item, body)


def test_ocr_frontmatter_resolves_filename_without_uploading_body(library, tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    with PdfWriter() as writer:
        for _ in range(4):
            writer.add_blank_page(width=595, height=842)
        writer.write(path)
    calls = []

    def recognize(image):
        calls.append(image.size)
        return TITLE + "\nMaya Chen\n2024\nAbstract\nPRIVATE BODY SHOULD STAY LOCAL"

    monkeypatch.setattr(ocr, "recognize", recognize)
    client, requests = client_for(library, [record()])
    paper = Paper(str(path), "scan", status="scanned")
    try:
        item = client.resolve(paper)
        assert item["DOI"] == "10.1234/agents"
        assert len(calls) == 2
        assert all("PRIVATE" not in str(request.url) for request in requests)
        assert all(str(tmp_path) not in str(request.url) for request in requests)
        with library.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM paper_text").fetchone()[0] == 2
        # The ordinary reader still prepares the remaining pages; a prefix isn't a full cache.
        prepared = ocr.prepare_text(library, str(path), "", Event())
        assert len(prepared.pages) == 4
        assert not prepared.limited
        assert len(calls) == 4
    finally:
        client.close()


def test_native_frontmatter_can_resolve_bad_pdf_metadata(library, tmp_path, monkeypatch):
    path = tmp_path / "download.pdf"
    canvas = Canvas(str(path))
    canvas.setTitle("Some unrelated exported document")
    text = canvas.beginText(40, 780)
    for line in [TITLE, "Maya Chen", "2024", "Abstract", "Evidence " * 30]:
        text.textLine(line)
    canvas.drawText(text)
    canvas.save()
    monkeypatch.setattr(ocr, "recognize", lambda _: pytest.fail("Native text should not need OCR"))
    client, _ = client_for(library, [record()])
    try:
        item = client.resolve(Paper(str(path), "Some unrelated exported document"))
        assert item["DOI"] == "10.1234/agents"
    finally:
        client.close()


def test_ocr_failure_does_not_prevent_matching_valid_document_title(library, tmp_path, monkeypatch):
    from papercraft.ai import ChatError

    path = tmp_path / "scan.pdf"
    with PdfWriter() as writer:
        writer.add_blank_page(width=595, height=842)
        writer.write(path)

    def unavailable(*args, **kwargs):
        raise ChatError("OCR model unavailable")

    monkeypatch.setattr(ocr, "prepare_text", unavailable)
    client, _ = client_for(library, [record()])
    try:
        assert client.resolve(Paper(str(path), TITLE))["DOI"] == "10.1234/agents"
    finally:
        client.close()
    with library.connect() as db:
        db.execute("DELETE FROM reference_links")
    client, _ = client_for(library)
    try:
        graph = build_graph([Paper(str(path), "scan")], 1, client, Event())
        assert not graph.complete
        assert not graph.nodes["local:" + str(path)].needs_doi
        assert any("recognition failed" in notice for notice in graph.warnings)
    finally:
        client.close()


def test_cancel_during_frontmatter_ocr_preserves_retryable_seed(library, tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    with PdfWriter() as writer:
        writer.add_blank_page(width=595, height=842)
        writer.write(path)
    client, calls = client_for(library)

    def recognize(_image):
        client.cancel.set()
        return TITLE + "\nMaya Chen"

    monkeypatch.setattr(ocr, "recognize", recognize)
    try:
        graph = build_graph([Paper(str(path), "scan")], 1, client, client.cancel)
        assert not graph.complete
        assert not graph.nodes["local:" + str(path)].needs_doi
        assert not calls
    finally:
        client.close()


def test_openalex_outage_preserves_known_metadata_and_does_not_cache_failure(library):
    original = {"DOI": "10.1234/agents", "title": [TITLE]}
    client, _ = client_for(library, crossref=[original], failing={"api.openalex.org"})
    paper = Paper("missing.pdf", TITLE)
    try:
        item = client.resolve(paper)
        assert item["DOI"] == original["DOI"]
        assert not item.get("_openalex_checked")
    finally:
        client.close()
    client, _ = client_for(library, records={"https://doi.org/10.1234/agents": record()})
    try:
        item = client.resolve(paper)
        assert item["abstract"]
        assert item["_openalex_checked"]
    finally:
        client.close()


def test_local_abstract_preserved_when_sources_have_none(library):
    remote = record()
    remote["abstract_inverted_index"] = None
    client, _ = client_for(library, [remote])
    try:
        item = client.resolve(Paper("missing.pdf", TITLE, abstract="Locally extracted abstract."))
        assert item["abstract"] == "Locally extracted abstract."
        assert "local PDF abstract" in item["_registry"]
    finally:
        client.close()


def test_openalex_enrichment_fills_missing_venue_and_preserves_publisher_venue(library):
    remote = record()
    remote["primary_location"] = {"source": {"display_name": "NeurIPS"}}
    original = {"DOI": "10.1234/agents", "title": [TITLE]}
    client, _ = client_for(
        library,
        records={"https://doi.org/10.1234/agents": remote},
        crossref=[original],
    )
    try:
        item = client.resolve(Paper("missing.pdf", TITLE))
        assert parse_work(item).venue == "NeurIPS"
        # A direct OpenAlex response must also preserve a cached publisher's venue.
        client.remember_work({**original, "container-title": ["Publisher journal"]})
        item = client.remember_work(normalize_work(remote))
        assert parse_work(item).venue == "Publisher journal"
    finally:
        client.close()

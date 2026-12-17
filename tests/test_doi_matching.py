from threading import Event
from urllib.parse import unquote

import httpx
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from reportlab.pdfgen.canvas import Canvas

from papercraft.doi_matching import (
    PdfEvidence,
    arxiv_dois,
    arxiv_id,
    bibliographic_match,
    corroborates_pdf,
    extract_dois,
    pdf_evidence,
    title_key,
)
from papercraft.indexing import extract_paper
from papercraft.library import Paper
from papercraft.references import (
    CrossrefClient,
    DiscoveryError,
    ReferenceStore,
    build_graph,
    datacite_work,
    reference_stub,
)

TITLE = "Reliable verification for distributed research agents"


def record(doi="10.1234/agents", title=TITLE):
    return {
        "DOI": doi,
        "title": [title],
        "author": [{"given": "Maya", "family": "Chen"}],
        "published": {"date-parts": [[2024]]},
        "reference": [],
    }


def api_client(library, records=None, results=None, datacite=None):
    calls = []
    records = records or {}

    def handle(request):
        calls.append(request)
        if request.url.host == "api.datacite.org":
            payload = datacite or ([] if request.url.path == "/dois" else None)
            return (
                httpx.Response(200, json={"data": payload})
                if payload is not None
                else httpx.Response(404)
            )
        if request.url.path == "/works":
            return httpx.Response(200, json={"message": {"items": results or []}})
        doi = unquote(request.url.path.removeprefix("/works/"))
        item = records.get(doi)
        return httpx.Response(200, json={"message": item}) if item else httpx.Response(404)

    client = CrossrefClient(
        ReferenceStore(library),
        Event(),
        httpx.Client(transport=httpx.MockTransport(handle)),
        0,
    )
    return client, calls


def pdf_with_text(path, lines, title=TITLE, pages=1):
    canvas = Canvas(str(path))
    canvas.setTitle(title)
    canvas.setAuthor("Maya Chen")
    for index in range(pages):
        text = canvas.beginText(40, 780)
        text.setFont("Helvetica", 10)
        for line in lines[index] if pages > 1 else lines:
            text.textLine(line)
        canvas.drawText(text)
        canvas.showPage()
    canvas.save()
    return path


def test_extracts_dois_without_swallowing_citation_punctuation():
    assert extract_dois("See (https://doi.org/10.1234/ABC(2024)); 10.1234/\nsecond.") == [
        "10.1234/abc(2024)",
        "10.1234/second",
    ]
    assert title_key("Veriﬁcation of multi-\nagent cafés") == title_key(
        "Verification of multiagent cafes"
    )
    assert arxiv_dois("arXiv:1706.03762v7 and https://arxiv.org/abs/1706.03762") == [
        "10.48550/arxiv.1706.03762",
    ]


def test_pdf_extracts_metadata_and_stops_before_bibliography(tmp_path):
    path = pdf_with_text(
        tmp_path / "paper.pdf",
        [
            TITLE,
            "doi:10.1234/own",
            "Abstract",
            "An example.",
            "References",
            "10.1234/cited",
        ],
    )
    writer = PdfWriter(clone_from=path)
    writer.add_metadata({"/DOI": "https://doi.org/10.1234/metadata"})
    writer.write(path)
    evidence = pdf_evidence(str(path), Event())
    assert evidence.identifiers == ["10.1234/metadata", "10.1234/own"]
    assert evidence.explicit == {"10.1234/metadata"}
    assert title_key(TITLE) in title_key(evidence.frontmatter)


def test_xmp_identifier_is_read_and_only_first_two_pages_are_scanned(tmp_path):
    path = pdf_with_text(
        tmp_path / "xmp.pdf", [[TITLE], ["Second page"], ["10.1234/third"]], pages=3
    )
    writer = PdfWriter(clone_from=path)
    metadata = DecodedStreamObject()
    metadata.set_data(b"""<x:xmpmeta xmlns:x="adobe:ns:meta/">
    <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">
    <prism:doi>10.1234/xmp</prism:doi></rdf:Description></rdf:RDF></x:xmpmeta>""")
    writer.root_object[NameObject("/Metadata")] = writer._add_object(metadata)
    writer.write(path)
    evidence = pdf_evidence(str(path), Event())
    assert evidence.explicit == {"10.1234/xmp"}
    assert "10.1234/third" not in evidence.identifiers


def test_locked_or_invalid_pdf_does_not_block_bibliographic_fallback(tmp_path, library):
    path = pdf_with_text(tmp_path / "locked.pdf", [TITLE])
    writer = PdfWriter(clone_from=PdfReader(path))
    writer.encrypt("password")
    writer.write(path)
    assert pdf_evidence(str(path), Event()).identifiers == []
    client, _ = api_client(library, results=[record()])
    assert (
        client.resolve(Paper(str(path), TITLE, authors="Maya Chen", year="2024"))["DOI"]
        == "10.1234/agents"
    )
    client.close()


def test_pdf_doi_resolves_without_title_search_and_ignores_cited_doi(tmp_path, library):
    path = pdf_with_text(
        tmp_path / "paper.pdf",
        [
            TITLE,
            "doi:10.1234/agents",
            "Abstract",
            "Related work: doi:10.1234/other",
        ],
    )
    client, calls = api_client(
        library,
        records={
            "10.1234/agents": record(),
            "10.1234/other": record("10.1234/other", "A different paper"),
        },
    )
    paper = extract_paper(path)
    assert client.resolve(paper)["DOI"] == "10.1234/agents"
    assert all(request.url.path != "/works" for request in calls)
    assert client.store.linked_doi(paper) == "10.1234/agents"
    client.close()


def test_unrelated_body_doi_never_becomes_seed_identity(tmp_path, library):
    path = pdf_with_text(tmp_path / "paper.pdf", [TITLE, "Abstract", "Related work: 10.1234/other"])
    client, _ = api_client(
        library, records={"10.1234/other": record("10.1234/other", "Other research")}
    )
    assert client.resolve(extract_paper(path)) is None
    assert not client.store.linked_doi(extract_paper(path))
    client.close()


def test_explicit_document_identifier_can_resolve_a_filename_title(tmp_path, library):
    path = pdf_with_text(tmp_path / "download.pdf", ["Scanned front matter"], title="download")
    writer = PdfWriter(clone_from=path)
    writer.add_metadata({"/DOI": "10.1234/agents"})
    writer.write(path)
    client, _ = api_client(library, records={"10.1234/agents": record()})
    assert client.resolve(Paper(str(path), "download"))["DOI"] == "10.1234/agents"
    assert not corroborates_pdf(
        record(), "download", PdfEvidence(["10.1234/agents"]), "10.1234/agents"
    )
    client.close()


def test_near_title_needs_author_evidence_and_rejects_ambiguous_candidates(library):
    title = "Reliable verifications for distributed research agents"
    assert bibliographic_match(record(), title, "Maya Chen", "2024")
    assert not bibliographic_match(record(), title)
    assert not bibliographic_match(record(), TITLE, "Elias Weber", "2024")
    client, _ = api_client(library, results=[record(), record("10.1234/competing")])
    assert client.resolve(Paper("missing.pdf", TITLE, authors="Maya Chen", year="2024")) is None
    client.close()


def test_negations_numbers_and_conflicting_years_do_not_match():
    assert not bibliographic_match(
        record(title=TITLE + " without memory"), TITLE + " with memory", "Maya Chen", "2024"
    )
    assert not bibliographic_match(record(title=TITLE + " 2"), TITLE + " 3", "Maya Chen", "2024")
    assert not bibliographic_match(record(), TITLE, "Maya Chen", "2018")
    item = record()
    item["published-online"] = {"date-parts": [[2023]]}
    assert bibliographic_match(item, TITLE, "Maya Chen", "2023")


def test_bibliographic_references_without_doi_resolve_and_expand(library):
    root = record("10.1234/root", "The local seed paper")
    root["reference"] = [{"unstructured": f"Chen, M. (2024). {TITLE}. Journal of Agents."}]
    found = record()
    found["reference"] = [{"DOI": "10.1234/older"}]
    client, _ = api_client(
        library,
        records={
            "10.1234/root": root,
            "10.1234/older": record("10.1234/older", "Older foundations"),
        },
        results=[found],
    )
    seed = Paper("seed.pdf", root["title"][0])
    client.store.link(seed, root["DOI"])
    graph = build_graph([seed], 2, client, Event())
    assert graph.complete
    assert graph.levels["doi:10.1234/agents"] == 1
    assert graph.levels["doi:10.1234/older"] == 2
    assert not any(node.needs_doi for node in graph.nodes.values())
    client.close()


def test_journal_coordinates_match_without_article_title(library):
    item = record()
    item.update({"container-title": ["Journal of Agents"], "volume": "12", "page": "42-60"})
    client, _ = api_client(library, results=[item])
    reference = {
        "author": "Chen",
        "year": "2024",
        "journal-title": "Journal of Agents",
        "volume": "12",
        "first-page": "42",
    }
    assert client.resolve_reference(reference, "entry:one")["DOI"] == "10.1234/agents"
    reference["first-page"] = "43"
    assert client.resolve_reference(reference, "entry:two") is None
    client.close()


def test_manual_reference_override_survives_restart_and_merges_shared_identity(library):
    reference = {"unstructured": "Incomplete old citation"}
    root = record("10.1234/root", "A local seed paper")
    root["reference"] = [reference, {"DOI": "10.1234/agents"}]
    entry = reference_stub(reference, "doi:10.1234/root", 0)
    store = ReferenceStore(library)
    store.link_reference(entry.id, "10.1234/agents")
    client, _ = api_client(library, records={"10.1234/root": root, "10.1234/agents": record()})
    seed = Paper("seed.pdf", root["title"][0])
    client.store.link(seed, root["DOI"])
    graph = build_graph([seed], 1, client, Event())
    assert len(graph.nodes) == 2
    assert graph.edges == {("doi:10.1234/root", "doi:10.1234/agents")}
    assert not graph.nodes["doi:10.1234/agents"].needs_doi
    client.close()


def test_only_exhausted_lookup_is_marked_not_cancelled_or_network_failed(library):
    client, _ = api_client(library)
    graph = build_graph([Paper("missing.pdf", TITLE)], 1, client, Event())
    assert graph.nodes["local:missing.pdf"].needs_doi
    client.close()
    client, _ = api_client(library)
    client.cancel.set()
    graph = build_graph([Paper("missing.pdf", TITLE)], 1, client, client.cancel)
    assert not graph.nodes["local:missing.pdf"].needs_doi
    client.close()

    def unavailable(request):
        raise httpx.ConnectError("offline", request=request)

    client = CrossrefClient(
        ReferenceStore(library),
        Event(),
        httpx.Client(transport=httpx.MockTransport(unavailable)),
        0,
    )
    # Avoid the cached successful empty search from the first attempt.
    graph = build_graph(
        [Paper("offline.pdf", "An entirely different seed title")], 1, client, Event()
    )
    assert not graph.nodes["local:offline.pdf"].needs_doi
    assert not graph.complete
    client.close()


def dc_record():
    return {
        "id": "10.48550/arxiv.1706.03762",
        "attributes": {
            "doi": "10.48550/arxiv.1706.03762",
            "titles": [{"title": TITLE}],
            "creators": [{"name": "Maya Chen", "givenName": "Maya", "familyName": "Chen"}],
            "types": {"resourceTypeGeneral": "Text"},
            "publicationYear": 2024,
            "relatedIdentifiers": [
                {
                    "relatedIdentifier": "10.1234/older",
                    "relatedIdentifierType": "DOI",
                    "relationType": "References",
                },
                {
                    "relatedIdentifier": "10.1234/newer",
                    "relatedIdentifierType": "DOI",
                    "relationType": "IsReferencedBy",
                },
            ],
        },
    }


def test_datacite_fallback_preserves_reference_direction(library):
    client, _ = api_client(library, datacite=dc_record())
    item = client.work("10.48550/arxiv.1706.03762")
    assert item["_registry"] == "DataCite"
    assert item["reference"] == [{"DOI": "10.1234/older"}]
    client.close()


def test_datacite_title_fallback_and_arxiv_pdf_evidence(library, tmp_path):
    client, _ = api_client(library, datacite=[dc_record()])
    assert (
        client.resolve(Paper("missing.pdf", TITLE, authors="Maya Chen"))["DOI"]
        == "10.48550/arxiv.1706.03762"
    )
    client.close()
    path = pdf_with_text(
        tmp_path / "arxiv.pdf", [TITLE, "arXiv:1706.03762v7", "Abstract", "Example."]
    )
    assert pdf_evidence(str(path), Event()).identifiers == ["10.48550/arxiv.1706.03762"]
    assert datacite_work(dc_record())["title"] == [TITLE]


def test_arxiv_id_reads_dois_links_and_typed_ids():
    assert arxiv_id("10.48550/arxiv.1706.03762") == "1706.03762"
    assert arxiv_id("https://www.alphaxiv.org/pdf/2307.12307v2") == "2307.12307"
    assert arxiv_id("arxiv.org/abs/hep-th/9901001") == "hep-th/9901001"
    assert arxiv_id(" arXiv: 1706.03762v7 ") == "1706.03762"
    assert arxiv_id("10.1145/3292500.3330701") == ""
    assert arxiv_id("1706.03762 and more") == ""


def test_request_budget_is_partial_not_a_manual_resolution_failure(library):
    client, _ = api_client(library)
    client.network_requests = 400
    with pytest.raises(DiscoveryError, match="request limit"):
        client.work("10.1234/none")
    graph = build_graph([Paper("missing.pdf", TITLE)], 1, client, Event())
    assert not graph.complete
    assert not graph.nodes["local:missing.pdf"].needs_doi
    client.close()

from threading import Event

import httpx
import pytest

from papercraft.indexing import index_folder
from papercraft.library import Library, Paper
from papercraft.references import (
    Cancelled,
    CrossrefClient,
    DiscoveryError,
    ReferenceGraph,
    ReferencePaper,
    ReferenceStore,
    build_graph,
    normalize_doi,
    parse_work,
)


def work(doi, title=None, refs=()):
    return {
        "DOI": doi,
        "title": [title or doi],
        "published": {"date-parts": [[2020]]},
        "reference": [{"DOI": ref} for ref in refs],
    }


class FakeClient:
    def __init__(self, records, matches):
        self.records = records
        self.matches = matches
        self.requests = []

    def resolve(self, paper):
        return self.records.get(self.matches.get(paper.path))

    def resolve_reference(self, reference, identity):
        return None

    def work(self, doi):
        self.requests.append(doi)
        return self.records.get(doi)


@pytest.fixture
def bibliography():
    records = {
        "10.1234/a": work("10.1234/a", "Paper A", ["10.1234/c", "10.1234/b"]),
        "10.1234/b": work("10.1234/b", "Paper B", ["10.1234/c"]),
        "10.1234/c": work("10.1234/c", "Shared paper", ["10.1234/d", "10.1234/a"]),
        "10.1234/d": work("10.1234/d", "Older paper", ["10.1234/e"]),
        "10.1234/e": work("10.1234/e", "Oldest paper"),
    }
    return FakeClient(records, {"a.pdf": "10.1234/a", "b.pdf": "10.1234/b"})


def test_shared_references_shortest_depth_and_cycles(bibliography):
    seeds = [Paper("a.pdf", "Paper A"), Paper("b.pdf", "Paper B")]
    graph = build_graph(seeds, 2, bibliography, Event())
    assert graph.complete
    assert graph.levels == {
        "doi:10.1234/a": 0,
        "doi:10.1234/b": 0,
        "doi:10.1234/c": 1,
        "doi:10.1234/d": 2,
    }
    assert graph.parents("doi:10.1234/c") == ["doi:10.1234/a", "doi:10.1234/b"]
    assert ("doi:10.1234/c", "doi:10.1234/a") in graph.edges
    assert "10.1234/e" not in bibliography.requests
    assert bibliography.requests.count("10.1234/c") == 1


def test_promoted_reference_is_level_zero_and_expands_new_neighborhood(bibliography):
    bibliography.matches["c.pdf"] = "10.1234/c"
    graph = build_graph([Paper("a.pdf", "A"), Paper("c.pdf", "C")], 2, bibliography, Event())
    assert graph.levels["doi:10.1234/c"] == 0
    assert graph.levels["doi:10.1234/d"] == 1
    assert graph.levels["doi:10.1234/e"] == 2
    assert graph.nodes["doi:10.1234/c"].local_paths == ("c.pdf",)


def test_two_local_copies_share_identity(bibliography):
    bibliography.matches["copy.pdf"] = "10.1234/a"
    graph = build_graph([Paper("a.pdf", "A"), Paper("copy.pdf", "A")], 1, bibliography, Event())
    assert graph.nodes["doi:10.1234/a"].local_paths == ("a.pdf", "copy.pdf")
    assert sum(level == 0 for level in graph.levels.values()) == 1


def test_cap_and_unresolved_bibliographic_entries_are_explicit(bibliography):
    bibliography.records["10.1234/a"]["reference"].insert(0, {"unstructured": "A printed book"})
    graph = build_graph([Paper("a.pdf", "A")], 4, bibliography, Event(), max_nodes=3)
    assert len(graph.nodes) <= 3
    assert graph.truncated
    assert any(p.title == "A printed book" for p in graph.nodes.values())
    assert any("without a DOI" in warning for warning in graph.warnings)
    assert any("Partial map" in warning for warning in graph.warnings)
    graph = build_graph([Paper("a.pdf", "A")], 4, bibliography, Event(), max_references=1)
    assert len(graph.edges) == 1
    assert graph.truncated


def test_unmatched_seeds_and_missing_doi_are_retained(bibliography):
    bibliography.records.pop("10.1234/c")
    graph = build_graph(
        [Paper("a.pdf", "A"), Paper("other.pdf", "Unknown")], 2, bibliography, Event()
    )
    assert "local:other.pdf" in graph.nodes
    assert graph.nodes["doi:10.1234/c"].doi == "10.1234/c"
    assert "unavailable" in " ".join(graph.warnings)
    assert "Link DOI" in " ".join(graph.warnings)


def test_cancellation_and_failure_keep_partial_graph(bibliography):
    cancel = Event()

    def cancel_at_reference(graph, message):
        if message.startswith("Level"):
            cancel.set()

    graph = build_graph([Paper("a.pdf", "A")], 4, bibliography, cancel, cancel_at_reference)
    assert not graph.complete
    assert "doi:10.1234/a" in graph.nodes
    assert "cancelled" in " ".join(graph.warnings)

    def offline(_doi):
        raise DiscoveryError("Offline")

    bibliography.work = offline
    graph = build_graph([Paper("a.pdf", "A")], 4, bibliography, Event())
    assert not graph.complete and graph.nodes
    assert "Offline" in graph.warnings


def test_cache_exact_match_and_fingerprint_invalidation(library):
    store = ReferenceStore(library)
    seed = Paper("a.pdf", "A sufficiently long title", size=20, mtime_ns=12)
    calls = []

    def transport(request):
        calls.append(request)
        if request.url.host != "api.crossref.org":
            return httpx.Response(404)
        return httpx.Response(200, json={"message": {"items": [work("10.1234/a", seed.title)]}})

    client = CrossrefClient(
        store, Event(), httpx.Client(transport=httpx.MockTransport(transport)), 0
    )
    assert client.resolve(seed)["DOI"] == "10.1234/a"
    assert store.linked_doi(seed) == "10.1234/a"
    # The next session resolves by the saved DOI, using the first search's cached work.
    assert client.resolve(seed)["DOI"] == "10.1234/a"
    assert store.linked_doi(Paper(seed.path, seed.title, size=21, mtime_ns=13)) == ""
    client.request("/works", {"query.bibliographic": seed.title, "rows": 20})
    # A partial record checks all applicable services once, then reuses the result.
    count = len(calls)
    assert client.resolve(seed)["DOI"] == "10.1234/a"
    assert len(calls) == count
    assert sum(r.url.host == "api.crossref.org" for r in calls) == 1
    assert "a.pdf" not in str(calls[0].url)
    assert list(calls[0].url.params) == ["query.bibliographic", "rows"]
    client.close()


def test_no_fuzzy_or_ambiguous_automatic_matches(library):
    store = ReferenceStore(library)
    seed = Paper("paper.pdf", "A sufficiently long title")
    for candidates in [
        [work("10.1234/a", "A sufficiently different title")],
        [work("10.1234/a", seed.title), work("10.1234/b", seed.title)],
    ]:
        with library.connect() as db:
            db.execute("DELETE FROM reference_cache")
        client = CrossrefClient(
            store,
            Event(),
            httpx.Client(
                transport=httpx.MockTransport(
                    lambda request, rows=candidates: httpx.Response(
                        200
                        if request.url.host in {"api.crossref.org", "api.datacite.org"}
                        else 404,
                        json={"data": []}
                        if request.url.host == "api.datacite.org"
                        else {"message": {"items": rows}},
                    )
                )
            ),
            0,
        )
        assert client.resolve(seed) is None
        assert not store.linked_doi(seed)
        client.close()


def test_api_error_does_not_cache_failure_and_cancel_interrupts_wait(library):
    store = ReferenceStore(library)
    cancel = Event()

    def handler(_request):
        cancel.set()
        return httpx.Response(429, headers={"Retry-After": "3600"})

    client = CrossrefClient(store, cancel, httpx.Client(transport=httpx.MockTransport(handler)), 0)
    with pytest.raises(Cancelled):
        client.work("10.1234/a")
    assert store.cached("/works/10.1234%2Fa{}") is None
    client.close()


def test_only_explicit_open_license_supplies_download_url():
    item = work("10.1234/a", "<b>Title &amp; data</b>")
    item["link"] = [{"content-type": "application/pdf", "URL": "https://example.org/paper.pdf"}]
    item["abstract"] = "<jats:p>A safe &lt;plain&gt; abstract.</jats:p>"
    assert not parse_work(item).pdf_url
    item["license"] = [{"URL": "https://creativecommons.org/licenses/by/4.0/", "delay-in-days": 0}]
    parsed = parse_work(item)
    assert parsed.pdf_url == "https://example.org/paper.pdf"
    assert parsed.title == "Title & data"
    assert parsed.abstract == "A safe <plain> abstract."
    assert normalize_doi("https://doi.org/10.1234/ABC") == "10.1234/abc"
    with pytest.raises(DiscoveryError):
        normalize_doi("file:///tmp/example.pdf")


class WideBibliography:
    def resolve(self, paper):
        return self.work("10.1234/" + paper.path)

    def work(self, doi):
        return {
            "DOI": doi,
            "title": [doi],
            "reference": [{"DOI": f"{doi}/r{i}"} for i in range(50)],
        }


@pytest.mark.parametrize("depth", [2, 3, 4])
def test_wide_seed_bibliographies_leave_room_for_every_requested_depth(depth):
    from collections import Counter

    seeds = [Paper(f"seed{i}", f"Seed {i}") for i in range(8)]
    graph = build_graph(seeds, depth, WideBibliography(), Event())
    assert graph.complete and graph.truncated
    assert len(graph.nodes) == 200
    counts = Counter(graph.levels.values())
    assert counts[0] == 8
    assert set(counts) == set(range(depth + 1))
    # Every seed contributes references; the first few do not consume the level.
    for paper in seeds:
        assert any(parent == "doi:10.1234/" + paper.path for parent, _child in graph.edges)
    assert max(counts.values()) <= (200 - 8) // depth + 1
    assert any("reserve space for deeper levels" in notice for notice in graph.warnings)


def test_small_capacity_can_follow_a_deep_chain_instead_of_filling_level_one():
    graph = build_graph([Paper("seed", "Seed")], 3, WideBibliography(), Event(), max_nodes=4)
    assert graph.complete
    assert len(graph.nodes) == 4
    assert sorted(graph.levels.values()) == [0, 1, 2, 3]


def test_missing_reference_metadata_reports_the_depth_actually_reached():
    class Client:
        def resolve(self, paper):
            return {"DOI": "10.1234/seed", "title": [paper.title]}

    graph = build_graph([Paper("seed", "Seed")], 3, Client(), Event())
    assert graph.complete
    assert not graph.truncated
    assert any("Requested 3 levels; reached level 0" in notice for notice in graph.warnings)
    assert not graph.nodes["doi:10.1234/seed"].needs_doi


def test_venue_metadata_is_parsed_from_works_and_unresolved_bibliography():
    from papercraft.openalex import normalize_work
    from papercraft.references import datacite_work, reference_stub

    item = {**work("10.1234/venue"), "container-title": ["<i>Journal</i> &amp; Research"]}
    assert parse_work(item).venue == "Journal & Research"
    assert parse_work(work("10.1234/unknown")).venue == ""
    item = normalize_work(
        {
            "id": "https://openalex.org/W123",
            "title": "Conference paper",
            "primary_location": {"source": {"display_name": "ICML"}},
        }
    )
    assert parse_work(item).venue == "ICML"
    item = datacite_work(
        {
            "id": "10.1234/data",
            "attributes": {
                "titles": [{"title": "Dataset"}],
                "container": {"title": "Research Archive"},
            },
        }
    )
    assert parse_work(item).venue == "Research Archive"
    stub = reference_stub({"article-title": "Unresolved", "journal-title": "NeurIPS"}, "a", 0)
    assert stub.venue == "NeurIPS"


def test_fetch_preserves_bibliography_venue_when_work_metadata_has_none(bibliography):
    bibliography.records["10.1234/a"]["reference"] = [
        {"DOI": "10.1234/b", "journal-title": "ICML"},
    ]
    graph = build_graph([Paper("a.pdf", "A")], 1, bibliography, Event())
    assert graph.nodes["doi:10.1234/b"].venue == "ICML"


def test_venue_round_trips_in_saved_maps_and_older_maps_still_load(library, tmp_path):
    import json

    from papercraft.reference_maps import MapStore
    from papercraft.references import ReferenceGraph, ReferencePaper

    store = MapStore(library)
    graph = ReferenceGraph(
        nodes={"a": ReferencePaper("a", "Alpha", venue="NeurIPS")},
        levels={"a": 0},
    )
    store.save(str(tmp_path), set(), [], graph)
    assert store.load(str(tmp_path)).graph.nodes["a"].venue == "NeurIPS"
    with library.connect() as db:
        row = db.execute("SELECT payload FROM reference_maps").fetchone()
        payload = json.loads(row["payload"])
        del payload["graph"]["nodes"]["a"]["venue"]
        db.execute("UPDATE reference_maps SET payload=?", (json.dumps(payload),))
    assert store.load(str(tmp_path)).graph.nodes["a"].venue == ""


def test_existing_seeds_migrate_from_each_folders_latest_saved_map(library, tmp_path, make_pdf):
    folder = tmp_path / "papers"
    for name in "abc":
        make_pdf(folder / f"{name}.pdf", title=f"{name.upper()} paper")
    index_folder(library, folder)
    root = str(folder)
    a, b, c = (str(folder / f"{name}.pdf") for name in "abc")
    node = ReferencePaper("a", "Agent identity", local_paths=(a,))
    graph = ReferenceGraph(nodes={"a": node}, levels={"a": 0}, depth=1, complete=True)
    maps = ReferenceStore(library).maps
    papers = library.papers(root)
    maps.save(root, {a}, papers, graph)
    maps.save(root, {b, c}, papers, graph)
    with library.connect() as db:
        db.execute("UPDATE reference_maps SET used=json_array_length(payload, '$.seeds')")
        db.execute("ALTER TABLE library_files DROP COLUMN seed")
    migrated = Library(library.path)
    assert {p.path for p in migrated.papers(root) if p.seed} == {b, c}

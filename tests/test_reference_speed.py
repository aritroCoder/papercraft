from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event, Lock

import httpx

from papercraft.library import Paper
from papercraft.reference_maps import MapStore, library_fingerprint
from papercraft.references import (
    CrossrefClient,
    ReferenceGraph,
    ReferencePaper,
    ReferenceStore,
    build_graph,
)


def graph(depth=2, complete=True):
    return ReferenceGraph(
        nodes={
            "doi:10.1234/seed": ReferencePaper(
                "doi:10.1234/seed",
                "Seed paper",
                doi="10.1234/seed",
                local_paths=("seed.pdf",),
            ),
            "openalex:W1": ReferencePaper(
                "openalex:W1",
                "A paper without a DOI",
                openalex_id="W1",
                source="OpenAlex",
            ),
        },
        edges={("doi:10.1234/seed", "openalex:W1")},
        levels={"doi:10.1234/seed": 0, "openalex:W1": 1},
        depth=depth,
        complete=complete,
    )


def test_folder_maps_persist_without_expiring_with_metadata_cache(library, tmp_path):
    store = MapStore(library)
    root = str(tmp_path / "papers")
    papers = [Paper("seed.pdf", "Seed", size=123, mtime_ns=4)]
    expected = graph()
    assert store.save(root, {"seed.pdf"}, papers, expected)
    with library.connect() as db:
        db.execute("UPDATE reference_maps SET saved=1")
    reopened = MapStore(library).load(root)
    assert reopened.graph == expected
    assert reopened.seeds == {"seed.pdf"}
    assert reopened.fingerprint == library_fingerprint(papers)
    changed = [replace(papers[0], mtime_ns=5)]
    assert reopened.fingerprint != library_fingerprint(changed)
    assert reopened.saved == 1
    assert store.load(str(tmp_path / "different")) is None
    assert store.load(root, {"seed.pdf"}, 1) is None
    assert store.load(root, {"different.pdf"}, 2) is None


def test_failed_rebuild_preserves_finished_map_and_corrupt_snapshot_is_ignored(library, tmp_path):
    store = MapStore(library)
    root = str(tmp_path)
    expected = graph()
    assert store.save(root, {"seed.pdf"}, [], expected)
    failed = graph(complete=False)
    failed.warnings = ["Cancelled"]
    assert not store.save(root, {"seed.pdf"}, [], failed)
    assert store.load(root).graph == expected
    assert store.save(root, {"other.pdf"}, [], failed)
    assert not store.load(root, {"other.pdf"}, 2).graph.complete
    with library.connect() as db:
        db.execute("UPDATE reference_maps SET payload='invalid json'")
    assert MapStore(library).load(root) is None


def test_graph_uses_parallel_workers_and_keeps_deterministic_identity_and_levels():
    gate = Barrier(4)
    lock = Lock()
    threads = set()

    class Client:
        def resolve(self, paper):
            from threading import get_ident

            with lock:
                threads.add(get_ident())
            gate.wait(timeout=5)
            return {
                "DOI": "10.1234/" + paper.path,
                "title": [paper.title],
                "reference": [{"DOI": "10.1234/shared"}],
            }

        def work(self, doi):
            return {"DOI": doi, "title": ["Shared work"]}

    papers = [Paper(str(i), f"Seed {i}") for i in range(4)]
    result = build_graph(papers, 2, Client(), Event())
    assert result.complete
    assert len(threads) == 4
    assert len(result.nodes) == 5
    assert result.levels["doi:10.1234/shared"] == 1
    assert len(result.parents("doi:10.1234/shared")) == 4


def test_duplicate_concurrent_requests_and_404s_are_cached_across_sessions(library):
    calls, started, release = [], Event(), Event()

    def handle(request):
        calls.append(request)
        started.set()
        assert release.wait(5)
        return httpx.Response(404)

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(client.request, "/works/missing") for _ in range(4)]
            assert started.wait(5)
            release.set()
            assert [future.result(5) for future in futures] == [None] * 4
        assert len(calls) == 1
    finally:
        release.set()
        client.close()
    reopened = CrossrefClient(
        ReferenceStore(library),
        Event(),
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: (_ for _ in ()).throw(AssertionError("Cached 404 was requested again"))
            )
        ),
        0,
    )
    try:
        assert reopened.request("/works/missing") is None
    finally:
        reopened.close()


def test_openalex_reference_batch_populates_individual_lookup_cache(library):
    calls = []

    def record(identity):
        return {
            "id": "https://openalex.org/" + identity,
            "doi": None,
            "title": "Paper " + identity,
            "referenced_works": [],
        }

    def handle(request):
        calls.append(request)
        assert request.url.path == "/works"
        assert request.url.params["filter"] == "openalex:W1|W2|W3"
        return httpx.Response(200, json={"results": [record(f"W{i}") for i in (1, 2, 3)]})

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    try:
        refs = [{"_openalex_id": f"W{i}"} for i in (1, 2, 3, 1)]
        client.prefetch_references(refs)
        for identity in ("W1", "W2", "W3"):
            assert client.work(identity)["_openalex_id"] == identity
        client.prefetch_references(refs)
        assert len(calls) == 1
    finally:
        client.close()


def test_independent_providers_overlap_and_advertised_limits_are_respected(library):
    started, other_finished = Event(), Event()

    def handle(request):
        if request.url.host == "api.crossref.org":
            started.set()
            assert other_finished.wait(5)
            return httpx.Response(
                200,
                json={"message": {}},
                headers={
                    "x-concurrency-limit": "1",
                    "x-rate-limit-limit": "5",
                    "x-rate-limit-interval": "1s",
                },
            )
        assert started.wait(5)
        other_finished.set()
        return httpx.Response(200, json={"results": []})

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(client.request, "/works/a")
            assert started.wait(5)
            second = pool.submit(client.request, "/works", None, "openalex")
            assert second.result(5) == {"results": []}
            assert first.result(5) == {}
        assert client._concurrency["crossref"] == 1
        assert client.provider_interval("crossref") == 0.2
    finally:
        client.close()


def test_rebuild_bypasses_old_cache_but_deduplicates_within_build(library):
    store = ReferenceStore(library)
    store.cache("/works/a{}", {"title": ["Old"]})
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"message": {"title": ["Fresh"]}})

    client = CrossrefClient(store, Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0)
    try:
        client.refresh_cache = True
        assert client.request("/works/a")["title"] == ["Fresh"]
        assert client.request("/works/a")["title"] == ["Fresh"]
        assert len(calls) == 1
    finally:
        client.close()


def test_doi_reference_batch_skips_individual_crossref_requests(library):
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.host != "api.openalex.org":
            return httpx.Response(404)
        assert request.url.params["filter"] == "doi:10.1234/one|10.1234/two"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.1234/one",
                        "title": "First paper",
                        "authorships": [{"author": {"display_name": "Maya Chen"}}],
                        "publication_year": 2024,
                        "abstract_inverted_index": {"Abstract": [0]},
                        "referenced_works": ["https://openalex.org/W4"],
                    },
                    {
                        "id": "https://openalex.org/W2",
                        "doi": "https://doi.org/10.1234/two",
                        "title": "Second paper",
                        "authorships": [{"author": {"display_name": "Maya Chen"}}],
                        "publication_year": 2024,
                        "abstract_inverted_index": {"Abstract": [0]},
                        "referenced_works": ["https://openalex.org/W4"],
                    },
                    {
                        "id": "https://openalex.org/W3",
                        "doi": "https://doi.org/10.1234/wrong",
                        "title": "Unrequested paper",
                    },
                ]
            },
        )

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    try:
        client.prefetch_references([{"DOI": "10.1234/one"}, {"DOI": "10.1234/two"}])
        assert client.work("10.1234/one")["title"] == ["First paper"]
        assert client.work("10.1234/two")["title"] == ["Second paper"]
        assert client.cached(client.cache_key("/works/10.1234%2Fwrong")) is None
        assert len(calls) == 1
    finally:
        client.close()


def test_parallel_discovery_matches_serial_graph_and_does_not_redraw_per_reference():
    class Client:
        def resolve(self, paper):
            return {
                "DOI": "10.1234/" + paper.path,
                "title": [paper.title],
                "reference": [{"DOI": f"10.1234/ref{i}"} for i in range(50)],
            }

        def work(self, doi):
            return {"DOI": doi, "title": [doi]}

    papers = [Paper(str(i), f"Seed {i}") for i in range(3)]
    events = []
    concurrent = build_graph(papers, 2, Client(), Event(), lambda *a: events.append(a))
    serial = build_graph(papers, 2, Client(), Event(), workers=1)
    assert concurrent == serial
    assert len(concurrent.edges) == 150
    assert len(events) < 15


def test_duplicate_references_do_not_consume_map_capacity():
    class Client:
        def resolve(self, paper):
            return {
                "DOI": "10.1234/seed",
                "title": [paper.title],
                "reference": [
                    {"DOI": "10.1234/shared"},
                    {"DOI": "10.1234/shared"},
                    {"DOI": "10.1234/second"},
                ],
            }

        def work(self, doi):
            return {"DOI": doi, "title": [doi]}

    result = build_graph([Paper("seed.pdf", "Seed")], 1, Client(), Event(), max_nodes=3)
    assert len(result.nodes) == 3
    assert not result.truncated


def test_batched_openalex_record_preserves_richer_publisher_metadata(library):
    store = ReferenceStore(library)
    store.cache(
        "/works/10.1234%2Fone{}",
        {
            "DOI": "10.1234/one",
            "title": ["Publisher title"],
            "abstract": "Publisher abstract",
            "reference": [{"DOI": "10.1234/original"}],
        },
    )

    def handle(request):
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.1234/one",
                        "title": "Alternate title",
                        "abstract_inverted_index": {"Other": [0]},
                    },
                    {"id": "https://openalex.org/W2", "title": "Second work"},
                ]
            },
        )

    client = CrossrefClient(store, Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0)
    try:
        client.prefetch_references([{"_openalex_id": "W1"}, {"_openalex_id": "W2"}])
        item = client.work("W1")
        assert item["title"] == ["Publisher title"]
        assert item["abstract"] == "Publisher abstract"
        assert item["reference"] == [{"DOI": "10.1234/original"}]
    finally:
        client.close()


def test_crossref_batches_openalex_misses_and_leaves_omissions_for_fallback(library):
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.path != "/works":
            return httpx.Response(404)
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": []})
        assert request.url.path == "/works"
        assert request.url.params["filter"] == (
            "doi:10.1234/one,doi:10.1234/two,doi:10.1234/missing"
        )
        assert request.url.params["rows"] == "3"
        return httpx.Response(
            200,
            json={
                "message": {
                    "items": [
                        {
                            "DOI": "10.1234/ONE",
                            "title": ["Publisher title"],
                            "abstract": "An abstract",
                        },
                        {"DOI": "10.1234/two", "title": ["Second title"]},
                        {"DOI": "10.1234/unrequested", "title": ["Wrong title"]},
                        {"DOI": "invalid", "title": ["Invalid identifier"]},
                    ]
                }
            },
        )

    client = CrossrefClient(
        ReferenceStore(library), Event(), httpx.Client(transport=httpx.MockTransport(handle)), 0
    )
    try:
        client.prefetch_references(
            [
                {"DOI": "10.1234/one"},
                {"DOI": "10.1234/two"},
                {"DOI": "10.1234/missing"},
                {"DOI": "10.1234/one"},
            ]
        )
        assert len(calls) == 3  # A Semantic Scholar batch also tries to fill missing fields.
        assert client.cached_work("10.1234/one")["abstract"] == "An abstract"
        assert client.cached_work("10.1234/two")["title"] == ["Second title"]
        assert client.cached(client.cache_key("/works/10.1234%2Fmissing")) is None
        assert client.cached(client.cache_key("/works/10.1234%2Funrequested")) is None
        assert client.work("10.1234/missing") is None  # Individual fallback still runs.
    finally:
        client.close()


def test_slow_first_seed_does_not_leave_other_lookup_workers_idle():
    # The first seed needs a later seed to finish. An input-ordered submission
    # window deadlocks here even though three workers are available to continue.
    later_finished = Event()

    class Client:
        def resolve(self, paper):
            if paper.path == "0":
                assert later_finished.wait(5)
            if paper.path == "7":
                later_finished.set()
            return {"DOI": "10.1234/" + paper.path, "title": [paper.title]}

    papers = [Paper(str(i), f"Seed {i}") for i in range(8)]
    result = build_graph(papers, 1, Client(), Event())
    assert result.complete
    assert list(result.nodes) == ["doi:10.1234/" + str(i) for i in range(8)]


def test_prefetched_titles_are_shown_before_individual_enrichment():
    class Client:
        def resolve(self, paper):
            return {
                "DOI": "10.1234/seed",
                "title": [paper.title],
                "reference": [{"DOI": "10.1234/reference"}],
            }

        def prefetch_references(self, references):
            pass

        def cached_work(self, doi):
            return {"DOI": doi, "title": ["Prefetched paper title"]}

        def work(self, doi):
            return {**self.cached_work(doi), "abstract": "Enriched abstract"}

    events = []
    result = build_graph(
        [Paper("seed.pdf", "Seed")],
        1,
        Client(),
        Event(),
        lambda graph, status: events.append((graph, status)),
    )
    before_enrichment = next(graph for graph, status in events if status.startswith("Level 1"))
    assert before_enrichment.nodes["doi:10.1234/reference"].title == "Prefetched paper title"
    assert not before_enrichment.nodes["doi:10.1234/reference"].abstract
    assert result.nodes["doi:10.1234/reference"].abstract == "Enriched abstract"

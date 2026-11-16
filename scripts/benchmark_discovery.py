"""Repeatable discovery benchmark with simulated HTTP latency and real provider pacing.

Run: .venv/bin/python scripts/benchmark_discovery.py --revision main --output artifacts/before.json
Omit --revision to measure the working tree. No public network requests are made.
"""

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
import types
from dataclasses import asdict
from pathlib import Path
from threading import Event
from urllib.parse import unquote

import httpx

from papercraft.library import Library, Paper


def references_module(revision):
    if not revision:
        import papercraft.references

        return papercraft.references
    source = subprocess.check_output(
        ["git", "show", f"{revision}:src/papercraft/references.py"], text=True
    )
    module = types.ModuleType("benchmark_references")
    sys.modules[module.__name__] = module
    exec(compile(source, f"{revision}/references.py", "exec"), module.__dict__)
    return module


def measure(module, coverage, latency):
    refs = [f"10.1234/reference{i}" for i in range(35)]
    available = set(refs[:coverage])
    calls = []

    def publisher(doi):
        return {
            "DOI": doi,
            "title": [f"Paper {doi}"],
            "author": [{"name": "Example Author"}],
            "published": {"date-parts": [[2025]]},
            "abstract": "A reference paper abstract.",
            "reference": [],
        }

    def openalex(doi):
        return {
            "id": f"https://openalex.org/W{refs.index(doi) + 1}",
            "doi": f"https://doi.org/{doi}",
            "title": f"Paper {doi}",
            "referenced_works": [],
        }

    def handle(request):
        calls.append(str(request.url))
        time.sleep(latency)
        if request.url.host == "api.openalex.org":
            if request.url.path == "/works":
                dois = request.url.params["filter"].removeprefix("doi:").split("|")
                return httpx.Response(
                    200, json={"results": [openalex(d) for d in dois if d in available]}
                )
            return httpx.Response(404)
        if request.url.host == "api.crossref.org":
            if request.url.path == "/works":
                dois = [p.removeprefix("doi:") for p in request.url.params["filter"].split(",")]
                return httpx.Response(
                    200, json={"message": {"items": [publisher(d) for d in dois]}}
                )
            doi = unquote(request.url.path.removeprefix("/works/"))
            return httpx.Response(200, json={"message": publisher(doi)})
        raise AssertionError(f"Unexpected request: {request.url}")

    with tempfile.TemporaryDirectory() as directory:
        library = Library(Path(directory) / "library.sqlite3")
        store = module.ReferenceStore(library)
        papers = [Paper(f"seed{i}.pdf", f"Seed {i}") for i in range(8)]
        for i, paper in enumerate(papers):
            doi = f"10.1234/seed{i}"
            store.link(paper, doi)
            item = publisher(doi)
            item["reference"] = [{"DOI": d} for d in refs[i::8]]
            store.cache("/works/" + doi.replace("/", "%2F") + "{}", item)
        client = module.CrossrefClient(
            store, Event(), httpx.Client(transport=httpx.MockTransport(handle))
        )
        first = None
        start = time.perf_counter()

        def progress(graph, message):
            nonlocal first
            if first is None and any(level > 0 for level in graph.levels.values()):
                first = time.perf_counter() - start

        try:
            graph = module.build_graph(papers, 1, client, client.cancel, progress)
        finally:
            client.close()
        elapsed = time.perf_counter() - start
        assert graph.complete and len(graph.nodes) == 43 and len(graph.edges) == 35
        data = {
            "nodes": {key: asdict(value) for key, value in sorted(graph.nodes.items())},
            "edges": sorted(graph.edges),
            "levels": graph.levels,
            "warnings": graph.warnings,
        }
        digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        return {
            "seconds": elapsed,
            "first_references_seconds": first,
            "requests": len(calls),
            "papers": len(graph.nodes),
            "graph_sha256": digest,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--latency", type=float, default=0.04)
    args = parser.parse_args()
    module = references_module(args.revision)
    results = {
        "revision": args.revision or "working tree",
        "latency_seconds": args.latency,
        "pacing": "application defaults",
        "scenarios": [],
    }
    for label, coverage in [("OpenAlex misses", 0), ("Mixed coverage", 18), ("OpenAlex hits", 35)]:
        runs = []
        for index in range(args.runs):
            result = measure(module, coverage, args.latency)
            runs.append(result)
            print(
                f"{label} {index + 1}: {result['seconds']:.3f}s, {result['requests']} requests",
                flush=True,
            )
        results["scenarios"].append(
            {
                "name": label,
                "runs": runs,
                "median_seconds": statistics.median(r["seconds"] for r in runs),
            }
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()

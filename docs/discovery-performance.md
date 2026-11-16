# Reference map population

Measured on `perf/faster-map-progress`, branched from `main` at `666f007`.

## Cause and changes

OpenAlex batches were already available. DOIs missing from those batches still required
individual Crossref requests with one-second default pacing, followed by optional OpenAlex
enrichment. A 35-reference map could therefore take over 34 seconds even with fast responses.

The new fallback fetches up to 50 remaining DOIs in a Crossref `/works` request, using
repeated `doi` filters with OR semantics. Returned identifiers are validated against the
requested batch. Omitted records retain individual lookups and DataCite/OpenAlex fallbacks.
Provider limits, retry backoff, cancellation, cache freshness and map limits remain active.
See [Crossref's multiple-filter documentation](https://github.com/CrossRef/rest-api-doc#multiple-filters).

Workers now refill their queue whenever a lookup completes, while graph mutations remain
in input order. One slow lookup therefore no longer leaves the other workers idle.
Prefetched titles appear before individual enrichment instead of waiting as DOI-only cards.

Construction now displays a status row with the current phase, counts, an animated busy
bar and elapsed time. The build button reads “Building map…”, and cancellation displays
“Stopping the current operation…”. The timer and progress row stop when the task finishes.
The bar is indeterminate because discovery cannot know the final number of papers in advance.

## Measurements

Medians from three runs per version, using the actual discovery builder, HTTP client,
SQLite cache and default provider pacing. Each run has eight cached, linked seeds and
35 unique references, yielding an identical 43-node, 35-edge map. HTTP responses use
`httpx.MockTransport` with 40 ms latency. Reference metadata starts uncached each run.
Seed identification, PDF parsing/OCR, UI painting and public-service latency are excluded.

| Reference coverage | Main | Optimized | Speedup | HTTP requests |
| --- | ---: | ---: | ---: | ---: |
| OpenAlex misses all 35 | 34.139 s | 5.303 s | 6.44× | 71 → 37 |
| OpenAlex supplies 18 of 35 | 16.152 s | 2.603 s | 6.21× | 35 → 19 |
| OpenAlex supplies all 35 | 0.082 s | 0.084 s | Essentially unchanged | 1 → 1 |

All final node metadata, edges, levels and warnings have identical SHA-256 digests
between versions in every scenario. These are controlled benchmark results, not a
guarantee of a fixed speedup for every folder or external API response time.

## Reproduce

From the repository root:

```sh
.venv/bin/python scripts/benchmark_discovery.py --revision 666f007 --output artifacts/discovery-before.json
.venv/bin/python scripts/benchmark_discovery.py --output artifacts/discovery-after.json
```

Recorded [baseline timings](benchmarks/discovery-before.json) and
[optimized timings](benchmarks/discovery-after.json) include every run and graph digest.
The [comparative charts](benchmarks/discovery-speed-comparison.html) are included alongside them.

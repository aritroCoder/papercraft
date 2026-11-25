"""Build the visible citation graph from available relationships as they arrive."""

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from time import monotonic, time

from papercraft.citation_index import pdf_identity, reference_identity
from papercraft.doi_matching import bibliographic_match
from papercraft.pdf_bibliography import read_bibliography
from papercraft.reference_filters import incoming_counts, ordered_papers
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    LookupTimedOut,
    ReferenceGraph,
    ReferencePaper,
    check_cancel,
    parse_work,
    reference_stub,
    reference_title_missing,
)

LOOKUP_SECONDS = 4.0
REFRESH_SECONDS = 7 * 24 * 3600
LOOKUP_BATCH = 30
MATCH_BATCH = 8
CITING_BATCH = 50
MAX_CITING_PAGE = 100  # OpenAlex basic pagination ends at 10,000 results.


def work_reference(node):
    return {
        "DOI": node.doi,
        "_openalex_id": node.openalex_id,
        "article-title": node.title if not node.citation else "",
        "author": node.authors,
        "year": node.year,
        "unstructured": node.citation,
    }


class CitationExplorer:
    def __init__(self, client, index, cancel, progress, *, lookup_seconds=LOOKUP_SECONDS):
        self.client = client
        self.index = index
        self.cancel = cancel
        self.progress = progress
        self.lookup_seconds = lookup_seconds
        self.last_update = 0.0
        self.graph = ReferenceGraph(interactive=True)
        self.references = {}

    def publish(self, message, *, force=False):
        now = monotonic()
        if force or now - self.last_update >= 0.15:
            self.last_update = now
            self.progress(self.graph.snapshot(), message)

    def run_jobs(self, tasks, status, *, deadline=None):
        """Apply completed work immediately. Requests and scheduler waits share a deadline."""
        if deadline is None:
            deadline = monotonic() + self.lookup_seconds
        if not tasks:
            return
        pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="citation")

        def run(task):
            check_cancel(self.cancel)
            return task(deadline)

        try:
            pending = {pool.submit(run, task): key for key, task in tasks}
            while pending and monotonic() < deadline:
                check_cancel(self.cancel)
                done, _ = wait(
                    pending,
                    timeout=max(0, min(0.1, deadline - monotonic())),
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    key = pending.pop(future)
                    try:
                        yield key, future.result(), ""
                    except LookupTimedOut:
                        yield key, None, "Lookup timed out"
                    except DiscoveryError:
                        yield key, None, "Metadata lookup unavailable"
                self.publish(status)
            for future, key in pending.items():
                future.cancel()
                yield key, None, "Lookup timed out"
            if pending:
                self.publish(status, force=True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    def canonical(self, identity):
        while identity in self.graph.aliases:
            identity = self.graph.aliases[identity]
        return identity

    def replace_node(self, identity, paper):
        old = self.graph.nodes[identity]
        target = self.canonical(paper.id)
        existing = self.graph.nodes.get(target)
        self.graph.nodes[target] = replace(
            paper,
            id=target,
            title=next(
                (
                    node.title
                    for node in (paper, old, existing)
                    if node and not reference_title_missing(node)
                ),
                paper.title,
            ),
            local_paths=tuple(
                dict.fromkeys((*old.local_paths, *(existing.local_paths if existing else ())))
            ),
            abstract=paper.abstract or old.abstract or (existing.abstract if existing else ""),
            openalex_id=paper.openalex_id
            or old.openalex_id
            or (existing.openalex_id if existing else ""),
            citation=old.citation or (existing.citation if existing else "") or paper.citation,
            authors=paper.authors or old.authors or (existing.authors if existing else ""),
            year=paper.year or old.year or (existing.year if existing else ""),
            venue=paper.venue or old.venue or (existing.venue if existing else ""),
            lookup_status="Listed in PDF"
            if old.citation and old.lookup_status == "Listed in PDF"
            else "",
            references_status=old.references_status
            or (existing.references_status if existing else ""),
        )
        if target != identity:
            self.graph.aliases[identity] = target
            level = self.graph.levels.pop(identity)
            self.graph.levels[target] = min(
                level,
                self.graph.levels.get(target, level),
                key=lambda level: (level > 0, abs(level)),
            )
            if existing is None:
                # Keep the matched citation in its original bibliography position.
                self.graph.nodes = {
                    (target if key == identity else key): self.graph.nodes[target]
                    if key == identity
                    else node
                    for key, node in self.graph.nodes.items()
                    if key != target
                }
            else:
                self.graph.nodes.pop(identity)
            self.graph.edges = {
                (a, b)
                for source, dest in self.graph.edges
                if (a := self.canonical(source)) != (b := self.canonical(dest))
            }
        return target

    def reference_aliases(self, parent, work):
        """Combine verified identifiers and match PDF citation text conservatively."""
        for source, child in tuple(self.graph.edges):
            if source != parent:
                continue
            node = self.graph.nodes[child]
            if (
                node.id.startswith("entry:")
                and node.citation
                and bibliographic_match(work, citation=node.citation)
            ):
                yield child

    def add_references(self, identity, refs):
        identity = self.canonical(identity)
        level = self.graph.levels[identity]
        if not refs or level >= self.graph.depth:
            return
        pdf_order = []
        keys = [reference_identity(ref) for ref in refs]
        cached_papers = self.index.papers(keys)
        legacy = {
            key: reference_stub(ref, identity, position).id
            for position, (key, ref) in enumerate(zip(keys, refs, strict=True))
            if key.startswith("entry:")
        }
        manual_links = self.client.store.reference_dois((*legacy, *legacy.values()))
        for key, ref in zip(keys, refs, strict=True):
            if key.startswith("local:"):
                continue  # Old map-local nodes cannot identify a paper outside that map.
            manual = manual_links.get(key) or manual_links.get(legacy.get(key))
            if manual:
                ref = {**ref, "DOI": manual}
            entry = reference_identity(ref) if manual else key
            cached = cached_papers.get(key)
            target = self.canonical(cached.id if cached and not manual else entry)
            if target == identity:
                continue
            stub = reference_stub(ref, identity, 0)
            previous = self.graph.nodes.get(target)
            paper = previous or cached or stub
            # Keep a confirmed title. Prefer a structured or PDF label over an identifier.
            title = paper.title
            if reference_title_missing(paper) or (
                not paper.source and title == paper.citation and ref.get("article-title")
            ):
                title = stub.title
            self.graph.nodes[target] = replace(
                paper,
                id=target,
                title=title,
                doi=paper.doi or stub.doi,
                openalex_id=paper.openalex_id or stub.openalex_id,
                authors=paper.authors or stub.authors,
                year=paper.year or stub.year,
                venue=paper.venue or stub.venue,
                citation=paper.citation or stub.citation,
                lookup_status=paper.lookup_status
                or ("Listed in PDF" if ref.get("_pdf") and not paper.source else ""),
                detail=previous.detail if previous else "",
            )
            self.graph.levels[target] = min(self.graph.levels.get(target, level + 1), level + 1)
            if key != target:
                self.graph.aliases[key] = target
            self.references[target] = {
                **self.references.get(target, {}),
                **{field: value for field, value in ref.items() if value},
            }
            self.graph.edges.add((identity, target))
            if ref.get("_pdf"):
                pdf_order.append(target)
        ordered = list(dict.fromkeys(self.canonical(key) for key in pdf_order))
        if len(ordered) > 1:
            # Replace only these siblings' positions, leaving the other cards in place.
            positions = set(ordered)
            reordered = iter(ordered)
            nodes = self.graph.nodes
            self.graph.nodes = {
                (key := next(reordered) if identity in positions else identity): nodes[key]
                for identity in nodes
            }

    def cached_reference(self, ref):
        return self.client.cached_graph_work(ref.get("DOI") or ref.get("_openalex_id"))

    def apply_work(self, identity, item, *, follow=True):
        work = parse_work(item)
        identity = self.canonical(identity)
        target = self.replace_node(identity, work)
        if work.openalex_id and work.doi:
            alias = "openalex:" + work.openalex_id
            if alias in self.graph.nodes and alias != target:
                self.replace_node(alias, self.graph.nodes[target])
        self.index.save_paper(
            self.graph.nodes[target], identity if not identity.startswith("local:") else None
        )
        parents = self.graph.parents(target)
        for parent in parents:
            aliases = list(self.reference_aliases(parent, item))
            if len(aliases) == 1:
                self.index.save_paper(self.graph.nodes[target], aliases[0])
                self.replace_node(aliases[0], self.graph.nodes[target])
        refs = item.get("reference") or []
        if refs or item.get("_references_checked"):
            self.index.save_bibliography(target, refs, checked=True)
        known = []
        if follow:
            known, _checked = self.index.bibliography(target)
            self.add_references(target, known)
        status = ""
        if item.get("_lookup_timed_out"):
            status = "Lookup timed out"
        elif follow and item.get("_references_checked") and not known:
            status = "No references found"
        elif (
            self.graph.levels[target] < self.graph.depth
            and not known
            and self.graph.nodes[target].references_status
            and self.client.provider_errors
        ):
            status = "Reference lookup unavailable"
        self.graph.nodes[target] = replace(self.graph.nodes[target], references_status=status)
        return target

    def remote_seed(self, paper, deadline):
        with self.client.explore_lookup("references", deadline):
            return self.client.resolve(paper)

    def local_seed(self, paper, deadline):
        refs = read_bibliography(
            paper.path, lambda: self.cancel.is_set() or monotonic() >= deadline
        )
        if refs:
            self.index.save_bibliography(pdf_identity(paper), refs, checked=True)
        return refs

    def build(self, papers, depth, *, parent_depth=0, refresh=False):
        papers = list(papers)
        self.graph.depth = depth
        self.graph.parent_depth = parent_depth
        for paper in papers:
            key = "local:" + paper.path
            doi = self.client.store.linked_doi(paper) or paper.doi
            self.graph.nodes[key] = ReferencePaper(
                key,
                paper.title,
                paper.authors,
                paper.year,
                paper.abstract,
                doi=doi,
                local_paths=(paper.path,),
                references_status="Checking references…",
            )
            self.graph.levels[key] = 0
        try:
            tasks = []
            for paper in papers:
                key = "local:" + paper.path
                refs, checked = self.index.bibliography(pdf_identity(paper))
                self.add_references(key, refs)
                work = None
                known = []
                doi = self.graph.nodes[key].doi
                if doi:
                    known, _ = self.index.bibliography("doi:" + doi)
                    self.add_references(key, known)
                    work = self.client.cached_graph_work(doi)
                    if work:
                        self.apply_work(key, work)
                if not checked:
                    tasks.append(
                        ((key, "pdf"), lambda deadline, p=paper: self.local_seed(p, deadline))
                    )
                if refresh or not (refs or known or (work and work.get("reference"))):
                    tasks.append(
                        ((key, "online"), lambda deadline, p=paper: self.remote_seed(p, deadline))
                    )
            message = "Reading PDF bibliographies and checking online references…"
            self.publish(message, force=True)
            for (key, kind), result, error in self.run_jobs(tasks, message):
                key = self.canonical(key)
                before = len(self.graph.edges)
                if result and kind == "pdf":
                    self.add_references(key, result)
                elif result:
                    key = self.apply_work(key, result)
                elif kind == "online":
                    status = error or "Online match not found"
                    self.graph.nodes[key] = replace(
                        self.graph.nodes[key],
                        references_status=status,
                        needs_doi=not error
                        and not self.graph.nodes[key].doi
                        and not self.graph.nodes[key].openalex_id,
                    )
                if len(self.graph.edges) > before:
                    self.publish(
                        f"{len(self.graph.edges)} reference links found · checking sources…",
                        force=before == 0,
                    )
            for level in range(1, depth + 1):
                ids = [
                    identity
                    for identity in self.graph.nodes
                    if self.graph.levels[identity] == level
                ]
                self.expand_level(ids, follow=level < depth, refresh=refresh)
            if parent_depth:
                self.find_citing_papers()
        except Cancelled:
            self.graph.warn("Discovery cancelled. Discovered references were kept.")
        return self.finish()

    def cited_seed(self, node, deadline):
        item = self.fetch(node, deadline, "identity") if not node.doi else None
        doi = node.doi or (item or {}).get("DOI")
        if doi and not (item or {}).get("_openalex_id"):
            with self.client.explore_lookup("identity", deadline):
                item = self.client.openalex_work(doi)
        return item

    def citing_page(self, identifiers, page, deadline):
        with self.client.explore_lookup("identity", deadline):
            return self.client.citing_works_page(identifiers, page)

    def find_citing_papers(self):
        targets = {}
        tasks = []
        for identity, level in self.graph.levels.items():
            if level != 0:
                continue
            node = self.graph.nodes[identity]
            if node.openalex_id:
                targets.setdefault(node.openalex_id, set()).add(identity)
            else:
                tasks.append(
                    (identity, lambda deadline, node=node: self.cited_seed(node, deadline))
                )
        message = "Finding papers that cite the seeds…"
        self.publish(message, force=True)
        for identity, item, _ in self.run_jobs(tasks, message):
            if item and (identifier := item.get("_openalex_id")):
                node = self.graph.nodes[identity]
                self.graph.nodes[identity] = replace(
                    node,
                    openalex_id=identifier,
                    doi=node.doi or item.get("DOI", ""),
                    needs_doi=False,
                )
                targets.setdefault(identifier, set()).add(identity)
            else:
                self.graph.truncated = True
                self.graph.warn("Some seeds could not be matched in OpenAlex for parent lookup.")

        identities = {
            key: node.id
            for node in self.graph.nodes.values()
            for key in (node.doi, node.openalex_id)
            if key
        }
        for depth in range(1, self.graph.parent_depth + 1):
            if not targets:
                break
            targets = self.expand_citing_level(targets, identities, depth)

    def expand_citing_level(self, targets, identities, depth):
        identifiers = sorted(targets)
        batches = [
            identifiers[start : start + CITING_BATCH]
            for start in range(0, len(identifiers), CITING_BATCH)
        ]
        next_targets = {}
        incomplete = False
        deadline = monotonic() + self.lookup_seconds
        message = f"Finding citing papers · parent level {depth}…"
        page = 1
        while batches and page <= MAX_CITING_PAGE and monotonic() < deadline:
            tasks = [
                (batch, lambda until, batch=batch, page=page: self.citing_page(batch, page, until))
                for batch in batches
            ]
            batches = []
            for batch, result, _ in self.run_jobs(tasks, message, deadline=deadline):
                if result is None:
                    incomplete = True
                    continue
                works, more = result
                if more:
                    batches.append(batch)
                for item in works:
                    self.add_citing_work(item, targets, identities, next_targets, depth)
            page += 1
        if batches or incomplete:
            self.graph.truncated = True
            self.graph.warn("Some citing papers may be missing. Rebuild map to retry.")
        self.publish(message, force=True)
        return next_targets

    def add_citing_work(self, item, targets, identities, next_targets, depth):
        work = parse_work(item)
        cited = {
            self.canonical(target)
            for ref in item["reference"]
            for target in targets.get(ref["_openalex_id"], ())
        }
        doi_match = self.canonical(identities.get(work.doi, work.id))
        identifier_match = self.canonical(identities.get(work.openalex_id, work.id))
        identity = doi_match if doi_match in self.graph.nodes else identifier_match
        if not cited - {identity}:
            return
        if doi_match != identifier_match and all(
            key in self.graph.nodes for key in (doi_match, identifier_match)
        ):
            existing = self.graph.nodes[doi_match]
            self.replace_node(identifier_match, replace(existing, openalex_id=work.openalex_id))
        cited = {self.canonical(target) for target in cited} - {identity}
        if not cited:
            return
        existing = self.graph.nodes.get(identity)
        if existing and not existing.source and self.graph.levels[identity] > 0:
            self.replace_node(identity, replace(work, id=identity))
        elif existing:
            self.graph.nodes[identity] = replace(
                existing,
                doi=existing.doi or work.doi,
                openalex_id=existing.openalex_id or work.openalex_id,
            )
        else:
            self.graph.nodes[identity] = replace(work, id=identity)
        for key in (work.doi, work.openalex_id):
            if key:
                identities[key] = identity
        self.graph.edges.update((identity, target) for target in cited)
        if self.graph.levels.get(identity, 1) > 0:
            self.graph.levels[identity] = -depth
        if self.graph.levels[identity] == -depth:
            next_targets.setdefault(work.openalex_id, set()).add(identity)

    def fetch(self, node, deadline, field):
        with self.client.explore_lookup(field, deadline):
            if node.doi or node.openalex_id:
                return self.client.work(node.doi or node.openalex_id)
            if node.local_paths:
                paper = self.client.store.library.get(node.local_paths[0])
                if paper:
                    return self.client.resolve(paper)
            ref = self.references.get(node.id, work_reference(node))
            return self.client.resolve_reference(ref, node.id)

    def expand_level(self, identities, *, follow, refresh=False):
        if not identities:
            return
        pending = []
        counts = incoming_counts(self.graph)
        ranked = ordered_papers(
            (self.graph.nodes[identity] for identity in identities), counts, "incoming_desc"
        )
        bibliographies = self.index.bibliographies(identities) if follow else {}
        for node in ranked:
            check_cancel(self.cancel)
            identity = node.id
            if not follow and node.source and (node.doi or node.openalex_id):
                continue
            if follow:
                refs, checked = bibliographies.get(identity, ([], None))
                self.add_references(identity, refs)
                if checked and not refresh and time() - checked < REFRESH_SECONDS:
                    if not refs:
                        self.graph.nodes[identity] = replace(
                            self.graph.nodes[identity], references_status="No references found"
                        )
                    continue
            if len(pending) < LOOKUP_BATCH:
                pending.append(identity)
        if not pending:
            self.publish(f"{len(self.graph.edges)} reference links found", force=True)
            return
        refs = [self.references.get(i, work_reference(self.graph.nodes[i])) for i in pending]
        message = f"Matching {len(pending)} references…"
        self.publish(message, force=True)
        for _, _, _ in self.run_jobs(
            [("batch", lambda deadline: self.prefetch(refs, deadline, follow))], message
        ):
            pass
        tasks = []
        unmatched = 0
        for identity in dict.fromkeys(map(self.canonical, pending)):
            identity = self.canonical(identity)
            node = self.graph.nodes[identity]
            ref = self.references.get(identity, work_reference(node))
            item = self.cached_reference(ref)
            if item:
                identity = self.apply_work(identity, item, follow=follow)
                if not follow and item.get("title"):
                    continue
                node = self.graph.nodes[identity]
                if follow and not refresh:
                    _, checked = self.index.bibliography(identity)
                    if checked and time() - checked < REFRESH_SECONDS:
                        continue
            if not node.doi and not node.openalex_id:
                if unmatched >= MATCH_BATCH:
                    continue
                unmatched += 1
            self.graph.nodes[identity] = replace(
                node,
                lookup_status="Matching paper…" if not item else node.lookup_status,
                references_status="Checking references…" if follow else "",
            )
            tasks.append(
                (
                    identity,
                    lambda deadline, node=node: self.fetch(
                        node, deadline, "references" if follow else "identity"
                    ),
                )
            )
        self.publish(message, force=True)
        for identity, item, error in self.run_jobs(tasks, message):
            self.apply_lookup(identity, item, error, follow=follow)
            self.publish(f"{len(self.graph.edges)} reference links found · matching papers…")

    def prefetch(self, refs, deadline, follow):
        with self.client.explore_lookup("references" if follow else "identity", deadline):
            self.client.prefetch_references(refs)

    def apply_lookup(self, identity, item, error, *, follow=True):
        identity = self.canonical(identity)
        if item:
            self.apply_work(identity, item, follow=follow)
        else:
            node = self.graph.nodes[identity]
            if node.doi or node.openalex_id:
                self.graph.nodes[identity] = replace(
                    node,
                    lookup_status=error or "Paper details unavailable",
                    references_status=error if node.references_status else "",
                )
            else:
                self.graph.nodes[identity] = replace(
                    node,
                    lookup_status=error or "No online match found",
                    references_status=error if node.references_status else "",
                    needs_doi=not error,
                )

    def expand(self, graph, identity):
        self.graph = graph.snapshot()
        self.graph.interactive = True
        if graph.levels[identity] < 0:
            return self.graph
        if graph.levels[identity] == graph.depth and graph.depth < 4:
            self.graph.depth += 1
        refs, checked = self.index.bibliography(identity)
        node = graph.nodes[identity]
        try:
            if node.local_paths and (paper := self.client.store.library.get(node.local_paths[0])):
                pdf_refs, pdf_checked = self.index.bibliography(pdf_identity(paper))
                if not pdf_checked:
                    for _, result, _ in self.run_jobs(
                        [(identity, lambda deadline: self.local_seed(paper, deadline))],
                        "Reading the selected PDF bibliography…",
                    ):
                        pdf_refs = result or pdf_refs
                self.add_references(identity, pdf_refs)
                checked = checked or (time() if pdf_refs else pdf_checked)
            self.add_references(identity, refs)
            message = "Fetching references for the selected paper…"
            self.publish(message, force=True)
            if not checked or time() - checked >= REFRESH_SECONDS:
                node = self.graph.nodes[identity]
                self.graph.nodes[identity] = replace(node, references_status="Checking references…")
                self.publish(message, force=True)
                for key, item, error in self.run_jobs(
                    [(identity, lambda deadline: self.fetch(node, deadline, "references"))], message
                ):
                    self.apply_lookup(key, item, error)
                    if item:
                        target = self.canonical(key)
                        self.expand_level(
                            [child for parent, child in self.graph.edges if parent == target],
                            follow=False,
                        )
            elif not any(parent == identity for parent, _ in self.graph.edges):
                self.graph.nodes[identity] = replace(
                    self.graph.nodes[identity], references_status="No references found"
                )
        except Cancelled:
            self.graph.warn("Expansion cancelled. Discovered references were kept.")
        return self.finish()

    def details(self, node):
        try:
            item = self.fetch(node, monotonic() + self.lookup_seconds, "abstract")
        except LookupTimedOut:
            return None, "Lookup timed out"
        except DiscoveryError:
            return None, "Metadata lookup unavailable"
        if not item:
            return (
                None,
                "No online match found"
                if node.citation and not (node.doi or node.openalex_id)
                else "Paper details unavailable",
            )
        paper = parse_work(item)
        self.index.save_paper(paper, node.id if node.citation else None)
        if item.get("reference"):
            self.index.save_bibliography(paper.id, item["reference"], checked=True)
        if item.get("_lookup_timed_out"):
            return paper, "Lookup timed out"
        return paper, "" if paper.abstract else "No abstract found"

    def finish(self):
        levels = {key: 0 for key, value in self.graph.levels.items() if value == 0}
        children = {}
        for parent, child in self.graph.edges:
            children.setdefault(parent, []).append(child)
        frontier = deque(levels)
        while frontier:
            parent = frontier.popleft()
            for child in children.get(parent, ()):
                if child not in levels and self.graph.levels[child] >= 0:
                    levels[child] = levels[parent] + 1
                    frontier.append(child)
        self.graph.levels.update(levels)
        for identity, paper in self.graph.nodes.items():
            if paper.references_status == "Checking references…":
                self.graph.nodes[identity] = replace(paper, references_status="")
            if paper.lookup_status == "Matching paper…":
                self.graph.nodes[identity] = replace(self.graph.nodes[identity], lookup_status="")
        self.graph.complete = (
            not (self.graph.parent_depth and self.graph.truncated)
            and not self.cancel.is_set()
            and not any(
                "timed out" in p.lookup_status.lower()
                or "timed out" in p.references_status.lower()
                or "unavailable" in p.lookup_status.lower()
                or "unavailable" in p.references_status.lower()
                for p in self.graph.nodes.values()
            )
        )
        return self.graph

"""Build the visible citation graph from available relationships as they arrive."""

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from time import monotonic, time

from papercraft.citation_index import pdf_identity, reference_identity
from papercraft.doi_matching import bibliographic_match
from papercraft.pdf_bibliography import read_bibliography
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    LookupTimedOut,
    ReferenceGraph,
    ReferencePaper,
    check_cancel,
    parse_work,
    reference_stub,
)

LOOKUP_SECONDS = 4.0
REFRESH_SECONDS = 7 * 24 * 3600
MAX_PAPERS = 200
MAX_REFERENCES = 50
MATCH_BATCH = 8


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

    def run_jobs(self, tasks, status):
        """Apply completed work immediately. Requests and scheduler waits share a deadline."""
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
            local_paths=tuple(
                dict.fromkeys((*old.local_paths, *(existing.local_paths if existing else ())))
            ),
            abstract=paper.abstract or old.abstract or (existing.abstract if existing else ""),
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
            self.graph.levels[target] = min(
                self.graph.levels.pop(identity), self.graph.levels.get(target, self.graph.depth)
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

    def add_references(self, identity, refs, limit):
        identity = self.canonical(identity)
        level = self.graph.levels[identity]
        if level >= self.graph.depth:
            return
        pdf_order = []
        for position, ref in enumerate(refs[:MAX_REFERENCES]):
            key = reference_identity(ref)
            if key.startswith("entry:"):
                # Manual links from saved maps used the parent and bibliography position.
                old_id = reference_stub(ref, identity, position).id
                manual = self.client.store.reference_doi(key) or self.client.store.reference_doi(
                    old_id
                )
                if manual:
                    ref = {**ref, "DOI": manual}
            if key.startswith("local:"):
                continue  # Old map-local nodes cannot identify a paper outside that map.
            entry = reference_identity(ref)
            cached_work = self.cached_reference(ref)
            cached = self.index.paper(key) or (parse_work(cached_work) if cached_work else None)
            if cached:
                target = self.canonical(cached.id)
            else:
                target = self.canonical(entry)
            if target == identity:
                continue
            if (identity, target) not in self.graph.edges and sum(
                parent == identity for parent, _ in self.graph.edges
            ) >= MAX_REFERENCES:
                self.graph.truncated = True
                continue
            if target not in self.graph.nodes:
                if len(self.graph.nodes) >= limit:
                    self.graph.truncated = True
                    continue
                stub = reference_stub(ref, identity, 0)
                self.graph.nodes[target] = replace(
                    cached or stub,
                    id=target,
                    openalex_id=(cached.openalex_id if cached else "")
                    or ref.get("_openalex_id", ""),
                    citation=ref.get("unstructured", "")
                    if ref.get("_pdf")
                    else (cached.citation if cached else ""),
                    lookup_status="Listed in PDF" if ref.get("_pdf") and not cached else "",
                    detail="",
                )
                self.graph.levels[target] = level + 1
            else:
                self.graph.levels[target] = min(self.graph.levels[target], level + 1)
                existing = self.graph.nodes[target]
                citation = ref.get("unstructured", "") if ref.get("_pdf") else ""
                if citation and not existing.citation:
                    self.graph.nodes[target] = replace(
                        existing,
                        citation=citation,
                        title=citation
                        if existing.title in {existing.doi, "Unresolved reference"}
                        else existing.title,
                        lookup_status=existing.lookup_status
                        or ("Listed in PDF" if not existing.source else ""),
                    )
            if key != target:
                self.graph.aliases[key] = target
            self.references[target] = {**self.references.get(target, {}), **ref}
            self.graph.edges.add((identity, target))
            if ref.get("_pdf"):
                pdf_order.append(target)
            if cached_work:
                aliases = list(self.reference_aliases(identity, cached_work))
                if len(aliases) == 1:
                    self.index.save_paper(self.graph.nodes[target], aliases[0])
                    self.replace_node(aliases[0], self.graph.nodes[target])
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
        if len(refs) > MAX_REFERENCES:
            self.graph.truncated = True

    def cached_reference(self, ref):
        return self.client.cached_graph_work(ref.get("DOI") or ref.get("_openalex_id"))

    def apply_work(self, identity, item, limit):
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
        known, _checked = self.index.bibliography(target)
        self.add_references(target, known, limit)
        status = ""
        if item.get("_lookup_timed_out"):
            status = "Lookup timed out"
        elif item.get("_references_checked") and not known:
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

    def build(self, papers, depth, *, refresh=False):
        papers = list(papers)
        self.graph.depth = depth
        self.graph.truncated = len(papers) > MAX_PAPERS
        papers = papers[:MAX_PAPERS]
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
        limit = len(papers) + (MAX_PAPERS - len(papers) + depth - 1) // depth
        try:
            tasks = []
            for paper in papers:
                key = "local:" + paper.path
                refs, checked = self.index.bibliography(pdf_identity(paper))
                self.add_references(key, refs, limit)
                work = None
                known = []
                doi = self.graph.nodes[key].doi
                if doi:
                    known, _ = self.index.bibliography("doi:" + doi)
                    self.add_references(key, known, limit)
                    work = self.client.cached_graph_work(doi)
                    if work:
                        self.apply_work(key, work, limit)
                if not checked:
                    tasks.append(((key, "pdf"), lambda limit, p=paper: self.local_seed(p, limit)))
                if refresh or not (refs or known or (work and work.get("reference"))):
                    tasks.append(
                        ((key, "online"), lambda limit, p=paper: self.remote_seed(p, limit))
                    )
            message = "Reading PDF bibliographies and checking online references…"
            self.publish(message, force=True)
            for (key, kind), result, error in self.run_jobs(tasks, message):
                key = self.canonical(key)
                before = len(self.graph.edges)
                if result and kind == "pdf":
                    self.add_references(key, result, limit)
                elif result:
                    key = self.apply_work(key, result, limit)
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
                limit = len(self.graph.nodes) + (
                    MAX_PAPERS - len(self.graph.nodes) + max(1, depth - level) - 1
                ) // max(1, depth - level)
                self.expand_level(ids, limit, follow=level < depth, refresh=refresh)
        except Cancelled:
            self.graph.warn("Discovery cancelled. Discovered references were kept.")
        return self.finish()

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

    def expand_level(self, identities, limit, *, follow, refresh=False):
        if not identities:
            return
        pending = []
        for identity in identities:
            node = self.graph.nodes[identity]
            if not follow and node.source and (node.doi or node.openalex_id):
                continue
            if follow:
                refs, checked = self.index.bibliography(identity)
                self.add_references(identity, refs, limit)
                if checked and not refresh and time() - checked < REFRESH_SECONDS:
                    if not refs:
                        self.graph.nodes[identity] = replace(
                            self.graph.nodes[identity], references_status="No references found"
                        )
                    continue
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
                # The last column gets titles only. Its edges are fetched on expansion.
                if follow:
                    identity = self.apply_work(identity, item, limit)
                    node = self.graph.nodes[identity]
                else:
                    self.replace_node(identity, parse_work(item))
                    continue
            known, checked = self.index.bibliography(identity)
            if follow:
                self.add_references(identity, known, limit)
            if (
                follow
                and (known or checked)
                and not refresh
                and checked
                and time() - checked < REFRESH_SECONDS
            ):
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
            self.apply_lookup(identity, item, error, limit)
            self.publish(f"{len(self.graph.edges)} reference links found · matching papers…")

    def prefetch(self, refs, deadline, follow):
        with self.client.explore_lookup("references" if follow else "identity", deadline):
            self.client.prefetch_references(refs)

    def apply_lookup(self, identity, item, error, limit):
        identity = self.canonical(identity)
        if item:
            self.apply_work(identity, item, limit)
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
                    lookup_status=error or "Match uncertain",
                    references_status=error if node.references_status else "",
                    needs_doi=not error,
                )

    def expand(self, graph, identity):
        self.graph = graph.snapshot()
        self.graph.interactive = True
        if graph.levels[identity] == graph.depth and graph.depth < 4:
            self.graph.depth += 1
        refs, checked = self.index.bibliography(identity)
        node = graph.nodes[identity]
        if node.local_paths and (paper := self.client.store.library.get(node.local_paths[0])):
            refs, checked = (
                self.index.bibliography(pdf_identity(paper)) if not refs else (refs, checked)
            )
        try:
            self.add_references(identity, refs, MAX_PAPERS)
            message = "Fetching references for the selected paper…"
            self.publish(message, force=True)
            if not checked or time() - checked >= REFRESH_SECONDS:
                node = graph.nodes[identity]
                self.graph.nodes[identity] = replace(node, references_status="Checking references…")
                self.publish(message, force=True)
                for key, item, error in self.run_jobs(
                    [(identity, lambda deadline: self.fetch(node, deadline, "references"))], message
                ):
                    self.apply_lookup(key, item, error, MAX_PAPERS)
            elif not refs:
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
                "Match uncertain"
                if node.citation and not node.doi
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
                if child not in levels:
                    levels[child] = levels[parent] + 1
                    frontier.append(child)
        self.graph.levels.update(levels)
        for identity, paper in self.graph.nodes.items():
            if paper.references_status == "Checking references…":
                self.graph.nodes[identity] = replace(paper, references_status="")
            if paper.lookup_status == "Matching paper…":
                self.graph.nodes[identity] = replace(self.graph.nodes[identity], lookup_status="")
        self.graph.complete = not self.cancel.is_set() and not any(
            "timed out" in p.lookup_status.lower()
            or "timed out" in p.references_status.lower()
            or "unavailable" in p.lookup_status.lower()
            or "unavailable" in p.references_status.lower()
            for p in self.graph.nodes.values()
        )
        if self.graph.truncated:
            self.graph.warn(
                "Map limit reached. Showing up to 200 papers and 50 references per paper."
            )
        return self.graph

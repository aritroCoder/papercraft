"""Background front-matter recovery using the shared Explore metadata resolver."""

import logging
import re
from dataclasses import replace
from pathlib import Path
from threading import Event

import httpx
from PySide6.QtCore import QObject, QRunnable, Signal

from papercraft.ai import ChatError
from papercraft.indexing import clean, extract_abstract
from papercraft.ocr import PaperText, check_cancelled, fingerprint, prepare_text
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    MetadataResolver,
    ReferenceStore,
    parse_work,
)

log = logging.getLogger(__name__)
# Retry older Crossref-only attempts once with the shared multi-provider resolver.
METADATA_VERSION = "scholarly-v3"


def metadata_stamp(path):
    return f"{METADATA_VERSION}:{fingerprint(path)}"


def title_key(value):
    return " ".join(re.findall(r"\w+", clean(value).casefold()))


def fallback_title(paper):
    return (
        title_key(paper.title) == title_key(Path(paper.path).stem.replace("_", " "))
        or "Title recovered from front-page text." in paper.detail
    )


def needs_enrichment(paper):
    return paper.status not in {"locked", "error"} and (
        not paper.abstract
        or not paper.authors
        or not paper.year
        or not paper.doi
        or fallback_title(paper)
    )


def front_titles(text):
    """Include line-wrapped title candidates without requiring author-name guesses."""
    candidates = []
    for line in text.split("\f")[0].splitlines()[:8]:
        line = clean(line)
        if not line or re.search(
            r"(?i)arxiv|https?://|doi|copyright|proceedings|conference|journal|@|^\d|abstract",
            line,
        ):
            if candidates:
                break
            continue
        if len(line.split()) < 2 or re.search(r"[,\d*†‡]", line):
            break
        candidate = clean((candidates[-1] + " " if candidates else "") + line)
        if len(candidate) > 300:
            break
        candidates.append(candidate)
        if len(candidates) == 3:
            break
    return candidates


def front_title(text):
    return next((title for title in front_titles(text) if len(title.split()) >= 4), "")


def metadata_fields(work):
    return {
        "title": work.title,
        "authors": work.authors,
        "year": work.year,
        "abstract": work.abstract,
        "doi": work.doi,
        "_source": work.source,
    }


def merge_metadata(paper, remote):
    """Fill missing bibliographic fields while preserving the reader's own state."""
    values = {
        key: value
        for key, value in remote.items()
        if key in {"title", "authors", "year", "abstract", "doi"}
        and value
        and (not getattr(paper, key) or (key == "title" and fallback_title(paper)))
    }
    return replace(paper, **values)


def save_discovered_metadata(library, papers, graph, cancelled):
    """Make verified Explore seed metadata available in Reading immediately."""
    originals = {paper.path: paper for paper in papers}
    updated = []
    for work in graph.nodes.values():
        if not work.source:
            continue
        for path in work.local_paths:
            original = originals.get(path)
            paper = library.get(path)
            if not original or not paper or cancelled.is_set():
                continue
            try:
                stamp = metadata_stamp(path)
                stat = Path(path).stat()
            except OSError:
                continue
            if (stat.st_size, stat.st_mtime_ns) != (original.size, original.mtime_ns) or (
                paper.size,
                paper.mtime_ns,
            ) != (original.size, original.mtime_ns):
                continue
            merged = merge_metadata(paper, metadata_fields(work))
            if merged == paper:
                continue
            merged = replace(
                merged,
                status="ready" if merged.abstract else merged.status,
                detail=" ".join(
                    filter(
                        None,
                        [
                            f"Missing details supplied by {work.source}.",
                            f"DOI: {merged.doi}" if merged.doi else "",
                        ],
                    )
                ),
            )
            try:
                unchanged = metadata_stamp(path) == stamp
            except OSError:
                continue
            if not cancelled.is_set() and unchanged:
                library.save_metadata(merged, stamp)
                updated.append(path)
    return updated


def lookup_metadata(paper, text, cancelled, library):
    """Use Explore's matching, providers, response cache and abstract normalization."""
    check_cancelled(cancelled)
    client = MetadataResolver(ReferenceStore(library), cancelled)
    try:
        item = client.resolve(paper, text=text)
        if not item:
            return {}
        return {
            **metadata_fields(parse_work(item)),
            "_incomplete": bool(client.provider_errors),
        }
    except Cancelled:
        check_cancelled(cancelled)
        raise
    finally:
        client.close()


def enrich_paper(library, path, cancelled, progress=lambda _message: None):
    paper = library.get(path)
    if not paper or not needs_enrichment(paper):
        return
    stamp = metadata_stamp(path)
    if not library.metadata_due(path, stamp):
        return
    if (Path(path).stat().st_size, Path(path).stat().st_mtime_ns) != (paper.size, paper.mtime_ns):
        return
    progress("Recovering paper details with local OCR…")
    sources = []
    for source in (
        "Abstract recovered with local OCR.",
        "Abstract recovered from PDF text.",
        "Missing details supplied by Crossref.",
    ):
        if source in paper.detail:
            sources.append(source)
    sources.extend(re.findall(r"Missing details supplied by [^.]+\.", paper.detail))
    retry_after = 86400
    try:
        prepared = prepare_text(library, path, "", cancelled, progress, max_pages=3)
    except (ChatError, OSError, RuntimeError):
        check_cancelled(cancelled)
        log.info("Local metadata text recovery unavailable for %s", path, exc_info=True)
        prepared = PaperText([])
        sources.append("Local text recovery unavailable.")
        retry_after = 900
    text = "\f".join(prepared.pages)
    original_abstract = paper.abstract
    abstract = paper.abstract or extract_abstract("\n".join(prepared.pages))
    local_title = front_title(prepared.pages[0]) if prepared.pages and fallback_title(paper) else ""
    paper = replace(
        paper,
        abstract=abstract,
        status="ready"
        if abstract
        else (("no_abstract" if text.strip() else "scanned") if prepared.pages else paper.status),
    )
    if abstract and not original_abstract:
        sources.append(
            "Abstract recovered with local OCR."
            if prepared.ocr_pages
            else "Abstract recovered from PDF text."
        )
    progress("Looking up missing paper details…")
    remote = {}
    try:
        remote = lookup_metadata(paper, text, cancelled, library)
        merged = merge_metadata(paper, remote)
        if merged != paper:
            paper = merged
            sources.append(f"Missing details supplied by {remote.get('_source', 'Crossref')}.")
        if remote.get("_incomplete"):
            retry_after = 900
            sources.append("Some metadata sources are unavailable; refresh to retry later.")
    except (DiscoveryError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        log.info("Metadata lookup unavailable for %s", path, exc_info=True)
        retry_after = 900
        sources.append("Online metadata lookup unavailable; refresh to retry later.")
    check_cancelled(cancelled)
    if metadata_stamp(path) != stamp:
        return
    if fallback_title(paper) and not remote.get("title", ""):
        if local_title:
            paper = replace(paper, title=local_title)
        if local_title or "Title recovered from front-page text." in paper.detail:
            sources.append("Title recovered from front-page text.")
    if paper.abstract:
        paper = replace(paper, status="ready")
    else:
        sources.append("No abstract found in front-page text or a confident online match.")
    if paper.doi:
        sources.append(f"DOI: {paper.doi}")
    paper = replace(paper, detail=" ".join(dict.fromkeys(sources)) or paper.detail)
    library.save_metadata(paper, stamp, retry_after)


class EnrichmentSignals(QObject):
    progress = Signal(str, str)
    updated = Signal(str)
    finished = Signal()


class EnrichmentWorker(QRunnable):
    def __init__(self, library, paths):
        super().__init__()
        self.library = library
        self.paths = paths
        self.cancelled = Event()
        self.signals = EnrichmentSignals()

    def run(self):
        try:
            for path in self.paths:
                if self.cancelled.is_set():
                    break
                try:
                    enrich_paper(
                        self.library,
                        path,
                        self.cancelled,
                        lambda message, path=path: self.signals.progress.emit(path, message),
                    )
                    if not self.cancelled.is_set():
                        self.signals.updated.emit(path)
                except Exception:
                    if not self.cancelled.is_set():
                        log.exception("Could not enrich paper %s", path)
        finally:
            self.signals.finished.emit()

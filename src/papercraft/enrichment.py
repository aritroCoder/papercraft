"""Background front-matter recovery and conservative Crossref metadata matching."""

import logging
import re
from dataclasses import replace
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
from threading import Event
from urllib.parse import quote

import httpx
from PySide6.QtCore import QObject, QRunnable, Signal

from papercraft import __version__
from papercraft.ai import ChatError
from papercraft.indexing import clean, extract_abstract
from papercraft.ocr import PaperText, check_cancelled, fingerprint, prepare_text

log = logging.getLogger(__name__)
DOI = re.compile(r"\b10\.\d{4,9}/[^\s<>\"]+", re.I)


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in {"p", "jats:p", "title", "jats:title"}:
            self.parts.append(" ")


def plain_text(value):
    parser = PlainText()
    parser.feed(value or "")
    return clean("".join(parser.parts))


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


def matching_title(local, remote):
    local, remote = title_key(local), title_key(remote)
    if len(local.split()) < 3:
        return local == remote and len(local) >= 12
    return SequenceMatcher(None, local, remote).ratio() >= 0.94


def lookup_metadata(paper, text, cancelled):
    """Send only an identifier or title, never PDF contents, to Crossref."""
    check_cancelled(cancelled)
    # A DOI in the references is not evidence of the identity of this paper.
    first_page = re.split(r"(?im)^\s*(?:\d+\.?\s+)?references\b", text.split("\f")[0])[0]
    dois = {m.rstrip(".,;)") for m in DOI.findall(first_page)}
    doi = paper.doi or (next(iter(dois)) if len(dois) == 1 else "")
    trusted_title = "" if fallback_title(paper) else paper.title
    titles = [trusted_title] if trusted_title else front_titles(text)
    query_title = titles[-1] if titles else ""
    if not doi and len(title_key(query_title).split()) < 3:
        return {}
    headers = {
        "User-Agent": f"Papercraft/{__version__} (https://github.com/aritroCoder/papercraft)"
    }
    with httpx.Client(timeout=8, headers=headers, follow_redirects=True) as client:
        work = None
        if doi:
            response = client.get("https://api.crossref.org/works/" + quote(doi, safe=""))
            check_cancelled(cancelled)
            if response.status_code != 404:
                response.raise_for_status()
                candidate = response.json()["message"]
                title = plain_text(" ".join(candidate.get("title", [])))
                if candidate.get("DOI", "").casefold() == doi.casefold() and (
                    not titles or any(matching_title(local, title) for local in titles)
                ):
                    work = candidate
        if work is None and len(title_key(query_title).split()) >= 3:
            response = client.get(
                "https://api.crossref.org/works", params={"query.title": query_title, "rows": 3}
            )
            check_cancelled(cancelled)
            response.raise_for_status()
            matches = {
                item["DOI"].casefold(): item
                for item in response.json()["message"].get("items", [])
                if item.get("DOI")
                and any(
                    matching_title(local, plain_text(" ".join(item.get("title", []))))
                    for local in titles
                )
            }
            if len(matches) == 1:
                work = next(iter(matches.values()))
        if work is None:
            return {}
    year = ""
    for field in ("published-print", "published-online", "published", "issued"):
        parts = work.get(field, {}).get("date-parts", [])
        if parts and parts[0] and re.fullmatch(r"(?:19|20)\d{2}", str(parts[0][0])):
            year = str(parts[0][0])
            break
    authors = "; ".join(
        clean(
            author.get("name")
            or " ".join(filter(None, [author.get("given"), author.get("family")]))
        )
        for author in work.get("author", [])
    )
    abstract = plain_text(work.get("abstract", ""))
    abstract = re.sub(r"(?i)^abstract\b[\s:—–-]*", "", abstract)
    return {
        "title": plain_text(" ".join(work.get("title", [])))[:300],
        "authors": authors[:1000],
        "year": year,
        "abstract": abstract[:6000] if len(abstract) >= 40 else "",
        "doi": work.get("DOI", ""),
    }


def enrich_paper(library, path, cancelled, progress=lambda _message: None):
    paper = library.get(path)
    if not paper or not needs_enrichment(paper):
        return
    stamp = fingerprint(path)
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
        remote = lookup_metadata(paper, text, cancelled)
        values = {
            key: value
            for key, value in remote.items()
            if value and (not getattr(paper, key) or (key == "title" and fallback_title(paper)))
        }
        if values:
            paper = replace(paper, **values)
            sources.append("Missing details supplied by Crossref.")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        log.info("Metadata lookup unavailable for %s", path, exc_info=True)
        retry_after = 900
        sources.append("Online metadata lookup unavailable; refresh to retry later.")
    check_cancelled(cancelled)
    if fingerprint(path) != stamp:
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

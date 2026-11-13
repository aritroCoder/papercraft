"""Conservative PDF metadata extraction and cancellable, incremental indexing."""

import logging
import os
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from pypdf import PdfReader
from pypdf.errors import DependencyError
from PySide6.QtCore import QObject, QRunnable, Signal

from papercraft.library import Library, Paper

log = logging.getLogger(__name__)


def clean(value: str) -> str:
    value = unicodedata.normalize("NFKC", value.replace("\x00", ""))
    return re.sub(r"\s+", " ", value).strip()


def extract_abstract(text: str) -> str:
    # Covers standalone headings, IEEE's Abstract—, and structured abstracts.
    start = re.search(r"(?im)^\s*(?:\d+[.\s]+)?abstract\b[\s:—–-]*", text)
    if not start:
        return ""
    body = text[start.end() :]
    end = re.search(
        r"(?im)^\s*(?:(?:\d+(?:\.\d+)*\.?|[IVX]+\.?)\s+)?"
        r"(?:introduction|background and motivation|related work|keywords?|index terms)\b"
        r"|^\s*[∗*†‡]\s*\w|^\s*arXiv:",
        body,
    )
    if end:
        body = body[: end.start()]
    else:
        # Without a closing heading, use the first paragraph. Never consume a whole paper.
        body = re.split(r"\n\s*\n", body.strip(), maxsplit=1)[0]
    body = re.sub(r"(?<=\w)-\s*\n(?=\w)", "", body)
    body = clean(body)
    if len(body) < 40:
        return ""
    return body[:6000].rsplit(" ", 1)[0] + "…" if len(body) > 6000 else body


def extract_title(metadata_title: str, candidates: list[tuple[float, str]], path: Path) -> str:
    title = clean(metadata_title)
    generic = re.search(
        r"(?i)^(?:untitled|document|microsoft word|latex|template|arxiv|full[- ]?text)"
        r"|\.(?:docx?|tex|pdf)$",
        title,
    )
    if 8 <= len(title) <= 300 and not generic:
        return title
    # Research PDFs frequently omit document metadata. Use the largest horizontal
    # text before the abstract, excluding margin stamps and publisher notices.
    candidates = [
        (size, part)
        for size, part in candidates
        if part.strip()
        and not re.search(r"(?i)arxiv|https?://|doi:|@|copyright|permission|proceedings", part)
    ]
    if candidates:
        largest = max(size for size, _ in candidates)
        if largest >= 12:
            inferred = clean(" ".join(part for size, part in candidates if size >= largest - 0.5))
            if 8 <= len(inferred) <= 300:
                return inferred
    # Avoid guessing from arbitrary body text if neither method found a title.
    return re.sub(r"[_]+", " ", path.stem).strip() or path.name


def extract_paper(path: Path) -> Paper:
    stat = path.stat()
    base = dict(
        path=str(path),
        title=path.stem.replace("_", " "),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )
    try:
        reader = PdfReader(path, strict=False)
        if reader.is_encrypted:
            try:
                unlocked = reader.decrypt("")
            except DependencyError:
                # Qt PDF can still unlock AES PDFs without pypdf's optional crypto package.
                unlocked = False
            if not unlocked:
                return Paper(
                    **base,
                    status="locked",
                    detail="Password-protected PDF. Unlock it in the reader to read it.",
                )
        metadata = reader.metadata
        title = str(metadata.title or "") if metadata else ""
        authors = clean(str(metadata.author or "")) if metadata else ""
        if authors.lower() in {"anonymous", "unknown", "user", "author"}:
            authors = ""
        count = len(reader.pages)
        # Only the first three pages are needed for front matter. Avoid decompressing
        # very large content streams when a document is predominantly scanned images.
        texts = []
        title_candidates = []
        in_frontmatter = True

        def collect_title(text, cm, tm, font, size):
            nonlocal in_frontmatter
            if not in_frontmatter:
                return
            marker = re.search(r"(?im)^\s*abstract\b", text)
            if marker:
                in_frontmatter = False
                text = text[: marker.start()]
            if abs(cm[1]) < 0.01 and abs(cm[2]) < 0.01:
                title_candidates.append((size, text))

        for i, page in enumerate(reader.pages[: min(count, 3)]):
            content = page.get_contents()
            if content and len(content.get_data()) > 12_000_000:
                continue
            # Content-stream order keeps two-column abstracts together. Layout
            # extraction interleaves the abstract with the neighboring column.
            texts.append(page.extract_text(visitor_text=collect_title if i == 0 else None) or "")
        text = "\n".join(texts)
        abstract = extract_abstract(text)
        # The PDF creation date is not a publication date. Only label a year when
        # explicitly present in bibliographic metadata; otherwise omit it.
        year_match = (
            re.search(r"(?:19|20)\d{2}", str(metadata.get("/PublicationDate", "")))
            if metadata
            else None
        )
        status = "ready" if abstract else ("no_abstract" if text.strip() else "scanned")
        detail = {
            "ready": "Extracted from the PDF; layout may affect accuracy.",
            "no_abstract": (
                "No labeled abstract found in the first three pages. Open the paper to read it."
            ),
            "scanned": "No extractable text found. This may be a scanned PDF; OCR is not included.",
        }[status]
        base["title"] = extract_title(title, title_candidates, path)
        return Paper(
            **base,
            authors=authors[:1000],
            year=year_match[0] if year_match else "",
            pages=count,
            abstract=abstract,
            status=status,
            detail=detail,
        )
    except Exception as error:
        log.warning("Could not index %s: %s", path, error)
        return Paper(**base, status="error", detail=f"Could not read this PDF: {str(error)[:300]}")


@dataclass
class IndexResult:
    total: int = 0
    updated: int = 0
    errors: int = 0
    cancelled: bool = False


def index_folder(
    library: Library,
    folder: Path,
    cancel: Event | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    force: bool = False,
) -> IndexResult:
    root = str(folder.resolve())
    cancel = cancel or Event()
    if not folder.is_dir():
        raise FileNotFoundError(f"Folder is unavailable: {folder}")
    paths = []

    def walk_error(error):
        raise error  # Do not remove cached membership after an incomplete traversal.

    for directory, _, filenames in os.walk(folder, followlinks=False, onerror=walk_error):
        if cancel.is_set():
            return IndexResult(cancelled=True)
        for filename in filenames:
            candidate = Path(directory, filename)
            if candidate.suffix.lower() == ".pdf" and not candidate.is_symlink():
                paths.append(candidate.resolve())
    paths.sort()
    result = IndexResult(total=len(paths))
    seen = set()
    last_progress = 0.0
    for i, path in enumerate(paths):
        if cancel.is_set():
            result.cancelled = True
            return result
        seen.add(str(path))
        try:
            stat = path.stat()
            cached = library.get(str(path))
            if (
                not force
                and cached
                and cached.status != "error"
                and cached.size == stat.st_size
                and cached.mtime_ns == stat.st_mtime_ns
            ):
                library.attach(root, str(path))
            else:
                paper = extract_paper(path)
                library.upsert(root, paper)
                result.updated += 1
                result.errors += paper.status in {"error", "locked"}
        except OSError as error:
            result.errors += 1
            library.upsert(
                root, Paper(path=str(path), title=path.stem, status="error", detail=str(error))
            )
        now = time.monotonic()
        if progress and (now - last_progress >= 0.1 or i + 1 == len(paths)):
            progress(i + 1, len(paths), path.name)
            last_progress = now
    if cancel.is_set():
        result.cancelled = True
    else:
        library.reconcile(root, seen)
    return result


class IndexSignals(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)


class IndexWorker(QRunnable):
    def __init__(self, library: Library, folder: Path, force=False):
        super().__init__()
        self.signals = IndexSignals()
        self.cancel = Event()
        self.library = library
        self.folder = folder
        self.force = force

    def run(self):
        try:
            result = index_folder(
                self.library, self.folder, self.cancel, self.signals.progress.emit, self.force
            )
            self.signals.finished.emit(result)
        except Exception as error:
            log.exception("Folder indexing failed")
            self.signals.failed.emit(str(error))

"""Local DOI evidence and conservative bibliographic matching, independent of networking."""

import html
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

from pypdf import PdfReader

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s<>\"\u201c\u201d]+", re.I)


def words(value):
    value = unicodedata.normalize("NFKD", str(value)).casefold()
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"(?<=\w)-\s*\n(?=\w)", "", value)
    return re.findall(r"[^\W_]+", value)


def title_key(value):
    return "".join(words(value))


def extract_dois(text):
    """Retain balanced DOI suffix punctuation, removing citation delimiters."""
    text = re.sub(r"(10\.\d{4,9}/)\s*\n\s*", r"\1", str(text))
    result = []
    for match in DOI_PATTERN.finditer(text):
        doi = match[0].rstrip(".,;:")
        for close, opening in [("}", "{"), ("]", "["), (")", "(")]:
            while doi.endswith(close) and doi.count(close) > doi.count(opening):
                doi = doi[:-1]
        doi = doi.rstrip(".,;:").casefold()
        if len(doi) <= 500 and doi not in result:
            result.append(doi)
    return result


def arxiv_dois(text):
    # These are candidates only; the registry must confirm the identifier and paper.
    ids = re.findall(
        r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)"
        r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?",
        str(text),
        re.I,
    )
    return list(dict.fromkeys("10.48550/arxiv." + value.casefold() for value in ids))


def arxiv_id(value):
    """The versionless arXiv identifier in an arXiv DOI, arXiv/alphaXiv URL or typed ID."""
    value = re.sub(
        r"^(?:https?://)?(?:www\.)?(?:alphaxiv|arxiv)\.org/(?:abs|pdf)/|^10\.48550/arxiv\.|^arxiv\s*:\s*",
        "",
        str(value or "").strip(),
        flags=re.I,
    )
    match = re.fullmatch(
        r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?/?", value, re.I
    )
    return match[1] if match else ""


def arxiv_stamp(text):
    """The unique arXiv margin stamp (e.g. 'arXiv:1706.03762v7 [cs.CL]') in front matter."""
    stamps = re.findall(
        r"arxiv\s*:\s*(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?"
        r"\s*\[[a-z-]+(?:\.[a-z-]+)?\]",
        str(text or ""),
        re.I,
    )
    unique = list(dict.fromkeys(value.casefold() for value in stamps))
    return unique[0] if len(unique) == 1 else ""


@dataclass
class PdfEvidence:
    identifiers: list[str] = field(default_factory=list)
    explicit: set[str] = field(default_factory=set)
    frontmatter: str = ""
    needs_ocr: bool = False


def pdf_evidence(path: str, cancel: Event) -> PdfEvidence:
    """Inspect metadata/XMP and at most two text pages. No OCR, uploads, or bibliography scan."""
    evidence = PdfEvidence()

    def add(value, explicit=False):
        for doi in [*extract_dois(value), *arxiv_dois(value)]:
            if doi not in evidence.identifiers:
                evidence.identifiers.append(doi)
            if explicit:
                evidence.explicit.add(doi)

    if cancel.is_set():
        return evidence
    try:
        file = Path(path)
        if file.stat().st_size > 64 * 1024 * 1024:
            return evidence
        with file.open("rb") as stream:
            reader = PdfReader(stream, strict=False)
            if reader.is_encrypted and not reader.decrypt(""):
                return evidence
            for key, value in (reader.metadata or {}).items():
                key = str(key).casefold().lstrip("/")
                if key in {"doi", "prism:doi", "dc:identifier", "identifier"}:
                    add(value, explicit=True)
                elif key in {"subject", "keywords"}:
                    add(value)
            metadata = reader.trailer["/Root"].get("/Metadata")
            if metadata:
                try:
                    raw = metadata.get_object().get_data()
                    if len(raw) <= 1_000_000:
                        xml = ElementTree.fromstring(raw)
                        for element in xml.iter():
                            if element.tag.rsplit("}", 1)[-1].casefold() in {"doi", "identifier"}:
                                add(" ".join(element.itertext()), explicit=True)
                except (ValueError, ElementTree.ParseError, AttributeError):
                    pass
            for index, page in enumerate(reader.pages[:2]):
                if cancel.is_set():
                    break
                contents = page.get_contents()
                if contents and len(contents.get_data()) > 12_000_000:
                    continue
                text = (page.extract_text() or "")[:20000]
                # Even short papers can begin their bibliography on page one or two.
                text = re.split(r"(?im)^\s*(?:\d+[.\s]+)?(?:references|bibliography)\s*$", text)[0]
                if index == 0:
                    evidence.needs_ocr = sum(c.isalnum() for c in text) < 80
                    evidence.frontmatter = re.split(
                        r"(?im)^\s*(?:abstract|(?:1\.?\s+)?introduction)\b",
                        text,
                    )[0][:8000]
                add(text)
    except Exception:
        # Damaged, unavailable or locked PDFs can still be resolved by library metadata.
        pass
    evidence.identifiers = list(
        dict.fromkeys(
            [d for d in evidence.identifiers if d in evidence.explicit] + evidence.identifiers
        )
    )[:6]
    return evidence


def candidate_titles(item):
    titles = item.get("title") or []
    subtitles = item.get("subtitle") or []
    values = [html.unescape(re.sub(r"<[^>]+>", " ", str(t))) for t in titles]
    if values and subtitles:
        values.append(values[0] + " " + str(subtitles[0]))
    return values


def years(item):
    result = set()
    for date_field in ("published", "published-online", "published-print", "issued"):
        for date in (item.get(date_field) or {}).get("date-parts") or []:
            if date:
                result.add(str(date[0]))
    return result


def author_agrees(item, author_text):
    tokens = set(words(author_text))
    for author in item.get("author") or []:
        surname = set(words(author.get("family") or author.get("name", "")))
        if surname and any(len(word) > 2 for word in surname) and surname <= tokens:
            return True
        # OCR commonly removes the space between a full given name and surname.
        name = author.get("name") or " ".join(
            filter(None, [author.get("given"), author.get("family")])
        )
        name_parts = words(name)
        joined = "".join(name_parts)
        if len(name_parts) >= 2 and len(joined) >= 6 and joined in tokens:
            return True
    return False


def bibliographic_match(item, title="", authors="", year="", citation=""):
    """An eligible match, not a provider's uncalibrated relevance score.

    Exact titles remain sufficient without authors. Small title differences need author
    agreement. Free-form references need the full candidate title, author and year.
    Callers accept a match only when exactly one DOI passes these checks.
    """
    candidate_years = years(item)
    author_match = author_agrees(item, authors or citation)
    if year and candidate_years and str(year) not in candidate_years:
        # Preprints and their final publication often differ by a year.
        if (
            not author_match
            or not str(year).isdigit()
            or not any(
                value.isdigit() and abs(int(value) - int(year)) <= 1 for value in candidate_years
            )
        ):
            return False
    if authors and item.get("author") and not author_match:
        return False
    for candidate in candidate_titles(item):
        key = title_key(candidate)
        if len(key) < 10:
            continue
        if title:
            target = title_key(title)
            if key == target:
                return True
            a, b = set(words(candidate)), set(words(title))
            # Near-identical negated or numbered titles can denote different works.
            sensitive = {"not", "no", "without", "with"}
            if (a & sensitive) != (b & sensitive):
                continue
            if {w for w in a if w.isdigit()} != {w for w in b if w.isdigit()}:
                continue
            if (
                author_match
                and min(len(a), len(b)) >= 4
                and SequenceMatcher(None, key, target, autojunk=False).ratio() >= 0.94
                and len(a & b) / max(len(a), len(b)) >= 0.8
            ):
                return True
        elif citation:
            if (
                len(key) >= 20
                and len(words(candidate)) >= 4
                and key in title_key(citation)
                and author_match
                and bool(candidate_years.intersection(set(words(citation))))
            ):
                return True
    return False


def corroborates_pdf(item, paper_title, evidence, doi):
    """Never select an arbitrary DOI mentioned in the paper's related work."""
    for candidate in candidate_titles(item):
        key = title_key(candidate)
        if len(key) >= 10 and key == title_key(paper_title):
            return True
        if len(key) >= 20 and len(words(candidate)) >= 4 and key in title_key(evidence.frontmatter):
            return True
    # A single explicitly declared document identifier also handles filename-only titles.
    generic = len(words(paper_title)) < 3 or re.search(
        r"(?i)^(?:untitled|document|microsoft word|arxiv|download)|\.pdf$",
        paper_title,
    )
    return bool(generic and evidence.explicit == {doi})


def frontmatter_text(text):
    return re.split(
        r"(?im)^\s*(?:abstract|(?:1\.?\s+)?introduction|references|bibliography)\b", text
    )[0][:8000]


def frontmatter_queries(text):
    """Bounded search hints only; candidate identity must still agree with the front matter."""
    lines = [
        line.strip()
        for line in text.splitlines()[:16]
        if len(words(line)) >= 2
        and not re.search(r"(?i)https?://|doi:|arxiv:|@|copyright|proceedings|journal of", line)
    ]
    return list(dict.fromkeys(" ".join(lines[:count])[:300] for count in (1, 2, 3) if lines))


def frontmatter_match(item, text, year=""):
    # Require author evidence for OCR/front-matter hints, never just a search ranking.
    if not author_agrees(item, text):
        return False
    if year and years(item) and str(year) not in years(item):
        return False
    hints = frontmatter_queries(text)
    for candidate in candidate_titles(item):
        if len(words(candidate)) >= 4 and any(
            title_key(candidate) in title_key(hint) for hint in hints
        ):
            return True
    return any(bibliographic_match(item, query, text, year) for query in frontmatter_queries(text))

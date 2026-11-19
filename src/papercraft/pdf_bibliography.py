"""Extract citation text from a PDF's back matter without requiring the network."""

import re
from contextlib import suppress
from pathlib import Path

from pypdf import PdfReader

from papercraft.doi_matching import arxiv_dois, extract_dois

HEADING = re.compile(r"(?im)^[ \t]*(?:\d+\.?[ \t]+)?(?:references|bibliography|works cited)[ \t]*$")
END = re.compile(
    r"(?im)^[ \t]*(?:appendix|supplementary (?:material|information)|acknowledg(?:e)?ments)"
    r"(?:[ \t]+[A-Z0-9]+)?[ \t]*$"
)
NUMBER = re.compile(r"(?m)^[ \t]*(?:\[(\d{1,4})\]|(\d{1,4})[.)])\s+")
QUOTED_TITLE = re.compile(r'(?:^|[ ,.;])(?:"([^"]{8,})"|“([^”]{8,})”)')
YEAR = re.compile(r"\b(?:18|19|20)\d{2}(?=[a-z]?\b)", re.I)
AUTHOR_YEAR = re.compile(
    r"(?m)^(?=[^\n]{0,180}\b(?:18|19|20)\d{2}\b)[^\W\d_][^\n]{0,80}?"
    r"(?:,\s*[^\W\d_][^\n]{0,65}?|\s+et al\.?)\s*[,.( ]+"
    r"(?:18|19|20)\d{2}\b"
)


def bibliography_entries(text):
    headings = list(HEADING.finditer(text))
    if not headings:
        return []
    body = END.split(text[headings[-1].end() :], maxsplit=1)[0]
    markers = list(NUMBER.finditer(body))
    numbered = bool(markers and int(markers[0][1] or markers[0][2]) == 1)
    if numbered:
        sequential = []
        for marker in markers:
            if int(marker[1] or marker[2]) != len(sequential) + 1:
                break
            sequential.append(marker)
        entries = [
            body[
                marker.end() : sequential[i + 1].start()
                if i + 1 < len(sequential)
                else (
                    markers[len(sequential)].start()
                    if len(markers) > len(sequential)
                    else len(body)
                )
            ]
            for i, marker in enumerate(sequential)
        ]
    else:
        markers = list(AUTHOR_YEAR.finditer(body))
        entries = [
            body[marker.start() : markers[i + 1].start() if i + 1 < len(markers) else len(body)]
            for i, marker in enumerate(markers)
        ]
        if not entries:
            entries = re.split(r"\n[ \t]*\n", body.strip())

    result = []
    for entry in entries:
        text = " ".join(entry.split())[:1800]
        dois = list(dict.fromkeys([*extract_dois(text), *arxiv_dois(text)]))
        year = YEAR.search(text)
        if len(text.split()) < 4 or (not numbered and not year and not dois) or len(entry) > 4000:
            continue
        reference = {"unstructured": text, "_pdf": True}
        if quoted := QUOTED_TITLE.search(text):
            reference["article-title"] = (quoted[1] or quoted[2]).strip()
        if len(dois) == 1:
            reference["DOI"] = dois[0]
        if year:
            reference["year"] = year[0]
        result.append(reference)
    return result


def read_bibliography(path, stopped):
    """Read backwards until the bibliography heading, within a bounded page window."""
    chunks = []
    with suppress(Exception):
        file = Path(path)
        if file.stat().st_size > 64 * 1024 * 1024 or stopped():
            return []
        with file.open("rb") as stream:
            reader = PdfReader(stream, strict=False)
            if reader.is_encrypted and not reader.decrypt(""):
                return []
            count = len(reader.pages)
            for index in range(count - 1, max(-1, count - 65), -1):
                if stopped():
                    return []
                page = reader.pages[index]
                contents = page.get_contents()
                if contents and len(contents.get_data()) > 8_000_000:
                    continue
                text = (page.extract_text() or "")[:26000]
                chunks.append(text)
                if HEADING.search(text):
                    return bibliography_entries("\n".join(reversed(chunks)))
    return []

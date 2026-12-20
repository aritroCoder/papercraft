"""Turn ranked alphaXiv discovery text into the same records used by Explore."""

import re
from dataclasses import replace

from papercraft.doi_matching import arxiv_id
from papercraft.metadata_providers import arxiv_works
from papercraft.references import DiscoveryError, ReferencePaper, parse_work

HANDLE = re.compile(r"\[ID=([^\]\n]+)\]", re.I)
LINK = re.compile(r"https://(?:www\.)?(?:alphaxiv|arxiv)\.org/(?:abs|pdf|overview)/([\w./-]+)")
DATE = re.compile(r"\b((?:19|20)\d\d)-\d\d-\d\d\b")


def candidates(text):
    """Handles can be opaque. Prefer the linked ID, never use a returned URL directly."""
    matches = list(HANDLE.finditer(text))
    seen = set()
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = text[match.end() : end].strip()
        link = LINK.search(block)
        identifier = (arxiv_id(link[1].rstrip(".")) if link else "") or arxiv_id(match[1])
        if not identifier or identifier.lower() in seen:
            continue
        seen.add(identifier.lower())
        heading = block[: link.start()] if link else block
        heading = re.split(r"https?://", heading, maxsplit=1)[0]
        title = heading.strip(" \t\r\n*#[]()<>:—–-").split("\n")[0].strip("* ")
        date = DATE.search(block)
        abstract = re.split(r"(?i)\babstract(?: preview)?\b[*: \t\n—-]*", block, maxsplit=1)
        preview = abstract[1] if len(abstract) > 1 else ""
        preview = re.sub(r"\n\s*(?:#+\s*)?\d+[.)]\s*$", "", preview).strip()
        doi = "10.48550/arxiv." + identifier.lower()
        yield ReferencePaper(
            id="doi:" + doi,
            title=title[:1000] or "arXiv:" + identifier,
            year=date[1] if date else "",
            abstract=preview[:4000],
            doi=doi,
            source="alphaXiv",
            venue="arXiv",
            preview_url="https://arxiv.org/pdf/" + identifier,
            landing_url="https://arxiv.org/abs/" + identifier,
        )
        if len(seen) >= 30:
            break


def recommendations(text, resolver):
    papers = list(candidates(text))
    if not papers:
        if not HANDLE.search(text) and re.search(
            r"(?i)\bno (?:[\w-]+ ){0,4}(?:papers|matches|results|candidates)\b", text
        ):
            return []
        raise DiscoveryError("Could not identify arXiv papers in alphaXiv’s response.")
    # One cached batch fills in authors, canonical titles and complete abstracts.
    # An arXiv outage should never discard an already billed discovery.
    ids = [arxiv_id(p.landing_url) for p in papers]
    result = resolver.optional_request(
        "/api/query", {"id_list": ",".join(ids), "max_results": len(ids)}, provider="arxiv"
    )
    records = {}
    if result and result.get("_xml"):
        for item in arxiv_works(result["_xml"]):
            record = parse_work(item)
            records[record.doi] = replace(record, venue=record.venue or "arXiv")
    return [records.get(p.doi, p) for p in papers]

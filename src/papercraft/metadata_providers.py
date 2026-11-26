"""Credential-free scholarly adapters using the resolver's common work schema.

The reference field describes outgoing citations. API contracts are linked in README.md.
"""

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

PROVIDERS = {
    "crossref": ("https://api.crossref.org", "Crossref", 1.0, 1),
    "datacite": ("https://api.datacite.org", "DataCite", 1.0, 4),
    "openalex": ("https://api.openalex.org", "OpenAlex", 0.15, 4),
    "semantic_scholar": ("https://api.semanticscholar.org", "Semantic Scholar", 1.0, 2),
    "europe_pmc": ("https://www.ebi.ac.uk/europepmc/webservices/rest", "Europe PMC", 0.25, 4),
    "arxiv": ("https://export.arxiv.org", "arXiv", 3.0, 1),
    "pubmed": ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils", "PubMed", 0.34, 1),
    "dblp": ("https://dblp.org", "DBLP", 1.0, 1),
}
EXTRA_PROVIDERS = tuple(PROVIDERS)[3:]
SEMANTIC_FIELDS = (
    "title,authors,year,abstract,externalIds,venue,openAccessPdf,url,"
    "references.title,references.externalIds,references.authors,references.year"
)


def semantic_id(value):
    value = str(value or "").lower()
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else ""


def europe_pmc_id(source, identity):
    source, identity = str(source or ""), str(identity or "")
    if re.fullmatch(r"[A-Z]+", source) and re.fullmatch(r"[A-Za-z0-9]+", identity):
        return f"{source}/{identity}"
    return ""


def pubmed_id(value):
    identity = str(value or "").rstrip("/").rsplit("/", 1)[-1]
    return europe_pmc_id("MED", identity) if identity.isdigit() else ""


def doi_value(value):
    value = re.sub(
        r"^https?://(?:dx\.)?doi.org/|^doi:\s*", "", str(value or "").strip(), flags=re.I
    )
    return value.casefold() if re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", value, re.I) else ""


def work(doi, title, authors, year, source, *, allow_missing_doi=False, **fields):
    doi = doi_value(doi)
    if not title or not (doi or allow_missing_doi):
        return None
    return {
        "DOI": doi,
        "title": [title],
        "author": [
            {"name": a, "family": a.split()[-1], "given": " ".join(a.split()[:-1])}
            for a in authors
            if a and a.split()
        ],
        "published": {"date-parts": [[year]] if year else []},
        "_registry": source,
        **fields,
    }


def semantic_work(record, *, allow_missing_doi=False):
    ids = record.get("externalIds") or {}
    identifier = semantic_id(record.get("paperId"))
    europe_id = pubmed_id(ids.get("PubMed"))
    doi = ids.get("DOI") or ("10.48550/arxiv." + ids["ArXiv"] if ids.get("ArXiv") else "")
    references = []
    for ref in record.get("references") or []:
        external = ref.get("externalIds") or {}
        cited = doi_value(external.get("DOI"))
        if cited:
            references.append({"DOI": cited})
        elif ref.get("title"):
            references.append(
                {
                    "article-title": ref["title"],
                    "author": "; ".join(a.get("name", "") for a in ref.get("authors") or []),
                    "year": str(ref.get("year") or ""),
                }
            )
    return work(
        doi,
        record.get("title"),
        [a.get("name", "") for a in record.get("authors") or []],
        record.get("year"),
        "Semantic Scholar",
        allow_missing_doi=allow_missing_doi and bool(identifier or europe_id),
        abstract=record.get("abstract") or "",
        reference=references,
        **{
            "container-title": [record.get("venue") or ""],
            "_preview_url": (record.get("openAccessPdf") or {}).get("url") or "",
            "_landing_url": record.get("url")
            or (f"https://www.semanticscholar.org/paper/{identifier}" if identifier else ""),
            "_semantic_id": identifier,
            "_europe_pmc_id": europe_id,
        },
    )


def europe_work(record, *, allow_missing_doi=False):
    journal = record.get("journalInfo") or {}
    identifier = europe_pmc_id(record.get("source"), record.get("id"))
    return work(
        record.get("doi"),
        record.get("title"),
        [a.get("fullName", "") for a in (record.get("authorList") or {}).get("author", [])]
        or [a.strip() for a in (record.get("authorString") or "").split(",")],
        record.get("pubYear"),
        "Europe PMC",
        allow_missing_doi=allow_missing_doi and bool(identifier),
        abstract=record.get("abstractText") or "",
        **{
            "container-title": [
                (journal.get("journal") or {}).get("title")
                or record.get("journalTitle")
                or record.get("journalAbbreviation")
                or ""
            ],
            "_europe_pmc_id": identifier,
            "_landing_url": f"https://europepmc.org/article/{identifier}" if identifier else "",
        },
    )


def dblp_work(record):
    authors = (record.get("authors") or {}).get("author") or []
    if not isinstance(authors, list):
        authors = [authors]
    links = record.get("ee") or []
    if not isinstance(links, list):
        links = [links]
    doi = record.get("doi") or next((doi_value(v) for v in links if doi_value(v)), "")
    return work(
        doi,
        record.get("title"),
        [a.get("text", "") if isinstance(a, dict) else a for a in authors],
        record.get("year"),
        "DBLP",
        **{
            "container-title": [record.get("venue") or ""],
            "volume": record.get("volume"),
            "page": record.get("pages"),
            "_landing_url": record.get("url") or "",
        },
    )


def xml_text(element):
    return "" if element is None else " ".join("".join(element.itertext()).split())


def arxiv_works(text):
    root = ET.fromstring(text)
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    results = []
    for entry in root.findall("a:entry", ns):
        identifier = entry.findtext("a:id", "", ns).split("/abs/")[-1]
        identifier = re.sub(r"v\d+$", "", identifier)
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})", identifier):
            continue
        item = work(
            "10.48550/arxiv." + identifier,
            xml_text(entry.find("a:title", ns)),
            [xml_text(a) for a in entry.findall("a:author/a:name", ns)],
            entry.findtext("a:published", "", ns)[:4],
            "arXiv",
            abstract=xml_text(entry.find("a:summary", ns)),
            **{
                "container-title": [entry.findtext("x:journal_ref", "", ns)],
                "_preview_url": "https://arxiv.org/pdf/" + identifier,
                "_landing_url": "https://arxiv.org/abs/" + identifier,
            },
        )
        if item:
            results.append(item)
    return results


def pubmed_works(text):
    root = ET.fromstring(text)
    results = []
    for article in root.findall(".//PubmedArticle"):
        ids = article.findall("PubmedData/ArticleIdList/ArticleId")
        doi = next((a.text for a in ids if a.get("IdType") == "doi"), "")
        data = article.find("MedlineCitation/Article")
        if data is None:
            continue
        authors = [
            " ".join(filter(None, [a.findtext("ForeName"), a.findtext("LastName")]))
            or a.findtext("CollectiveName", "")
            for a in data.findall("AuthorList/Author")
        ]
        date = data.find("Journal/JournalIssue/PubDate")
        year = xml_text(date)
        match = re.search(r"\b(?:19|20)\d{2}\b", year)
        refs = [
            {"DOI": doi_value(a.text)}
            for a in article.findall("PubmedData/ReferenceList//ArticleId")
            if a.get("IdType") == "doi" and doi_value(a.text)
        ]
        item = work(
            doi,
            xml_text(data.find("ArticleTitle")),
            authors,
            match[0] if match else "",
            "PubMed",
            abstract="\n\n".join(xml_text(a) for a in data.findall("Abstract/AbstractText")),
            reference=refs,
            **{"container-title": [data.findtext("Journal/Title", "")]},
        )
        if item:
            results.append(item)
    return results


def decode_payload(provider, response):
    if provider in {"arxiv", "pubmed"} and not response.headers.get("content-type", "").startswith(
        "application/json"
    ):
        # Validate XML before caching it. A malformed response must be retryable.
        ET.fromstring(response.text)
        return {"_xml": response.text}
    payload = response.json()
    if provider in {"crossref", "datacite"}:
        payload = payload["message" if provider == "crossref" else "data"]
    expected = (dict, list) if provider in {"datacite", "semantic_scholar"} else dict
    if not isinstance(payload, expected):
        raise ValueError("Invalid metadata response")
    return payload


def lookup(provider, request, *, doi="", query=""):
    """Return normalized candidates; request owns all HTTP, caching and admission."""
    if provider == "semantic_scholar":
        if doi:
            result = request(
                "/graph/v1/paper/" + quote("DOI:" + doi, safe=""),
                {"fields": SEMANTIC_FIELDS},
                provider=provider,
            )
            records = [result] if result else []
        else:
            result = request(
                "/graph/v1/paper/search",
                {
                    "query": query[:500],
                    "limit": 20,
                    "fields": SEMANTIC_FIELDS,
                },
                provider=provider,
            )
            records = (result or {}).get("data", [])
        return [item for record in records if (item := semantic_work(record))]
    if provider == "europe_pmc":
        result = request(
            "/search",
            {
                "query": 'DOI:"' + doi + '"' if doi else query[:500],
                "format": "json",
                "resultType": "core",
                "pageSize": 20,
            },
            provider=provider,
        )
        records = (result or {}).get("resultList", {}).get("result", [])
        items = []
        for record in records:
            item = europe_work(record)
            if item:
                if doi and item["DOI"] == doi and record.get("hasReferences") == "Y":
                    source, identity = record.get("source", ""), record.get("id", "")
                    if re.fullmatch(r"[A-Z]+", source) and re.fullmatch(r"[A-Za-z0-9]+", identity):
                        refs = request(
                            f"/{source}/{identity}/references",
                            {
                                "format": "json",
                                "pageSize": 1000,
                            },
                            provider=provider,
                        )
                        item["reference"] = [
                            {"DOI": doi_value(r.get("doi"))}
                            if doi_value(r.get("doi"))
                            else {
                                "article-title": r.get("title", ""),
                                "author": r.get("authorString", ""),
                                "year": r.get("pubYear", ""),
                            }
                            for r in (refs or {}).get("referenceList", {}).get("reference", [])
                        ]
                items.append(item)
        return items
    if provider == "dblp":
        result = request(
            "/search/publ/api",
            {"q": doi or query[:500], "format": "json", "h": 20},
            provider=provider,
        )
        hits = (result or {}).get("result", {}).get("hits", {}).get("hit", [])
        if isinstance(hits, dict):
            hits = [hits]
        return [item for hit in hits if (item := dblp_work(hit.get("info") or {}))]
    if provider == "arxiv":
        if doi and not doi.startswith("10.48550/arxiv."):
            return []
        params = (
            {"id_list": doi.removeprefix("10.48550/arxiv.")}
            if doi
            else {
                "search_query": "ti:" + " AND ti:".join(re.findall(r"\w+", query)[:30]),
                "max_results": 20,
            }
        )
        result = request("/api/query", params, provider=provider)
        return arxiv_works(result["_xml"]) if result else []
    if provider == "pubmed":
        result = request(
            "/esearch.fcgi",
            {
                "db": "pubmed",
                "term": doi + "[AID]" if doi else query[:500],
                "retmode": "json",
                "retmax": 20,
                "tool": "papercraft",
            },
            provider=provider,
        )
        identifiers = (result or {}).get("esearchresult", {}).get("idlist", [])
        identifiers = [str(i) for i in identifiers if str(i).isdigit()]
        if not identifiers:
            return []
        result = request(
            "/efetch.fcgi",
            {
                "db": "pubmed",
                "id": ",".join(identifiers),
                "retmode": "xml",
                "tool": "papercraft",
            },
            provider=provider,
        )
        return pubmed_works(result["_xml"]) if result else []
    raise ValueError("Unknown metadata provider: " + provider)

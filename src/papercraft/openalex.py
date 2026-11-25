"""Normalize OpenAlex metadata without treating related papers as cited references."""

import re

from papercraft.metadata_providers import pubmed_id


def work_id(value):
    value = str(value or "").removeprefix("https://openalex.org/")
    return value if re.fullmatch(r"W\d+", value) else ""


def abstract_text(index):
    positions = {}
    if not isinstance(index, dict):
        return ""
    for word, offsets in index.items():
        if not isinstance(offsets, list):
            continue
        for offset in offsets:
            if isinstance(offset, int) and 0 <= offset < 10000:
                positions[offset] = str(word)
    return " ".join(positions[key] for key in sorted(positions))[:20000]


def normalize_work(record):
    identity = work_id(record.get("id"))
    if not identity or not record.get("title"):
        return None
    doi = str(record.get("doi") or "").removeprefix("https://doi.org/").casefold()
    if not re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", doi):
        doi = ""
    authors = [
        {
            "name": a.get("author", {}).get("display_name", ""),
            "family": a.get("author", {}).get("display_name", "").split(" ")[-1],
            "given": " ".join(a.get("author", {}).get("display_name", "").split(" ")[:-1]),
        }
        for a in record.get("authorships") or []
    ]
    year = record.get("publication_year")
    biblio = record.get("biblio") or {}
    location = record.get("primary_location") or {}
    open_locations = [record.get("best_oa_location") or {}, *(record.get("locations") or [])]
    preview_url = next(
        (
            place["pdf_url"]
            for place in open_locations
            if place.get("is_oa") is True
            and place.get("pdf_url")
            and str(place["pdf_url"]).startswith(("https://", "http://"))
        ),
        "",
    )
    return {
        "DOI": doi,
        "title": [record["title"]],
        "author": authors,
        "published": {"date-parts": [[year]] if year else []},
        "abstract": abstract_text(record.get("abstract_inverted_index")),
        "reference": [
            {"_openalex_id": work_id(value)}
            for value in record.get("referenced_works") or []
            if work_id(value)
        ],
        "container-title": [(location.get("source") or {}).get("display_name", "")],
        "volume": biblio.get("volume"),
        "page": biblio.get("first_page"),
        "_openalex_id": identity,
        "_europe_pmc_id": pubmed_id((record.get("ids") or {}).get("pmid")),
        "_registry": "OpenAlex",
        "_preview_url": preview_url,
        "_landing_url": location.get("landing_page_url") or record.get("id", ""),
        # Do not infer a licensed downloadable PDF from an OA landing-page URL.
    }

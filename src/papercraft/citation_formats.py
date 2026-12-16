"""Citation text in BibTeX, LaTeX, Markdown, reference-list and DOI forms. No Qt."""

import re

FORMATS = ("BibTeX", "LaTeX", "Markdown", "References", "DOI")


def tex(text):
    escapes = {"\\": r"\textbackslash{}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(
        escapes.get(c, "\\" + c if c in "&%#_{}$" else c) for c in " ".join(text.split())
    )


def bibtex(paper, key):
    kind, venue_field = {
        "journal-article": ("article", "journal"),
        "proceedings-article": ("inproceedings", "booktitle"),
        "book-chapter": ("incollection", "booktitle"),
        "book": ("book", "series"),
        "monograph": ("book", "series"),
    }.get(paper.publication_type, ("misc", "howpublished"))
    pages = re.sub(r"(?<=\d)[–-](?=\d)", "--", paper.pages)
    authors = " and ".join(tex(a.strip()) for a in paper.authors.split(";") if a.strip())
    fields = {
        "title": "{" + tex(paper.title) + "}",
        "author": authors,
        "year": tex(paper.year),
        venue_field: tex(paper.venue),
        "publisher": tex(paper.publisher),
        "volume": tex(paper.volume),
        "number": tex(paper.issue),
        "pages": tex(pages),
        "doi": re.sub(r"[{}\\\s]", "", paper.doi),
        "url": re.sub(r"[{}\\\s]", "", paper.landing_url) if not paper.doi else "",
    }
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields.items() if v)
    return f"@{kind}{{{key},\n{body}\n}}"


def format_citations(store, ids, fmt):
    if not ids:
        return ""
    if fmt == "LaTeX":
        return r"\cite{" + ",".join(store.keys[i] for i in ids) + "}"
    if fmt == "Markdown":
        return "[" + "; ".join("@" + store.keys[i] for i in ids) + "]"
    papers = [store.sources[i] for i in ids]
    if fmt == "DOI":
        return "\n".join(p.doi for p in papers if p.doi)
    if fmt == "References":
        return "\n\n".join(
            ". ".join(
                filter(
                    None,
                    (
                        p.authors,
                        p.year,
                        p.title,
                        p.venue,
                        "https://doi.org/" + p.doi if p.doi else p.landing_url,
                    ),
                )
            )
            for p in papers
        )
    return "\n\n".join(bibtex(store.sources[i], store.keys[i]) for i in ids)

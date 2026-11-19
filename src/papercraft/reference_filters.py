"""Column-local presentation options; filtering never changes the citation graph."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ColumnOptions:
    sort: str = "incoming_desc"
    query: str = ""
    year_min: int = 0
    year_max: int = 0
    incoming_min: int = -1
    incoming_max: int = -1
    venue: str | None = None
    availability: str = "all"

    @property
    def filter_count(self):
        return sum(
            (
                bool(self.query.strip()),
                bool(self.year_min or self.year_max),
                self.incoming_min >= 0 or self.incoming_max >= 0,
                self.venue is not None,
                self.availability != "all",
            )
        )


def incoming_counts(graph):
    counts = dict.fromkeys(graph.nodes, 0)
    for source, target in graph.edges:
        if graph.levels[source] < graph.levels[target]:
            counts[target] += 1
    return counts


def publication_year(paper):
    return int(paper.year) if paper.year.isdecimal() and int(paper.year) > 0 else None


def matches_query(paper, query):
    return (
        query.strip().casefold()
        in " ".join(
            (
                paper.title,
                paper.authors,
                paper.year,
                paper.venue,
                paper.doi,
                paper.openalex_id,
                paper.citation,
            )
        ).casefold()
    )


def matches(paper, count, options):
    if not matches_query(paper, options.query):
        return False
    year = publication_year(paper)
    if options.year_min or options.year_max:
        if year is None:
            return False
        if options.year_min and year < options.year_min:
            return False
        if options.year_max and year > options.year_max:
            return False
    if options.incoming_min >= 0 and count < options.incoming_min:
        return False
    if options.incoming_max >= 0 and count > options.incoming_max:
        return False
    if options.venue is not None and paper.venue.casefold() != options.venue.casefold():
        return False
    if options.availability == "local" and not paper.local_paths:
        return False
    if options.availability == "reference" and paper.local_paths:
        return False
    return True


def ordered_papers(papers, counts, sort):
    field, direction = sort.rsplit("_", 1)
    # Preserve bibliography order for ties in the incoming count.
    papers = (
        list(papers)
        if field == "incoming"
        else sorted(papers, key=lambda paper: (paper.title.casefold(), paper.id))
    )

    def value(paper):
        if field == "incoming":
            return counts[paper.id]
        if field == "year":
            return publication_year(paper)
        return getattr(paper, field).casefold() or None

    known = [p for p in papers if value(p) is not None]
    unknown = [p for p in papers if value(p) is None]
    return sorted(known, key=value, reverse=direction == "desc") + unknown

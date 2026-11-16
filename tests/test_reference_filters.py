from dataclasses import replace

import pytest

from papercraft.reference_filters import ColumnOptions, incoming_counts, matches, ordered_papers
from papercraft.references import ReferenceGraph, ReferencePaper


@pytest.fixture
def papers():
    return [
        ReferencePaper("a", "Alpha", "Zoe", "2024", venue="NeurIPS"),
        ReferencePaper("b", "Beta", "Ada", "2020", venue="ICML", local_paths=("b.pdf",)),
        ReferencePaper("c", "Gamma"),
    ]


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("year_desc", ["a", "b", "c"]),
        ("year_asc", ["b", "a", "c"]),
        ("incoming_desc", ["b", "a", "c"]),
        ("incoming_asc", ["c", "a", "b"]),
        ("title_asc", ["a", "b", "c"]),
        ("title_desc", ["c", "b", "a"]),
        ("authors_asc", ["b", "a", "c"]),
        ("authors_desc", ["a", "b", "c"]),
        ("venue_asc", ["b", "a", "c"]),
        ("venue_desc", ["a", "b", "c"]),
    ],
)
def test_ordering_and_missing_metadata_last(papers, sort, expected):
    assert [p.id for p in ordered_papers(papers, {"a": 2, "b": 3, "c": 0}, sort)] == expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (ColumnOptions(year_min=2020, year_max=2024), ["a", "b"]),
        (ColumnOptions(year_min=2024), ["a"]),
        (ColumnOptions(year_max=2020), ["b"]),
        (ColumnOptions(incoming_min=0, incoming_max=0), ["c"]),
        (ColumnOptions(incoming_min=2, incoming_max=3), ["a", "b"]),
        (ColumnOptions(venue="neurips"), ["a"]),
        (ColumnOptions(venue=""), ["c"]),
        (ColumnOptions(availability="local"), ["b"]),
        (ColumnOptions(availability="reference"), ["a", "c"]),
        (ColumnOptions(query="  ADA "), ["b"]),
        (ColumnOptions(query="ICML"), ["b"]),
        (ColumnOptions(year_min=2025, year_max=2020), []),
        (ColumnOptions(query="Alpha", year_min=2024, incoming_min=3), []),
        (ColumnOptions(query="Alpha", year_min=2024, incoming_min=2, venue="NeurIPS"), ["a"]),
    ],
)
def test_filters_combine_and_use_inclusive_ranges(papers, options, expected):
    counts = {"a": 2, "b": 3, "c": 0}
    assert [p.id for p in papers if matches(p, counts[p.id], options)] == expected


def test_counts_only_include_earlier_levels_and_are_independent_of_display_order(papers):
    graph = ReferenceGraph(
        nodes={p.id: p for p in papers},
        levels={"a": 0, "b": 1, "c": 1},
        edges={("a", "b"), ("a", "c"), ("b", "c"), ("c", "a"), ("b", "b")},
    )
    assert incoming_counts(graph) == {"a": 0, "b": 1, "c": 1}
    graph.levels["c"] = 2
    assert incoming_counts(graph) == {"a": 0, "b": 1, "c": 2}


def test_unknown_years_and_equal_values_have_stable_order(papers):
    papers = [replace(p, year="unknown") for p in reversed(papers)]
    assert [p.id for p in ordered_papers(papers, {}, "year_desc")] == ["a", "b", "c"]
    assert ColumnOptions(incoming_max=0).filter_count == 1
    assert ColumnOptions(venue="").filter_count == 1
    assert ColumnOptions(query="  ").filter_count == 0

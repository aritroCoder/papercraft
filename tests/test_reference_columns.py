from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent

from papercraft.reference_view import ReferenceView
from papercraft.references import ReferenceGraph, ReferencePaper
from papercraft.themes import THEMES


def large_graph():
    nodes, levels = {}, {}
    for level, (prefix, count) in enumerate((("s", 16), ("r", 24), ("t", 12))):
        for i in range(count):
            identity = f"{prefix}{i:02}"
            nodes[identity] = ReferencePaper(identity, f"Paper {identity}: Research on agent trust")
            levels[identity] = level
    return ReferenceGraph(
        nodes=nodes,
        levels=levels,
        edges={
            ("s00", "r00"),
            ("s01", "r00"),
            ("s00", "r01"),
            ("r01", "r00"),
            ("r00", "t00"),
            ("r01", "t00"),
            ("t00", "s00"),
        },
        depth=2,
        complete=True,
    )


def show_view(qtbot):
    view = ReferenceView()
    qtbot.addWidget(view)
    view.resize(1000, 460)
    view.show()
    view.set_graph(large_graph(), "s00")
    qtbot.waitUntil(
        lambda: all(c.scroll.verticalScrollBar().maximum() > 0 for c in view.columns.values())
    )
    qtbot.wait(10)
    return view


def wheel_down(qtbot, widget):
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication

    point = widget.rect().center()
    event = QWheelEvent(
        QPointF(point),
        QPointF(widget.mapToGlobal(point)),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)
    qtbot.wait(10)


def test_levels_have_fixed_width_and_independent_wheel_scrolling_with_pinned_headers(qtbot):
    view = show_view(qtbot)
    widths = [column.width() for column in view.columns.values()]
    assert widths == [256] * 3
    assert view.scroll.verticalScrollBar().maximum() == 0
    headers = {level: col.heading.mapToGlobal(QPoint()) for level, col in view.columns.items()}
    first, second = view.columns[0], view.columns[1]
    wheel_down(qtbot, first.scroll.viewport())
    assert first.scroll.verticalScrollBar().value() > 0
    assert second.scroll.verticalScrollBar().value() == 0
    first_position = first.scroll.verticalScrollBar().value()
    wheel_down(qtbot, second.scroll.viewport())
    assert first.scroll.verticalScrollBar().value() == first_position
    assert second.scroll.verticalScrollBar().value() > 0
    assert headers == {
        level: col.heading.mapToGlobal(QPoint()) for level, col in view.columns.items()
    }
    view.resize(580, 390)
    qtbot.waitUntil(lambda: view.scroll.horizontalScrollBar().maximum() > 0)
    assert [column.width() for column in view.columns.values()] == widths
    assert view.scroll.verticalScrollBar().maximum() == 0
    assert {card.size().width() for card in view.nodes.values()} == {228}


def test_only_explicitly_selected_incoming_links_are_visible_and_track_column_scroll(qtbot):
    view = show_view(qtbot)
    assert not view.links  # s00 has a cycle incoming edge, but no user selection yet.
    view.highlight("r00")
    qtbot.waitUntil(lambda: len(view.links) == 3)
    assert {(source, target) for source, target, *_ in view.links} == {
        ("s00", "r00"),
        ("s01", "r00"),
        ("r01", "r00"),
    }
    before = {a: path.pointAtPercent(0) for a, _b, path, _tip in view.links}
    view.columns[0].scroll.verticalScrollBar().setValue(30)
    qtbot.waitUntil(
        lambda: (
            next(p for a, _b, p, _tip in view.links if a == "s00").pointAtPercent(0).y()
            < before["s00"].y()
        )
    )
    view.columns[0].scroll.verticalScrollBar().setValue(400)
    qtbot.waitUntil(lambda: len(view.links) == 1)
    assert view.links[0][:2] == ("r01", "r00")
    view.columns[1].scroll.verticalScrollBar().setValue(500)
    qtbot.waitUntil(lambda: not view.links)
    view.columns[1].scroll.verticalScrollBar().setValue(0)
    qtbot.waitUntil(lambda: len(view.links) == 1)
    view.highlight("")
    assert not view.links


def test_selection_reveals_offscreen_paper_and_redraw_preserves_column_positions(qtbot):
    view = show_view(qtbot)
    view.resize(580, 390)
    view.reveal("t11")
    view.highlight("t11")
    qtbot.waitUntil(lambda: view.anchor_rect("t11") is not None)
    assert view.columns[0].scroll.verticalScrollBar().value() == 0
    assert view.columns[1].scroll.verticalScrollBar().value() == 0
    assert view.columns[2].scroll.verticalScrollBar().value() > 0
    positions = {level: c.scroll.verticalScrollBar().value() for level, c in view.columns.items()}
    horizontal = view.scroll.horizontalScrollBar().value()
    for theme in THEMES.values():
        view.theme = theme
        view.set_graph(view.graph, "t11")
        qtbot.wait(10)
        assert positions == {
            level: c.scroll.verticalScrollBar().value() for level, c in view.columns.items()
        }
        assert view.scroll.horizontalScrollBar().value() == horizontal
        assert view.connection_selection == "t11"


def test_horizontal_scrolling_hides_clipped_endpoints_and_overlay_allows_card_clicks(qtbot):
    view = show_view(qtbot)
    selections = []
    view.paper_selected.connect(selections.append)
    qtbot.mouseClick(view.nodes["r00"], Qt.MouseButton.LeftButton)
    assert selections == ["r00"]
    view.highlight("s00")
    assert {(a, b) for a, b, *_ in view.links} == {("t00", "s00")}
    view.resize(580, 390)
    qtbot.waitUntil(lambda: not view.links)
    view.highlight("r00")
    qtbot.waitUntil(lambda: len(view.links) == 3)
    view.scroll.horizontalScrollBar().setValue(view.scroll.horizontalScrollBar().maximum())
    qtbot.waitUntil(lambda: len(view.links) == 1)
    assert view.links[0][:2] == ("r01", "r00")
    for _a, _b, path, _tip in view.links:
        assert view.overlay.rect().contains(path.pointAtPercent(1).toPoint())
    view.nodes["r00"].setFocus()
    qtbot.keyClick(view.nodes["r00"], Qt.Key.Key_Return)
    assert selections[-1] == "r00"


def test_requested_empty_levels_stay_visible_and_depth_change_adds_columns(qtbot):
    view = ReferenceView()
    qtbot.addWidget(view)
    view.resize(1000, 440)
    view.show()
    paper = ReferencePaper("seed", "Seed with no indexed references")
    graph = ReferenceGraph(nodes={paper.id: paper}, levels={paper.id: 0}, depth=3, complete=True)
    view.set_graph(graph)
    assert set(view.columns) == {0, 1, 2, 3}
    assert not view.columns[2].cards
    assert view.columns[2].heading.text() == "LEVEL 2 · 0"
    graph.depth = 4
    view.set_graph(graph)
    assert set(view.columns) == {0, 1, 2, 3, 4}
    assert not view.columns[4].cards


def metadata_graph():
    nodes = {
        "s1": ReferencePaper("s1", "Seed one", local_paths=("one.pdf",)),
        "s2": ReferencePaper("s2", "Seed two", local_paths=("two.pdf",)),
        "a": ReferencePaper("a", "Alpha", "Zoe", "2024", venue="NeurIPS"),
        "b": ReferencePaper("b", "Beta", "Ada", "2020", venue="ICML"),
        "c": ReferencePaper("c", "Gamma"),
    }
    return ReferenceGraph(
        nodes=nodes,
        levels={"s1": 0, "s2": 0, "a": 1, "b": 1, "c": 1},
        edges={("s1", "a"), ("s2", "a"), ("s1", "b"), ("a", "b"), ("b", "s1")},
    )


def displayed_ids(column):
    return [
        column.content.itemAt(i).widget().paper.id
        for i in range(column.content.count())
        if hasattr(column.content.itemAt(i).widget(), "paper")
        and not column.content.itemAt(i).widget().isHidden()
    ]


def test_column_controls_sort_filter_independently_and_clear_via_popup(qtbot):
    from PySide6.QtWidgets import QPushButton

    view = ReferenceView()
    qtbot.addWidget(view)
    view.resize(800, 500)
    view.show()
    graph = metadata_graph()
    view.set_graph(graph)
    seeds, refs = view.columns[0], view.columns[1]
    assert displayed_ids(refs) == ["a", "b", "c"]
    refs.sort.setCurrentIndex(refs.sort.findData("year_asc"))
    assert displayed_ids(refs) == ["b", "a", "c"]
    refs.year_min.setValue(2024)
    refs.incoming_min.setValue(2)
    refs.venue.setCurrentIndex(refs.venue.findData("neurips"))
    assert displayed_ids(refs) == ["a"]
    assert displayed_ids(seeds) == ["s1", "s2"]
    assert refs.heading.text() == "DIRECT REFERENCES · 1 / 3"
    assert refs.filter_button.text() == "Filter (3)"
    assert graph == metadata_graph()  # Filtering changes presentation, not the saved graph.
    refs.filter_menu.popup(refs.filter_button.mapToGlobal(QPoint()))
    qtbot.waitUntil(refs.filter_menu.isVisible)
    qtbot.mouseClick(refs.filter_menu.findChild(QPushButton), Qt.MouseButton.LeftButton)
    assert displayed_ids(refs) == ["b", "a", "c"]
    assert refs.sort.currentData() == "year_asc"
    assert refs.filter_button.text() == "Filter"
    assert refs.heading.text() == "DIRECT REFERENCES · 3"
    refs.filter_menu.close()


def test_hidden_papers_have_no_arrows_and_filter_reset_restores_selection(qtbot):
    view = ReferenceView()
    qtbot.addWidget(view)
    view.resize(800, 500)
    view.show()
    view.set_graph(metadata_graph())
    qtbot.wait(10)
    view.highlight("a")
    qtbot.waitUntil(lambda: len(view.links) == 2)
    refs = view.columns[1]
    refs.query.setText("missing")
    qtbot.waitUntil(lambda: not view.links)
    assert refs.empty.isVisible()
    assert view.nodes["a"].isChecked()
    assert view.connection_selection == "a"
    refs.query.clear()
    qtbot.waitUntil(lambda: len(view.links) == 2)
    view.columns[0].query.setText("Seed one")
    qtbot.waitUntil(lambda: len(view.links) == 1)
    assert view.columns[1].counts["a"] == 2  # Other columns' filters do not change counts.


def test_options_survive_progress_and_theme_changes_and_can_reset(qtbot):
    from dataclasses import replace

    from papercraft.reference_filters import ColumnOptions

    view = ReferenceView()
    qtbot.addWidget(view)
    graph = metadata_graph()
    view.set_graph(graph)
    refs = view.columns[1]
    refs.sort.setCurrentIndex(refs.sort.findData("year_desc"))
    refs.venue.setCurrentIndex(refs.venue.findData("neurips"))
    for theme in THEMES.values():
        view.theme = theme
        view.set_graph(graph)
        assert view.columns[1] is refs
        assert displayed_ids(refs) == ["a"]
    updated = graph.snapshot()
    updated.nodes["d"] = replace(updated.nodes["a"], id="d", title="Delta", year="2025")
    updated.levels["d"] = 1
    updated.edges.add(("s1", "d"))
    view.set_graph(updated)
    assert view.columns[1] is not refs
    assert displayed_ids(view.columns[1]) == ["d", "a"]
    assert view.columns[1].sort.currentData() == "year_desc"
    view.reset_column_options()
    assert displayed_ids(view.columns[1]) == ["a", "b", "d", "c"]
    assert view.columns[1].filter_button.text() == "Filter"
    assert not view.column_options
    assert view.columns[0].sort.currentData() == ColumnOptions().sort

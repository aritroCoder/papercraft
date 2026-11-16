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

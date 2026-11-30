from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QWidget

from papercraft.chrome import TitleBar, WindowResize


def move(controller, widget, position):
    global_position = controller.window.mapToGlobal(position)
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(widget.mapFromGlobal(global_position)),
        QPointF(global_position),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    controller.eventFilter(widget, event)


def test_resize_cursor_restores_when_entering_child_without_parent_leave(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(400, 300)
    child = QWidget(window)
    controller = WindowResize(window)
    move(controller, window, QPoint(1, 100))
    assert window.cursor().shape() == Qt.CursorShape.SizeHorCursor
    move(controller, child, QPoint(100, 100))
    assert window.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert child.cursor().shape() == Qt.CursorShape.ArrowCursor
    move(controller, child, QPoint(1, 100))
    move(controller, window, QPoint(100, 100))
    assert not child.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
    assert child.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_propagated_edge_events_restore_every_owner_and_custom_cursor(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(400, 300)
    child = QWidget(window)
    child.setCursor(Qt.CursorShape.IBeamCursor)
    controller = WindowResize(window)
    # A single mouse move may be delivered to both the child and its parent.
    move(controller, child, QPoint(1, 100))
    move(controller, window, QPoint(1, 100))
    assert child.cursor().shape() == Qt.CursorShape.IBeamCursor
    move(controller, child, QPoint(100, 100))
    assert window.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert child.cursor().shape() == Qt.CursorShape.IBeamCursor
    assert child.testAttribute(Qt.WidgetAttribute.WA_SetCursor)


def test_title_bar_top_edge_shows_resize_cursor(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(400, 300)
    title = TitleBar(window)
    title.setGeometry(0, 0, 400, 36)
    controller = WindowResize(window)
    move(controller, title, QPoint(200, 1))
    assert title.cursor().shape() == Qt.CursorShape.SizeVerCursor


def test_resize_cursor_clears_on_enter_and_window_state_changes(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(400, 300)
    child = QWidget(window)
    controller = WindowResize(window)
    for target, kind in (
        (child, QEvent.Type.Enter),
        (window, QEvent.Type.WindowDeactivate),
        (window, QEvent.Type.WindowStateChange),
        (window, QEvent.Type.Hide),
        (window, QEvent.Type.Leave),
    ):
        move(controller, window, QPoint(1, 100))
        controller.eventFilter(target, QEvent(kind))
        assert window.cursor().shape() == Qt.CursorShape.ArrowCursor
        assert controller.cursor_widget is None
    assert not controller.edges_at(QPoint(-10, 100))
    assert not controller.edges_at(QPoint(410, 100))

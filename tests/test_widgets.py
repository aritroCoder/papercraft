import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from papercraft.widgets import ComboBox, DoubleSpinBox, SpinBox


@pytest.mark.parametrize("widget_type", [SpinBox, DoubleSpinBox])
@pytest.mark.parametrize("focused", [False, True])
def test_wheel_keeps_numeric_value_but_keyboard_editing_still_works(qtbot, widget_type, focused):
    widget = widget_type()
    qtbot.addWidget(widget)
    widget.setRange(0, 100)
    widget.setValue(40)
    widget.show()
    if focused:
        widget.setFocus()
    else:
        widget.clearFocus()
    for target in (widget, widget.lineEdit()):
        for delta in (-120, 120):
            event = QWheelEvent(
                QPointF(5, 5),
                QPointF(target.mapToGlobal(QPoint(5, 5))),
                QPoint(),
                QPoint(0, delta),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(target, event)
            assert widget.value() == 40
            assert not event.isAccepted()
    widget.setFocus()
    qtbot.keyClick(widget, Qt.Key.Key_Up)
    assert widget.value() == 41
    widget.lineEdit().selectAll()
    qtbot.keyClicks(widget.lineEdit(), "25")
    qtbot.keyClick(widget, Qt.Key.Key_Return)
    assert widget.value() == 25


@pytest.mark.parametrize("editable", [False, True])
@pytest.mark.parametrize("focused", [False, True])
def test_wheel_keeps_dropdown_selection_but_keyboard_selection_works(qtbot, editable, focused):
    widget = ComboBox()
    qtbot.addWidget(widget)
    widget.setEditable(editable)
    widget.addItems(["First", "Second", "Third"])
    widget.setCurrentIndex(1)
    widget.show()
    if focused:
        widget.setFocus()
    else:
        widget.clearFocus()
    targets = (widget, widget.lineEdit()) if editable else (widget,)
    for target in targets:
        for delta in (-120, 120):
            event = QWheelEvent(
                QPointF(5, 5),
                QPointF(target.mapToGlobal(QPoint(5, 5))),
                QPoint(),
                QPoint(0, delta),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(target, event)
            assert widget.currentIndex() == 1
            assert widget.currentText() == "Second"
            assert not event.isAccepted()
    widget.setFocus()
    qtbot.keyClick(widget, Qt.Key.Key_Down)
    assert widget.currentText() == "Third"

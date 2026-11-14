"""Reading typography using Qt's native text document, never HTML."""

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QLayout,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QTextEdit,
)


class FlowLayout(QLayout):
    """Native controls that wrap to the available width instead of stretching a panel."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self.items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self.items.append(item)
        self.invalidate()

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.arrange(QRect(0, 0, width, 0), measure=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.arrange(rect)

    def arrange(self, rect, measure=False):
        margins = self.contentsMargins()
        area = rect.marginsRemoved(margins)
        x, y, row_height = area.x(), area.y(), 0
        for item in self.items:
            size = item.sizeHint()
            if row_height and x + size.width() > area.x() + area.width():
                x = area.x()
                y += row_height + self.spacing()
                row_height = 0
            if not measure:
                item.setGeometry(QRect(QPoint(x, y), size))
            x += size.width() + self.spacing()
            row_height = max(row_height, size.height())
        return y + row_height - rect.y() + margins.bottom()


class SpinBox(QSpinBox):
    """Allow typing and arrow controls; leave wheel events to the scrolling page."""

    def wheelEvent(self, event):
        event.ignore()


class DoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class ReadingText(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("abstractText")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setAccessibleName("Paper abstract")

    def setText(self, text: str):
        self.setPlainText(text)
        cursor = QTextCursor(self.document())
        cursor.select(QTextCursor.SelectionType.Document)
        block = QTextBlockFormat()
        block.setLineHeight(175, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.mergeBlockFormat(block)
        self.update_height()

    def text(self) -> str:
        return self.toPlainText()

    def update_height(self):
        self.document().setTextWidth(max(1, self.viewport().width()))
        height = math.ceil(self.document().size().height()) + 8
        if height != self.height():
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_height()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            QTimer.singleShot(0, self, self.update_height)


class ThemeCard(QAbstractButton):
    """A native, keyboard-accessible theme preview, drawn from the real palette."""

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setText(theme.name)
        self.setAccessibleName(f"{theme.name} theme")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(180)
        self.setFixedHeight(138)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        t = self.theme
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        painter.setPen(
            QPen(
                QColor(t.accent if self.isChecked() or self.hasFocus() else t.line),
                2 if self.isChecked() else 1,
            )
        )
        painter.setBrush(QColor(t.paper))
        painter.drawRoundedRect(outer, 9, 9)
        preview = outer.adjusted(10, 10, -10, -40)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t.background))
        painter.drawRoundedRect(preview, 5, 5)
        side = QRectF(preview.x(), preview.y(), preview.width() * 0.24, preview.height())
        painter.setBrush(QColor(t.sidebar))
        painter.drawRoundedRect(side, 4, 4)
        painter.setBrush(QColor(t.sidebar_muted or t.muted))
        for y in (15, 28, 41, 54):
            painter.drawRoundedRect(QRectF(side.x() + 8, side.y() + y, side.width() - 16, 2), 1, 1)
        page = QRectF(
            side.right() + 9, preview.y() + 8, preview.width() * 0.57, preview.height() - 16
        )
        painter.setBrush(QColor(t.paper))
        painter.drawRoundedRect(page, 3, 3)
        painter.setBrush(QColor(t.accent))
        painter.drawRoundedRect(QRectF(page.x() + 8, page.y() + 10, page.width() * 0.6, 4), 1, 1)
        painter.setBrush(QColor(t.line))
        for y in (24, 31, 38):
            painter.drawRoundedRect(QRectF(page.x() + 8, page.y() + y, page.width() - 16, 2), 1, 1)
        painter.setBrush(QColor(t.accent))
        painter.drawRoundedRect(QRectF(page.x() + 8, page.bottom() - 13, 24, 6), 2, 2)
        painter.setPen(QColor(t.ink))
        font = self.font()
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(
            QRectF(outer.x() + 12, outer.bottom() - 30, outer.width() - 24, 20),
            Qt.AlignmentFlag.AlignLeft,
            t.name,
        )
        if self.isChecked():
            painter.setPen(QPen(QColor(t.accent), 2))
            x, y = outer.right() - 23, outer.bottom() - 21
            painter.drawLine(QPointF(x - 4, y), QPointF(x, y + 4))
            painter.drawLine(QPointF(x, y + 4), QPointF(x + 7, y - 4))


class ComboBox(QComboBox):
    """A Qt combo box with a palette-aware vector chevron on every platform."""

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if self.objectName() == "modelPicker":
            field = self.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                option,
                QStyle.SubControl.SC_ComboBoxEditField,
                self,
            )
            option.currentText = self.fontMetrics().elidedText(
                option.currentText, Qt.TextElideMode.ElideRight, field.width()
            )
            painter = QStylePainter(self)
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
            painter.end()
        else:
            super().paintEvent(event)
        arrow = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, self
        )
        center = arrow.center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().text().color(), 1.2))
        painter.drawLine(
            QPointF(center.x() - 3, center.y() - 1), QPointF(center.x(), center.y() + 2)
        )
        painter.drawLine(
            QPointF(center.x(), center.y() + 2), QPointF(center.x() + 3, center.y() - 1)
        )

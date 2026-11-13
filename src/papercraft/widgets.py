"""Reading typography using Qt's native text document, never HTML."""

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QTextEdit,
)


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

    def __init__(self, theme, description, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.description = description
        self.setText(theme.name)
        self.setAccessibleName(f"{theme.name} theme — {description}")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(180)
        self.setFixedHeight(154)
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
        preview = outer.adjusted(10, 10, -10, -55)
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
            QRectF(outer.x() + 12, outer.bottom() - 45, outer.width() - 24, 20),
            Qt.AlignmentFlag.AlignLeft,
            t.name,
        )
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(t.muted))
        painter.drawText(
            QRectF(outer.x() + 12, outer.bottom() - 23, outer.width() - 24, 18),
            Qt.AlignmentFlag.AlignLeft,
            self.description,
        )
        if self.isChecked():
            painter.setPen(QPen(QColor(t.accent), 2))
            x, y = outer.right() - 23, outer.bottom() - 36
            painter.drawLine(QPointF(x - 4, y), QPointF(x, y + 4))
            painter.drawLine(QPointF(x, y + 4), QPointF(x + 7, y - 4))


class ComboBox(QComboBox):
    """A Qt combo box with a palette-aware vector chevron on every platform."""

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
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

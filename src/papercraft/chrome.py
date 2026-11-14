"""Themed native window chrome with operating-system drag and resize support."""

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QToolButton, QWidget
from shiboken6 import isValid

from papercraft.icons import icon


class TitleBar(QFrame):
    def __init__(self, window, title="Papercraft", controls=True):
        super().__init__(window)
        self.window = window
        self.setObjectName("windowbar")
        self.setFixedHeight(36)
        self.setMouseTracking(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 0, 0)
        row.setSpacing(8)
        self.menu_button = QToolButton(objectName="windowMenu")
        self.menu_button.setAccessibleName("Application menu")
        self.menu_button.setToolTip("Application menu")
        self.menu_button.setFixedSize(22, 28)
        self.menu_button.setIconSize(QSize(14, 14))
        row.addWidget(self.menu_button)
        self.caption = QLabel(title, objectName="windowCaption")
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.caption)
        row.addStretch()
        self.subtitle = QLabel("Your research, close at hand", objectName="windowSubtitle")
        self.subtitle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.subtitle)
        row.addStretch()
        self.buttons = {}
        for name, text, callback in (
            ("minimize", "Minimize", window.showMinimized),
            ("maximize", "Maximize", self.toggle_maximized),
            ("close", "Close", window.close),
        ):
            if not controls and name != "close":
                continue
            button = QToolButton(objectName="windowClose" if name == "close" else "windowControl")
            button.setFixedSize(44, 34)
            button.setIconSize(QSize(13, 13))
            button.setAccessibleName(text)
            button.setToolTip(text)
            button.clicked.connect(callback)
            row.addWidget(button)
            self.buttons[name] = button
        self.can_maximize = controls
        self.color = "#737b69"
        window.installEventFilter(self)

    def set_theme(self, theme):
        self.color = theme.sidebar_ink or theme.muted
        self.menu_button.setIcon(icon("book", self.color))
        self.update_icons()

    def update_icons(self):
        for name, button in self.buttons.items():
            glyph = "restore" if name == "maximize" and self.window.isMaximized() else name
            button.setIcon(icon(glyph, self.color))
            if name == "maximize":
                button.setAccessibleName("Restore" if self.window.isMaximized() else "Maximize")
                button.setToolTip(button.accessibleName())

    def toggle_maximized(self):
        if self.can_maximize:
            self.window.showNormal() if self.window.isMaximized() else self.window.showMaximized()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.WindowStateChange:
            self.update_icons()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window.windowHandle():
            if self.window.windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_maximized()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class WindowResize(QObject):
    """Use Qt's native system resizing at the edges, including on Wayland."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.cursor_widget = None
        self.previous_cursor = None
        self.had_cursor = False
        QApplication.instance().installEventFilter(self)

    def edges_at(self, position):
        if self.window.isMaximized() or self.window.isFullScreen():
            return Qt.Edge(0)
        rect = self.window.rect()
        if not rect.contains(position):
            return Qt.Edge(0)
        edges = Qt.Edge(0)
        if position.x() < 6:
            edges |= Qt.Edge.LeftEdge
        elif position.x() >= rect.width() - 6:
            edges |= Qt.Edge.RightEdge
        if position.y() < 6:
            edges |= Qt.Edge.TopEdge
        elif position.y() >= rect.height() - 6:
            edges |= Qt.Edge.BottomEdge
        return edges

    def restore_cursor(self):
        widget = self.cursor_widget
        self.cursor_widget = None
        if widget is not None and isValid(widget):
            if self.had_cursor:
                widget.setCursor(self.previous_cursor)
            else:
                widget.unsetCursor()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Leave and watched is self.cursor_widget:
            self.restore_cursor()
        if watched is self.window and event.type() in {
            QEvent.Type.WindowDeactivate,
            QEvent.Type.WindowStateChange,
            QEvent.Type.Hide,
        }:
            self.restore_cursor()
        if event.type() == QEvent.Type.Enter and watched is not self.cursor_widget:
            self.restore_cursor()
        if event.type() not in {QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress}:
            return False
        if not isinstance(watched, QWidget) or watched.window() is not self.window:
            return False
        position = self.window.mapFromGlobal(event.globalPosition().toPoint())
        edges = self.edges_at(position)
        # Mouse events can propagate through several parents without a Leave event.
        # Restore the previous owner before reading another widget's inherited cursor.
        if watched is not self.cursor_widget or not edges:
            self.restore_cursor()
        if event.type() == QEvent.Type.MouseButtonPress:
            if edges and event.button() == Qt.MouseButton.LeftButton:
                handle = self.window.windowHandle()
                return bool(handle and handle.startSystemResize(edges))
            return False
        if edges:
            horizontal = bool(edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge))
            vertical = bool(edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge))
            if horizontal and vertical:
                forward = bool(edges & Qt.Edge.LeftEdge) == bool(edges & Qt.Edge.TopEdge)
                cursor = (
                    Qt.CursorShape.SizeFDiagCursor if forward else Qt.CursorShape.SizeBDiagCursor
                )
            else:
                cursor = (
                    Qt.CursorShape.SizeHorCursor if horizontal else Qt.CursorShape.SizeVerCursor
                )
            if self.cursor_widget is not watched:
                self.previous_cursor = watched.cursor()
                self.had_cursor = watched.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
            watched.setCursor(cursor)
            self.cursor_widget = watched
        return False


class StatusStrip(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusStrip")
        self.setFixedHeight(28)
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 0, 18, 0)
        self.message = QLabel("", objectName="statusMessage")
        row.addWidget(self.message, 1)
        self.detail = QLabel("PDF library · stored on your device", objectName="statusDetail")
        row.addWidget(self.detail)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clearMessage)

    def showMessage(self, message, timeout=0):
        self.timer.stop()
        self.message.setText(message)
        if timeout:
            self.timer.start(timeout)

    def clearMessage(self):
        self.message.setText("Local files. A little more clarity.")

    def currentMessage(self):
        return self.message.text()

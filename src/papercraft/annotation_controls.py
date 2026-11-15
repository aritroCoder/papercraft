"""Native annotation toolbar with icon dropdowns anchored below their triggers."""

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from papercraft.icons import icon
from papercraft.widgets import FlowLayout


class ToolPopup(QFrame):
    def __init__(self, toolbar, kind):
        super().__init__(toolbar, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("annotationPopup")
        self.toolbar, self.kind = toolbar, kind
        self.trigger = toolbar.dropdowns[kind]
        self.setAccessibleName(self.trigger.accessibleName())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        view = toolbar.view
        if kind == "save":
            copy = QPushButton("Save a copy…")
            copy.clicked.connect(lambda: (self.close(), toolbar.copy_requested.emit()))
            layout.addWidget(copy)
            return
        layout.addWidget(QLabel("Pen" if kind == "pen" else "Highlighter"))
        if kind == "highlight":
            modes = QHBoxLayout()
            group = QButtonGroup(self)
            for value, text in (("text", "Text"), ("freehand", "Freehand")):
                button = QPushButton(text)
                button.setCheckable(True)
                button.setChecked(view.highlight_mode == value)
                group.addButton(button)
                button.clicked.connect(lambda _checked=False, mode=value: self.set_mode(mode))
                modes.addWidget(button)
            layout.addLayout(modes)
        colors = (
            (("Blue", "#3569ce"), ("Red", "#bd5148"), ("Green", "#4d7951"), ("Graphite", "#30392b"))
            if kind == "pen"
            else (
                ("Yellow", "#f4d958"),
                ("Pink", "#efa8c0"),
                ("Mint", "#a9d4a1"),
                ("Sky", "#9bc9ee"),
            )
        )
        row = QHBoxLayout()
        group = QButtonGroup(self)
        for name, color in colors:
            button = QPushButton()
            button.setFixedSize(34, 34)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setCheckable(True)
            button.setChecked(color == (view.pen_color if kind == "pen" else view.highlight_color))
            button.setIcon(icon("color", color))
            button.setIconSize(QSize(22, 22))
            group.addButton(button)
            button.clicked.connect(lambda _checked=False, c=color: self.set_color(c))
            row.addWidget(button)
        layout.addLayout(row)
        self.width_label = QLabel()
        layout.addWidget(self.width_label)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("Thickness in PDF points")
        self.slider.setRange(1, 8) if kind == "pen" else self.slider.setRange(8, 30)
        self.slider.setValue(int(view.pen_width if kind == "pen" else view.highlight_width))
        self.slider.valueChanged.connect(self.set_width)
        layout.addWidget(self.slider)
        self.set_width(self.slider.value())
        self.update_width_visibility()

    def set_mode(self, mode):
        self.toolbar.view.highlight_mode = mode
        self.toolbar.view.set_tool("highlight")
        self.update_width_visibility()
        self.adjustSize()

    def update_width_visibility(self):
        visible = self.kind == "pen" or self.toolbar.view.highlight_mode == "freehand"
        self.slider.setVisible(visible)
        self.width_label.setVisible(visible)

    def set_color(self, color):
        if self.kind == "pen":
            self.toolbar.view.pen_color = color
        else:
            self.toolbar.view.highlight_color = color

    def set_width(self, width):
        self.width_label.setText(f"Thickness · {width} pt")
        if self.kind == "pen":
            self.toolbar.view.pen_width = width
        else:
            self.toolbar.view.highlight_width = width

    def open_below(self):
        self.adjustSize()
        point = self.trigger.mapToGlobal(QPoint(0, self.trigger.height() + 4))
        area = self.trigger.screen().availableGeometry()
        point.setX(max(area.left(), min(point.x(), area.right() - self.width() + 1)))
        # Always below the clicked control; never move to an unrelated corner or above it.
        self.move(point)
        self.show()
        self.setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            self.trigger.setFocus()
            event.accept()
        else:
            super().keyPressEvent(event)


class AnnotationToolbar(QFrame):
    save_requested = Signal()
    copy_requested = Signal()

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.setObjectName("readerbar")
        self.setAccessibleName("PDF annotation tools")
        self.view, self.popup = view, None
        self.tools, self.dropdowns = {}, {}
        flow = FlowLayout(self, spacing=5)
        flow.setContentsMargins(12, 6, 12, 6)
        self.group = QButtonGroup(self)
        for kind, name in (
            ("select", "Select"),
            ("pen", "Pen"),
            ("highlight", "Highlighter"),
            ("erase", "Eraser"),
        ):
            group = QWidget()
            row = QHBoxLayout(group)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(1)
            button = QPushButton(name, objectName="quietButton")
            button.setCheckable(True)
            button.setAccessibleName(name)
            button.setToolTip(
                name + {"pen": " · P", "highlight": " · H", "erase": " · E"}.get(kind, "")
            )
            button.clicked.connect(lambda _checked=False, mode=kind: view.set_tool(mode))
            self.group.addButton(button)
            self.tools[kind] = button
            row.addWidget(button)
            if kind in ("pen", "highlight"):
                self.add_dropdown(kind, name + " settings", row)
            flow.addWidget(group)
        history = QWidget()
        row = QHBoxLayout(history)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.undo = QPushButton(objectName="iconButton")
        self.redo = QPushButton(objectName="iconButton")
        for button, text, callback in (
            (self.undo, "Undo annotation", view.undo),
            (self.redo, "Redo annotation", view.redo),
        ):
            button.setAccessibleName(text)
            button.setToolTip(text)
            button.setFixedWidth(32)
            button.clicked.connect(callback)
            row.addWidget(button)
        flow.addWidget(history)
        group = QWidget()
        row = QHBoxLayout(group)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(1)
        self.save = QPushButton("Save", objectName="quietButton")
        self.save.setToolTip("Save annotations into PDF · Ctrl/Cmd+S")
        self.save.clicked.connect(self.save_requested)
        row.addWidget(self.save)
        self.add_dropdown("save", "Save options", row)
        flow.addWidget(group)
        view.tool_changed.connect(self.update_tools)
        view.annotations_changed.connect(self.update_history)
        self.update_tools("select")
        self.update_history()

    def add_dropdown(self, kind, text, layout):
        button = QPushButton(objectName="iconButton")
        button.setFixedWidth(28)
        button.setAccessibleName(text)
        button.setToolTip(text)
        button.clicked.connect(lambda: self.open_settings(kind))
        self.dropdowns[kind] = button
        layout.addWidget(button)

    def open_settings(self, kind):
        if self.popup:
            self.popup.close()
            self.popup.deleteLater()
        if kind != "save":
            self.view.set_tool(kind)
        self.popup = ToolPopup(self, kind)
        self.popup.open_below()

    def update_tools(self, mode):
        self.tools[mode].setChecked(True)

    def update_history(self):
        self.undo.setEnabled(bool(self.view.history))
        self.redo.setEnabled(bool(self.view.future))

    def set_editable(self, enabled):
        for kind in ("pen", "highlight", "erase"):
            self.tools[kind].setEnabled(enabled)
        for button in self.dropdowns.values():
            button.setEnabled(enabled)
        self.save.setEnabled(enabled)

    def set_theme(self, theme):
        for kind, button in self.tools.items():
            button.setIcon(icon(kind, theme.accent))
        self.undo.setIcon(icon("undo", theme.muted))
        self.redo.setIcon(icon("redo", theme.muted))
        for button in self.dropdowns.values():
            button.setIcon(icon("chevron_down", theme.muted))
            button.setIconSize(QSize(16, 16))

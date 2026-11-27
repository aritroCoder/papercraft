"""Native Markdown documents with inline vector math; no browser or HTML execution."""

import html
import math
import re
from dataclasses import dataclass

from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from PySide6.QtCore import QEvent, QMimeData, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QFontDatabase,
    QImage,
    QPalette,
    QPyTextObject,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextDocumentFragment,
    QTextFormat,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QFrame, QMenu, QScrollArea, QSizePolicy, QTextBrowser

from papercraft.math_rendering import Formula, MathRenderError, render_math

MATH_OBJECT = QTextFormat.ObjectTypes.UserObject + 1
FORMULA_ID = QTextFormat.Property.UserProperty + 1


def bracket_inline(state, silent):
    opening = state.src[state.pos : state.pos + 2]
    if opening not in {r"\(", r"\["}:
        return False
    closing = r"\)" if opening == r"\(" else r"\]"
    end = state.src.find(closing, state.pos + 2)
    if end < 0:
        return False
    if not silent:
        token = state.push("math_inline" if opening == r"\(" else "math_inline_double", "math", 0)
        token.content = state.src[state.pos + 2 : end]
        token.markup = opening
    state.pos = end + 2
    return True


def bracket_block(state, start_line, end_line, silent):
    start = state.bMarks[start_line] + state.tShift[start_line]
    first = state.src[start : state.eMarks[start_line]]
    if state.is_code_block(start_line):
        return False
    environment = re.match(
        r"\\begin\{(equation\*?|align\*?|aligned|gather\*?|multline\*?|split)\}", first
    )
    if first.startswith(r"\["):
        opening, closing = r"\[", r"\]"
    elif environment:
        opening, closing = "", r"\end{" + environment[1] + "}"
    else:
        return False
    for line in range(start_line, end_line):
        stop = state.eMarks[line]
        chunk = state.src[start:stop]
        index = chunk.find(closing, len(opening))
        if index < 0:
            continue
        if chunk[index + len(closing) :].strip():
            return False
        if silent:
            return True
        token = state.push("math_block", "math", 0)
        token.block = True
        token.content = chunk if environment else chunk[len(opening) : index]
        token.map = [start_line, line + 1]
        token.markup = opening or environment[0]
        state.line = line + 1
        return True
    return False


def markdown_parser():
    md = MarkdownIt("commonmark", {"html": False, "breaks": False})
    md.enable(["table", "strikethrough"])
    md.use(dollarmath_plugin, allow_space=True, allow_digits=False, double_inline=True)
    md.use(footnote_plugin)
    md.inline.ruler.before("escape", "bracket_math", bracket_inline)
    md.block.ruler.before(
        "fence",
        "bracket_math",
        bracket_block,
        {"alt": ["paragraph", "reference", "blockquote", "list"]},
    )
    return md


def warm_markdown(text, cancelled):
    """Prepare equation paths in the existing chat worker before showing a model answer."""
    pending = list(markdown_parser().parse(text))
    while pending:
        if cancelled.is_set():
            return
        token = pending.pop()
        pending.extend(token.children or [])
        if token.type in {"math_inline", "math_inline_double", "math_block", "math_block_label"}:
            try:
                render_math(token.content.strip(), token.type != "math_inline")
            except MathRenderError:
                pass


@dataclass
class Equation:
    source: str
    display: bool
    formula: Formula

    def markup(self):
        return ("$$" + self.source + "$$") if self.display else ("$" + self.source + "$")


class MathObjects(QPyTextObject):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.renderers = {}

    def intrinsicSize(self, document, position, format):
        equation = self.view.equations[format.intProperty(FORMULA_ID)]
        size = self.view.math_size()
        return QSizeF(equation.formula.width_em * size + 4, equation.formula.height_em * size + 4)

    def drawObject(self, painter, rect, document, position, format):
        index = format.intProperty(FORMULA_ID)
        equation = self.view.equations[index]
        cursor = self.view.textCursor()
        selected = cursor.selectionStart() <= position < cursor.selectionEnd()
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        color = self.view.palette().color(role).name()
        key = (index, color)
        if key not in self.renderers:
            svg = equation.formula.svg.replace("currentColor", color)
            self.renderers[key] = QSvgRenderer(svg.encode())
        self.renderers[key].render(painter, rect.adjusted(2, 2, -2, -2))


class ChatText(QTextBrowser):
    """Selectable rich text. Copy converts embedded formula objects back to LaTeX."""

    follow_up = Signal(dict, bool)

    def selected_context(self):
        mime = self.createMimeDataFromSelection()
        fragment = self.textCursor().selection()
        return {
            "text": mime.text(),
            "html": fragment.toHtml(),
            "markdown": (
                mime.text()
                if "\ufffc" in self.textCursor().selectedText()
                else fragment.toMarkdown()
            ),
        }

    def selection_menu(self, position):
        if not self.textCursor().hasSelection() or not getattr(self, "follow_up_enabled", False):
            return
        context = self.selected_context()
        menu = QMenu(self)
        menu.addAction("Add to message", lambda: self.follow_up.emit(context, False))
        menu.addAction("Ask in side chat", lambda: self.follow_up.emit(context, True))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(position)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.selection_menu(event.globalPosition().toPoint())

    def keyReleaseEvent(self, event):
        super().keyReleaseEvent(event)
        if event.key() == Qt.Key.Key_Shift:
            self.selection_menu(self.mapToGlobal(self.cursorRect().bottomRight()))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = ""
        self.equations: list[Equation] = []
        self.math_errors: list[str] = []
        self._sizing = False
        self._text_width = -1
        self._style_key = None
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(0)
        self._size_timer.timeout.connect(self.update_height)
        self._style_timer = QTimer(self)
        self._style_timer.setSingleShot(True)
        self._style_timer.setInterval(0)
        self._style_timer.timeout.connect(self.refresh_style)
        self.setObjectName("chatText")
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self.follow_link)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.document().setDocumentMargin(2)
        self.math_objects = MathObjects(self)
        self.document().documentLayout().registerHandler(MATH_OBJECT, self.math_objects)
        self.document().documentLayout().documentSizeChanged.connect(self.queue_size)

    def loadResource(self, resource_type, url):
        # Model output must never read local files, load remote images, or import CSS.
        return QImage()

    def math_size(self):
        return self.fontMetrics().height() * 1.05

    def setText(self, text):
        self.source = text
        self.document().clear()
        self.equations.clear()
        self.math_errors.clear()
        self.math_objects.renderers.clear()
        md = markdown_parser()

        def math_html(tokens, index, options, env):
            token = tokens[index]
            display = token.type != "math_inline"
            source = token.content.strip()
            try:
                formula = render_math(source, display)
                number = len(self.equations)
                self.equations.append(Equation(source, display, formula))
                result = (
                    f'<img src="papercraft-math:{number}" alt="{html.escape(source, quote=True)}">'
                )
            except MathRenderError:
                self.math_errors.append(source)
                delimiters = ("$$", "$$") if display else (r"\(", r"\)")
                result = "<code>" + html.escape(delimiters[0] + source + delimiters[1]) + "</code>"
            if token.block:
                result = '<p align="center">' + result + "</p>\n"
            return result

        for kind in ["math_inline", "math_inline_double", "math_block", "math_block_label"]:
            md.renderer.rules[kind] = math_html

        def image_alt(tokens, index, options, env):
            # Images remain descriptive text; there is no implicit network or filesystem access.
            return "[Image: " + html.escape(tokens[index].content) + "]"

        md.renderer.rules["image"] = image_alt
        md.renderer.rules["table_open"] = lambda *_args: (
            '<table border="1" cellspacing="0" cellpadding="6">\n'
        )
        style = self.document_style()
        self._style_key = (style, self.font().key())
        self._text_width = -1
        self._sizing = True
        try:
            self.document().setDefaultStyleSheet(style)
            self.setHtml(md.render(text).strip())
            # Replace only renderer-owned images with native vector objects.
            positions = []
            block = self.document().begin()
            while block.isValid():
                iterator = block.begin()
                while not iterator.atEnd():
                    fragment = iterator.fragment()
                    if fragment.isValid() and fragment.charFormat().isImageFormat():
                        name = fragment.charFormat().toImageFormat().name()
                        if name.startswith("papercraft-math:"):
                            positions.append((fragment.position(), int(name.split(":")[1])))
                    iterator += 1
                block = block.next()
            for position, number in positions:
                cursor = QTextCursor(self.document())
                cursor.setPosition(position)
                cursor.movePosition(
                    QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor
                )
                format = QTextCharFormat()
                format.setObjectType(MATH_OBJECT)
                format.setProperty(FORMULA_ID, number)
                format.setToolTip(self.equations[number].source)
                format.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
                cursor.setCharFormat(format)
        finally:
            self._sizing = False
        self.setToolTip(
            "Some LaTeX could not be rendered; its source is shown." if self.math_errors else ""
        )
        self.update_height()
        self.queue_size()

    def document_style(self):
        palette = self.palette()
        ink = palette.color(QPalette.ColorRole.Text).name()
        accent = palette.color(QPalette.ColorRole.Link).name()
        line = palette.color(QPalette.ColorRole.Mid).name()
        code_bg = palette.color(QPalette.ColorRole.Window).name()
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
        return f"""
            body {{ color: {ink}; }}
            p {{ margin-top: 6px; margin-bottom: 9px; }}
            h1 {{ font-size: 19px; margin-top: 12px; margin-bottom: 8px; }}
            h2 {{ font-size: 17px; margin-top: 12px; margin-bottom: 8px; }}
            h3, h4, h5, h6 {{ font-size: 14px; margin-top: 10px; }}
            a {{ color: {accent}; text-decoration: underline; }}
            code, pre {{ font-family: "{mono}"; background-color: {code_bg}; }}
            pre {{ margin: 8px 0; white-space: pre; }}
            blockquote {{ margin-left: 12px; color: {ink}; }}
            table {{ border-color: {line}; margin: 8px 0; }}
            th {{ background-color: {code_bg}; font-weight: bold; }}
            td, th {{ border-color: {line}; }}
        """

    def follow_link(self, url):
        if not url.scheme() and url.fragment() and not url.path():
            self.scrollToAnchor(url.fragment())
            block = self.document().begin()
            while block.isValid():
                iterator = block.begin()
                while not iterator.atEnd():
                    fragment = iterator.fragment()
                    if fragment.isValid() and url.fragment() in fragment.charFormat().anchorNames():
                        cursor = QTextCursor(self.document())
                        cursor.setPosition(fragment.position())
                        parent = self.parentWidget()
                        while parent and not isinstance(parent, QScrollArea):
                            parent = parent.parentWidget()
                        if parent:
                            point = self.viewport().mapTo(
                                parent.widget(), self.cursorRect(cursor).center()
                            )
                            parent.ensureVisible(point.x(), point.y(), 20, 40)
                        return
                    iterator += 1
                block = block.next()
        elif url.scheme().lower() in {"https", "http"} and url.host():
            QDesktopServices.openUrl(url)

    def text(self):
        return self.source

    def createMimeDataFromSelection(self):
        cursor = self.textCursor()
        # Copy the selection first so Qt preserves rectangular table selections.
        document = QTextDocument()
        reader = QTextCursor(document)
        reader.insertFragment(QTextDocumentFragment(cursor))
        end = document.characterCount() - 1
        result = []
        position = 0
        for text in document.toRawText():
            reader.setPosition(position)
            # QTextCursor positions use UTF-16 units; Python iterates Unicode code points.
            following_position = position + (2 if ord(text) > 0xFFFF else 1)
            if text in {"\ufdd0", "\ufdd1"}:
                table = reader.currentTable()
                row = table.cellAt(reader).row() if table else None
                following = QTextCursor(document)
                following.setPosition(following_position)
                next_table = following.currentTable()
                if table and next_table == table:
                    result.append("\t" if row == table.cellAt(following).row() else "\n")
                elif (
                    result
                    and following_position < end
                    and not result[-1].endswith("\n")
                    and document.characterAt(following_position) not in {"\u2029", "\u2028"}
                ):
                    result.append("\n")
            elif text == "\ufffc":
                reader.setPosition(following_position, QTextCursor.MoveMode.KeepAnchor)
                format = reader.charFormat()
                if format.objectType() == MATH_OBJECT:
                    result.append(self.equations[format.intProperty(FORMULA_ID)].markup())
                else:
                    result.append(text)
            else:
                result.append(text.replace("\u2029", "\n").replace("\u2028", "\n"))
            position = following_position
        mime = QMimeData()
        mime.setText("".join(result))
        return mime

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        menu.addSeparator()
        action = menu.addAction("Copy Markdown")
        action.triggered.connect(lambda: QApplication.clipboard().setText(self.source))
        if self.textCursor().hasSelection():
            context = self.selected_context()
            menu.addAction("Add to message", lambda: self.follow_up.emit(context, False))
            menu.addAction("Ask in side chat", lambda: self.follow_up.emit(context, True))
        menu.exec(event.globalPos())
        menu.deleteLater()

    def wheelEvent(self, event):
        delta = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta()
        horizontal = abs(delta.x()) > abs(delta.y()) or bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        )
        if horizontal and self.horizontalScrollBar().maximum() > 0:
            super().wheelEvent(event)
        else:
            event.ignore()

    def queue_size(self, *_args):
        if not self._sizing:
            self._size_timer.start()

    def update_height(self):
        if self._sizing:
            return
        self._size_timer.stop()
        self._sizing = True
        try:
            width = max(1, self.viewport().width())
            if self._text_width != width or self.document().textWidth() != width:
                self._text_width = width
                self.document().setTextWidth(width)
            height = math.ceil(self.document().size().height()) + 8
            if self.horizontalScrollBar().maximum() > 0:
                height += self.horizontalScrollBar().sizeHint().height()
            if self.height() != height:
                self.setFixedHeight(height)
            if self.verticalScrollBar().value():
                self.verticalScrollBar().setValue(0)
        finally:
            self._sizing = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.queue_size()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.PaletteChange,
        }:
            if hasattr(self, "math_objects"):
                self.math_objects.renderers.clear()
                # Qt bakes HTML CSS into character formats, so refresh after a theme change.
                self._style_timer.start()

    def refresh_style(self):
        if not self.source and not self.equations:
            return
        if (self.document_style(), self.font().key()) == self._style_key:
            self.viewport().update()
            return
        cursor = self.textCursor()
        start, end = cursor.anchor(), cursor.position()
        self.setText(self.source)
        cursor = self.textCursor()
        count = self.document().characterCount() - 1
        cursor.setPosition(min(start, count))
        cursor.setPosition(min(end, count), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

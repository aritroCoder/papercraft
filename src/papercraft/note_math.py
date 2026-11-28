"""Editable LaTeX in notes: delimited source collapses into vector equations and back."""

import re

from PySide6.QtCore import QSizeF, Qt
from PySide6.QtGui import (
    QColor,
    QPalette,
    QPyTextObject,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtSvg import QSvgRenderer

from papercraft.math_rendering import MathRenderError, render_math
from papercraft.rich_text import MATH_OBJECT

SOURCE = QTextFormat.Property.UserProperty + 11
DISPLAY = QTextFormat.Property.UserProperty + 12
OPEN = QTextFormat.Property.UserProperty + 13
CLOSE = QTextFormat.Property.UserProperty + 14
ENVIRONMENTS = r"(?:equation|align|aligned|alignat|gather|multline|flalign|split)\*?"
# The same delimiters as chat. A lone "$" follows Pandoc so prices like "$5 and $10" stay text.
MATH = re.compile(
    r"\$\$(?P<dollars>.+?)\$\$"
    r"|\\\[(?P<brackets>.+?)\\\]"
    rf"|(?P<env>\\begin\{{(?P<name>{ENVIRONMENTS})\}}.+?\\end\{{(?P=name)\}})"
    r"|\\\((?P<parens>.+?)\\\)"
    r"|(?<![\\$])\$(?![\s$])(?P<dollar>.+?)(?<![\s\\])\$(?!\d)"
)
LONE_OPENERS = {"$$": "$$", r"\[": r"\]"}


def units(text: str) -> int:
    """QTextDocument positions count UTF-16 code units, not Python characters."""
    return len(text.encode("utf-16-le")) // 2


def markup(fmt) -> str:
    return fmt.stringProperty(OPEN) + fmt.stringProperty(SOURCE) + fmt.stringProperty(CLOSE)


def spans(text: str):
    for match in MATH.finditer(text):
        if match["dollars"] is not None:
            source, display, opening, closing = match["dollars"], True, "$$", "$$"
        elif match["brackets"] is not None:
            source, display, opening, closing = match["brackets"], True, r"\[", r"\]"
        elif match["env"] is not None:
            source, display, opening, closing = match["env"], True, "", ""
        elif match["parens"] is not None:
            source, display, opening, closing = match["parens"], False, r"\(", r"\)"
        else:
            source, display, opening, closing = match["dollar"], False, "$", "$"
        source = source.replace("\u2028", "\n").strip()
        if source:
            yield match.start(), match.end(), source, display, opening, closing


def renders(source: str, display: bool) -> bool:
    try:
        render_math(source, display)
    except MathRenderError:
        return False
    return True


def collapse(document, start, end, source, display, opening, closing, center):
    cursor = QTextCursor(document)
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    fmt = QTextCharFormat(cursor.charFormat())
    fmt.setObjectType(MATH_OBJECT)
    fmt.setProperty(SOURCE, source)
    fmt.setProperty(DISPLAY, display)
    fmt.setProperty(OPEN, opening)
    fmt.setProperty(CLOSE, closing)
    fmt.setToolTip(source)
    fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
    # Rendering joins the keystroke that finished the equation, so one undo reopens it.
    cursor.joinPreviousEditBlock()
    cursor.insertText("\ufffc", fmt)
    if center:
        block = QTextBlockFormat()
        block.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cursor.mergeBlockFormat(block)
    cursor.endEditBlock()


def collapse_all(document, caret=None) -> list[QTextCursor]:
    """Render every valid equation except one touching the caret; return invalid spans."""
    pending, block = [], document.begin()
    while block.isValid():
        # Display math typed over several paragraphs, e.g. "$$" / lines / "$$".
        line = block.text().strip()
        env = re.fullmatch(rf"\\begin\{{({ENVIRONMENTS})\}}.*", line)
        closing = LONE_OPENERS.get(line) or (
            "\\end{" + env[1] + "}" if env and "\\end{" + env[1] + "}" not in line else None
        )
        if closing:
            lines, last = ([line] if env else []), block.next()
            for _ in range(64):
                if not last.isValid():
                    break
                text = last.text().strip()
                if text.endswith(closing) if env else text == closing:
                    lines += [text] if env else []
                    start = block.position()
                    end = last.position() + units(last.text())
                    source = "\n".join(lines).strip()
                    delimiters = ("", "") if env else (line, closing)
                    if source and not (caret is not None and start <= caret <= end):
                        pending.append((start, end, source, *delimiters))
                    block = last
                    break
                lines.append(text)
                last = last.next()
        block = block.next()
    for start, end, source, opening, closing in reversed(pending):
        if renders(source, True):
            collapse(document, start, end, source, True, opening, closing, True)
    invalid, block = [], document.begin()
    while block.isValid():
        text = block.text()
        for first, last, source, display, opening, closing in reversed(list(spans(text))):
            start = block.position() + units(text[:first])
            end = block.position() + units(text[:last])
            if caret is not None and start <= caret <= end:
                continue
            if renders(source, display):
                center = display and text.strip() == text[first:last]
                collapse(document, start, end, source, display, opening, closing, center)
            else:
                cursor = QTextCursor(document)
                cursor.setPosition(start)
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                invalid.append(cursor)
        block = block.next()
    return invalid


def positions(document) -> list[int]:
    found, block = [], document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.charFormat().objectType() == MATH_OBJECT:
                found += range(fragment.position(), fragment.position() + fragment.length())
            iterator += 1
        block = block.next()
    return found


def text_format(fmt) -> QTextCharFormat:
    plain = QTextCharFormat(fmt)
    for key in (
        QTextFormat.Property.ObjectType,
        QTextFormat.Property.TextToolTip,
        QTextFormat.Property.TextVerticalAlignment,
        SOURCE,
        DISPLAY,
        OPEN,
        CLOSE,
    ):
        plain.clearProperty(key)
    return plain


def expand(document, position, newline="\u2028") -> tuple[int, int]:
    """Replace one equation with its delimited source; return its and its closer's lengths."""
    cursor = QTextCursor(document)
    cursor.setPosition(position)
    cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
    fmt = cursor.charFormat()
    text = markup(fmt).replace("\n", newline)
    cursor.insertText(text, text_format(fmt))
    centered = cursor.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter
    if fmt.boolProperty(DISPLAY) and centered:
        block = QTextBlockFormat()
        block.setAlignment(Qt.AlignmentFlag.AlignLeft)
        cursor.mergeBlockFormat(block)
    return units(text), units(fmt.stringProperty(CLOSE))


def expand_all(document, newline="\u2028"):
    for position in reversed(positions(document)):
        expand(document, position, newline)


def to_markdown(document) -> str:
    """Markdown with each equation written back as its original delimited LaTeX."""
    copy = document.clone()
    # LaTeX treats a newline as a space, so multi-line display math fits one paragraph.
    expand_all(copy, " ")
    return copy.toMarkdown()


class MathObjects(QPyTextObject):
    """Paints collapsed equations; unrenderable ones fall back to their source text."""

    def __init__(self, view):
        super().__init__(view)
        self.view, self.formulas, self.renderers = view, {}, {}
        self.print_color = None

    def formula(self, fmt):
        key = (fmt.stringProperty(SOURCE), fmt.boolProperty(DISPLAY))
        if key not in self.formulas:
            try:
                self.formulas[key] = render_math(*key)
            except MathRenderError:
                self.formulas[key] = None
        return self.formulas[key]

    def intrinsicSize(self, document, position, fmt):
        metrics = self.view.fontMetrics()
        formula = self.formula(fmt)
        if formula is None:
            return QSizeF(metrics.horizontalAdvance(markup(fmt)), metrics.height())
        size = metrics.height() * 1.05
        return QSizeF(formula.width_em * size + 4, formula.height_em * size + 4)

    def drawObject(self, painter, rect, document, position, fmt):
        cursor = self.view.textCursor()
        selected = cursor.selectionStart() <= position < cursor.selectionEnd()
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        color = self.print_color or self.view.palette().color(role).name()
        formula = self.formula(fmt)
        if formula is None:
            painter.setPen(QColor(color))
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, markup(fmt))
            return
        key = (formula.svg, color)
        if key not in self.renderers:
            self.renderers[key] = QSvgRenderer(formula.svg.replace("currentColor", color).encode())
        self.renderers[key].render(painter, rect.adjusted(2, 2, -2, -2))

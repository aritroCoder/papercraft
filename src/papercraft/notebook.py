"""Library notebooks: typed and handwritten pages that open beside the reader."""

import bisect
import gc
import json
import math
import re
import threading
import time
from dataclasses import replace
from itertools import chain
from pathlib import Path

from PySide6.QtCore import (
    QDate,
    QDateTime,
    QLocale,
    QMarginsF,
    QMimeData,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QColor,
    QFont,
    QFontMetricsF,
    QKeySequence,
    QPageLayout,
    QPageSize,
    QPainter,
    QPainterPath,
    QPalette,
    QPdfWriter,
    QPen,
    QPolygonF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextListFormat,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QTextEdit,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from papercraft import note_math
from papercraft.icons import icon
from papercraft.library import Note
from papercraft.rich_text import MATH_OBJECT
from papercraft.widgets import FlowLayout

PENS = (("Blue pen", "#3569ce"), ("Red pen", "#bd5148"), ("Graphite pen", "#30392b"))
HIGHLIGHTER = "#f4d958"
ERASER = 6
UNTITLED = "Untitled page"
# Lasso selection handles as fractions of its box, and the arrow keys that nudge ink.
HANDLES = [(fx, fy) for fy in (0, 0.5, 1) for fx in (0, 0.5, 1) if (fx, fy) != (0.5, 0.5)]
NUDGES = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}
SPACE = re.compile(r"[ \t\n\r]*")


def page_link(path: str, page: int) -> str:
    """A Markdown-safe link to a zero-based page of a library PDF."""
    url = QUrl.fromLocalFile(path)
    url.setFragment(f"page={page + 1}")
    return url.toEncoded().data().decode()


def parse_page_link(href: str) -> tuple[str, int] | None:
    url = QUrl(href)
    number = url.fragment().removeprefix("page=")
    if not url.isLocalFile() or not url.fragment().startswith("page=") or not number.isdigit():
        return None
    return str(Path(url.toLocalFile())), max(0, int(number) - 1)


def plain_to_markdown(text: str) -> str:
    """Escape legacy plain-text notes so Markdown symbols in them stay literal."""
    document = QTextDocument()
    document.setPlainText(text)
    return document.toMarkdown()


def preview(body: str) -> str:
    for line in body.splitlines():
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"^[\s>#*+-]*(\[[ xX]\]\s*)?", "", line).replace("**", "").replace("\\", "")
        if line.strip():
            return line.strip()
    return ""


def edited(stamp: float) -> str:
    moment = QDateTime.fromSecsSinceEpoch(int(stamp))
    if moment.date() == QDate.currentDate():
        return QLocale().toString(moment.time(), QLocale.FormatType.ShortFormat)
    return QLocale().toString(moment.date(), "d MMM yyyy")


def valid_stroke(stroke: dict) -> bool:
    points = stroke.get("p")
    if not (
        isinstance(stroke.get("c"), str)
        and isinstance(stroke.get("w"), int | float)
        and isinstance(points, list)
        and points
    ):
        return False
    try:
        # Every point has two items, and every item is a number: sum rejects anything else,
        # including strings of length two. Both loops run in C, which matters for big drawings.
        return set(map(len, points)) == {2} and sum(chain.from_iterable(points)) is not None
    except TypeError:
        return False


def parse_strokes(raw: str) -> list[tuple[dict, str]]:
    """Each valid stroke with its stored JSON text; nothing at all if the JSON is malformed.

    Strokes are decoded one at a time, so a background load hands the GIL back to the UI
    thread between them, and their texts spare the saver from encoding them again.
    """
    raw, decode, items = (raw or "[]").strip(), json.JSONDecoder().raw_decode, []
    if raw[:1] != "[" or raw[-1:] != "]":
        return []
    i, last = SPACE.match(raw, 1).end(), len(raw) - 1
    # Big drawings are millions of small lists, which the cyclic GC would rescan many times
    # while they are being created. Freezing then unfreezing moves them straight to the oldest
    # generation, so the young collections that run between UI events don't rescan them either.
    collecting = gc.isenabled()
    gc.disable()
    try:
        while i < last:
            item, end = decode(raw, i)
            if isinstance(item, dict) and valid_stroke(item):
                items.append((item, raw[i:end]))
            i = SPACE.match(raw, end).end()
            if i < last:
                if raw[i] != ",":
                    return []
                i = SPACE.match(raw, i + 1).end()
                if i == last:
                    return []
    except ValueError:
        return []
    finally:
        gc.freeze()
        gc.unfreeze()
        if collecting:
            gc.enable()
    return items if i == last else []


def load_strokes(raw: str) -> list[dict]:
    """Strokes are {c: color, w: width, hl: highlighter, p: [[x, y], ...]}; skip malformed ones."""
    return [stroke for stroke, _text in parse_strokes(raw)]


def stroke_path(points) -> QPainterPath:
    path = QPainterPath(QPointF(*points[0]))
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        path.quadTo(x0, y0, (x0 + x1) / 2, (y0 + y1) / 2)
    path.lineTo(points[-1][0] + (0 if len(points) > 1 else 0.1), points[-1][1])
    return path


def touches(stroke, x, y, radius=ERASER) -> bool:
    reach = radius + stroke["w"] / 2
    points = stroke["p"]
    for (x0, y0), (x1, y1) in zip(points, points[1:] or points, strict=False):
        dx, dy = x1 - x0, y1 - y0
        length = dx * dx + dy * dy
        t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / length)) if length else 0
        if math.hypot(x0 + t * dx - x, y0 + t * dy - y) <= reach:
            return True
    return False


def lassoed(points, lasso: QPolygonF) -> bool:
    """Most of the points fall inside the loop, which is how OneNote's lasso picks strokes."""
    fill = Qt.FillRule.OddEvenFill
    inside = sum(lasso.containsPoint(QPointF(x, y), fill) for x, y in points)
    return inside * 2 > len(points)


def stroke_rect(stroke) -> QRectF:
    xs, ys, pad = [p[0] for p in stroke["p"]], [p[1] for p in stroke["p"]], stroke["w"] / 2
    return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(
        -pad, -pad, pad, pad
    )


def transformed(stroke, transform: QTransform) -> dict:
    """A moved copy: finished strokes are never mutated, as the save and height caches rely on."""
    return dict(stroke, p=[[round(v, 1) for v in transform.map(x, y)] for x, y in stroke["p"]])


class NoteSaver(QObject):
    """Writes note edits on a background thread so large drawings never block the UI.

    Edits queued while a write runs are merged per note, and the next batch is written in one
    transaction, so only each note's latest state reaches the database.
    """

    saved = Signal(int, object, float)
    failed = Signal(int, str)
    encode = json.JSONEncoder(separators=(",", ":")).encode

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library, self.pending, self.writing, self.encoded = library, {}, {}, {}
        self.running, self.lock = False, threading.Condition()

    def save(self, note_id, **values):
        with self.lock:
            self.pending.setdefault(note_id, {}).update(values)
            self.lock.notify_all()
            if not self.running:
                self.running = True
                threading.Thread(target=self.run, name="note-saver", daemon=True).start()

    def wait(self, note_id=None, timeout=15) -> bool:
        """Block until queued edits (to one note, or all) are written; False on timeout."""

        def done():
            if note_id is None:
                return not self.pending and not self.writing
            return note_id not in self.pending and note_id not in self.writing

        with self.lock:
            return self.lock.wait_for(done, timeout)

    def prime(self, items):
        """Reuse the stored JSON of strokes just loaded, instead of encoding them again.

        Only strokes of queued saves keep their cached JSON, so pages that are opened but
        never drawn on don't pile up in memory.
        """
        with self.lock:
            queued = (*self.pending.values(), *self.writing.values())
            inks = [values.get("ink") for values in queued]
        queued = {id(stroke) for ink in inks if isinstance(ink, list) for stroke in ink}
        cache = {key: hit for key, hit in self.encoded.items() if key in queued}
        cache.update((id(stroke), (stroke, text)) for stroke, text in items)
        self.encoded = cache

    def ink_json(self, strokes) -> str:
        # Finished strokes are never mutated, so each is encoded once and reused. Holding the
        # stroke in the cache keeps its id from being recycled for a new stroke.
        cache, parts = {}, []
        for stroke in strokes:
            hit = self.encoded.get(id(stroke))
            text = hit[1] if hit and hit[0] is stroke else self.encode(stroke)
            cache[id(stroke)] = (stroke, text)
            parts.append(text)
        self.encoded = cache
        return f"[{','.join(parts)}]"

    def run(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.running = False
                    return
                self.writing, self.pending = self.pending, {}
            batch = self.writing
            try:
                for values in batch.values():
                    if isinstance(values.get("ink"), list):
                        values["ink"] = self.ink_json(values["ink"])
                with self.library.connect() as db:
                    changed = [
                        note_id
                        for note_id, values in batch.items()
                        if self.library.save_note(note_id, connection=db, **values)
                    ]
            except Exception as error:
                # Keep the edits, newer ones winning, and retry on the next edit or shortly.
                with self.lock:
                    for note_id, values in batch.items():
                        self.pending[note_id] = values | self.pending.get(note_id, {})
                    self.writing = {}
                    self.lock.notify_all()
                for note_id in batch:
                    self.failed.emit(note_id, str(error))
                with self.lock:
                    self.lock.wait(2)
                continue
            stamp = time.time()
            with self.lock:
                self.writing = {}
                self.lock.notify_all()
            for note_id in changed:
                self.saved.emit(note_id, batch[note_id], stamp)


class InkLayer(QWidget):
    """Transparent drawing surface over the note text; mouse-transparent while typing.

    The lasso selects strokes and whole paragraphs, like OneNote's. Ink moves and resizes
    freely, but text flows top to bottom, so a selection with paragraphs drops into the
    nearest gap between the others, and the ink over each paragraph travels with it.
    """

    changed = Signal()

    def __init__(self, parent, text):
        super().__init__(parent)
        self.text = text
        self.strokes, self.history, self.current, self.shapes = [], [], None, {}
        self.selected, self.blocks, self.ink_box = [], [], QRectF()
        self.lasso, self.drag, self.ghosts, self.transform = None, None, [], QTransform()
        self.color = PENS[0][1]
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Drawing layer")
        self.set_tool("type")

    def set_tool(self, tool, color=None):
        self.tool, self.color = tool, color or self.color
        self.deselect()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, tool == "type")
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if tool == "erase" else Qt.CursorShape.CrossCursor
        )

    def load(self, strokes):
        self.strokes, self.history, self.current, self.shapes = strokes, [], None, {}
        self.deselect()

    def shape(self, stroke) -> list:
        """[stroke, painted bounds, path or None until first painted, ink bottom] for a stroke.

        Finished strokes never change, so theirs are kept until the next load. Holding the
        stroke keeps its id from being recycled for a new one.
        """
        if hit := self.shapes.get(id(stroke)):
            return hit
        # Antialiasing and a dot's 0.1 px tail reach past the pen; padding also keeps
        # zero-width strokes from having empty bounds.
        bottom = max(p[1] for p in stroke["p"]) + stroke["w"]
        hit = [stroke, stroke_rect(stroke).adjusted(-2, -2, 2, 2), None, bottom]
        if stroke is not self.current:
            self.shapes[id(stroke)] = hit
        return hit

    def repaint_rect(self, rect):
        # Antialiasing reaches past the pen.
        self.update(rect.toAlignedRect().adjusted(-2, -2, 2, 2))

    def set_selection(self, strokes=(), blocks=()):
        self.selected, self.blocks, self.ink_box = list(strokes), list(blocks), QRectF()
        for stroke in self.selected:
            self.ink_box = self.ink_box.united(stroke_rect(stroke))
        self.update()

    def deselect(self):
        self.lasso, self.drag, self.ghosts, self.transform = None, None, [], QTransform()
        self.set_selection()

    def block_rect(self, block) -> QRectF:
        lines, rect = block.layout(), QRectF()
        for i in range(lines.lineCount()):
            rect = rect.united(lines.lineAt(i).naturalTextRect().translated(lines.position()))
        return rect

    def select(self, lasso):
        blocks, blanks, block = [], None, self.text.document().begin()
        while block.isValid():
            lines, origin = block.layout(), block.layout().position()
            rects = [lines.lineAt(i).naturalTextRect() for i in range(lines.lineCount())]
            centers = [(r.center().x() + origin.x(), r.center().y() + origin.y()) for r in rects]
            # Blank paragraphs only join between selected ones, so ink drawn over empty lines
            # still moves freely, and the spacing between selected paragraphs moves with them.
            if not block.text().strip():
                if blanks is not None:
                    blanks.append(block)
            elif centers and lassoed(centers, lasso):
                blocks += (blanks or []) + [block]
                blanks = []
            else:
                blanks = None
            block = block.next()
        self.set_selection([s for s in self.strokes if lassoed(s["p"], lasso)], blocks)

    def box(self) -> QRectF:
        rect = self.ink_box
        for block in self.blocks:
            rect = rect.united(self.block_rect(block))
        return rect.adjusted(-6, -6, 6, 6)

    def handle_at(self, point):
        """The resize handle under the point; only ink resizes, text keeps its size."""
        if self.blocks or not self.selected:
            return None
        box = self.box()
        distance, handle = min(
            (
                math.hypot(
                    box.left() + fx * box.width() - point.x(),
                    box.top() + fy * box.height() - point.y(),
                ),
                (fx, fy),
            )
            for fx, fy in HANDLES
        )
        return handle if distance <= 7 else None

    def dragged(self, point) -> QTransform:
        start, handle, box = self.drag
        if not handle:
            dx = 0 if self.blocks else point.x() - start.x()
            return QTransform.fromTranslate(dx, point.y() - start.y())
        # Scale away from the opposite handle: corners keep proportions, sides stretch one way.
        (fx, fy), width, height = handle, box.width(), box.height()
        ax, ay = box.left() + (1 - fx) * width, box.top() + (1 - fy) * height
        hx, hy = box.left() + fx * width, box.top() + fy * height
        # The handle follows the pointer from wherever on it the press landed.
        px, py = hx + point.x() - start.x(), hy + point.y() - start.y()
        sx = 1 if fx == 0.5 else (px - ax) / (hx - ax)
        sy = 1 if fy == 0.5 else (py - ay) / (hy - ay)
        if fx != 0.5 and fy != 0.5:
            sx = sy = max(sx, sy)
        sx, sy = max(sx, 0.05), max(sy, 0.05)
        return QTransform(sx, 0, 0, sy, ax * (1 - sx), ay * (1 - sy))

    def slot(self, dy):
        """The paragraph the selected ones would drop before, or None for the end."""
        document = self.text.document()
        layout, chosen = document.documentLayout(), {b.blockNumber() for b in self.blocks}
        top = layout.blockBoundingRect(self.blocks[0]).top() + dy
        # Measured as if the selection were already lifted out of the text.
        removed, block = 0, document.begin()
        while block.isValid():
            rect = layout.blockBoundingRect(block)
            if block.blockNumber() in chosen:
                removed += rect.height()
            elif rect.center().y() - removed > top:
                return block
            block = block.next()
        return None

    def commit(self):
        transform, self.drag, self.ghosts, self.transform = self.transform, None, [], QTransform()
        if transform.isIdentity():
            self.update()
        elif self.blocks:
            self.relocate(self.slot(transform.dy()))
        else:
            self.apply(transform)

    def apply(self, transform):
        self.history.append((self.strokes, None))
        moved = {id(s): transformed(s, transform) for s in self.selected}
        self.strokes = [moved.get(id(s), s) for s in self.strokes]
        self.set_selection(moved.values())
        self.changed.emit()

    def delete(self):
        if self.blocks:
            return self.relocate(None, delete=True)
        self.history.append((self.strokes, None))
        gone = {id(s) for s in self.selected}
        self.strokes = [s for s in self.strokes if id(s) not in gone]
        self.set_selection()
        self.changed.emit()

    def relocate(self, target, delete=False):
        """Move the selected paragraphs before target (None: to the end), or delete them.

        Text and ink change in one undo step, and the ink over the other paragraphs
        follows them, so annotations stay on their text.
        """
        document = self.text.document()
        layout, numbers = document.documentLayout(), [b.blockNumber() for b in self.blocks]
        end = target.blockNumber() if target is not None else document.blockCount()
        kept, block = [], document.begin()
        while block.isValid():
            if block.blockNumber() not in numbers:
                kept.append((QTextCursor(block), layout.blockBoundingRect(block)))
            block = block.next()
        others = [c.blockNumber() for c, _rect in kept]
        order = [n for n in others if n < end] + numbers + [n for n in others if n >= end]
        if not delete and order == sorted(order):
            return self.update()
        lifted = [layout.blockBoundingRect(b) for b in self.blocks]
        cursor, keep = QTextCursor(document), QTextCursor.MoveMode.KeepAnchor
        cursor.beginEditBlock()
        # A blank first paragraph, removed again below, puts a separator before every
        # paragraph, so each one moves with its own heading, list, or checkbox format.
        cursor.insertBlock()
        spans = []
        for n in numbers:
            block = document.findBlockByNumber(n + 1)
            spans.append((block.position() - 1, block.position() + block.length() - 1))
        drop = QTextCursor(document)
        if target is None:
            drop.movePosition(QTextCursor.MoveOperation.End)
        else:
            drop.setPosition(document.findBlockByNumber(end + 1).position() - 1)
        fragments = []
        for start, stop in spans:
            cursor.setPosition(start)
            cursor.setPosition(stop, keep)
            fragments.append(cursor.selection())
        for start, stop in reversed(spans):
            cursor.setPosition(start)
            cursor.setPosition(stop, keep)
            cursor.removeSelectedText()
        landing = drop.position()
        for fragment in [] if delete else fragments:
            drop.insertFragment(fragment)
        cursor.setPosition(0)
        cursor.deleteChar()
        cursor.endEditBlock()
        moved = []
        if not delete:
            moved = [document.findBlock(landing)]
            while len(moved) < len(numbers):
                moved.append(moved[-1].next())
        lifts = [
            layout.blockBoundingRect(b).top() - r.top() for b, r in zip(moved, lifted, strict=False)
        ]
        shifts = [layout.blockBoundingRect(c.block()).top() - r.top() for c, r in kept]
        kept = [rect for _cursor, rect in kept]
        kept_tops, lifted_tops = [r.top() for r in kept], [r.top() for r in lifted]

        def offset(stroke, tops, rects, offsets, default=0):
            """How far the paragraph under the stroke's middle moved."""
            ys = [p[1] for p in stroke["p"]]
            middle = (min(ys) + max(ys)) / 2
            i = bisect.bisect_right(tops, middle) - 1
            return offsets[i] if i >= 0 and middle < rects[i].bottom() else default

        chosen, strokes, selected = {id(s) for s in self.selected}, [], []
        for stroke in self.strokes:
            picked = id(stroke) in chosen
            if picked and delete:
                continue
            if picked:
                dy = offset(stroke, lifted_tops, lifted, lifts, lifts[0])
            else:
                dy = offset(stroke, kept_tops, kept, shifts)
            if dy:
                stroke = transformed(stroke, QTransform.fromTranslate(0, dy))
            strokes.append(stroke)
            if picked:
                selected.append(stroke)
        self.history.append((self.strokes, document.availableUndoSteps()))
        self.strokes = strokes
        self.set_selection(selected, moved)
        self.changed.emit()

    def snapshot(self) -> list[dict]:
        """The strokes as they are now; only the one being drawn still changes, so it is copied."""
        return [dict(s, p=list(s["p"])) if s is self.current else s for s in self.strokes]

    def bottom(self) -> float:
        return max([0, *(self.shape(s)[3] for s in self.strokes)])

    def undo_move(self) -> bool:
        """Undo the latest ink edit when the text's latest edit is a lasso move it made.

        Ink edits made after that move are newer than any text edit, so they go first.
        """
        depth = self.text.document().availableUndoSteps()
        if any(steps == depth for _strokes, steps in self.history):
            self.undo()
            return True
        return False

    def undo(self):
        if self.history:
            self.strokes, steps = self.history.pop()
            # A lasso move of text undoes its text edit too, unless typing has come since.
            document = self.text.document()
            if steps is not None and steps == document.availableUndoSteps():
                document.undo()
            self.deselect()
            self.changed.emit()

    def erase(self, point):
        # Only strokes whose bounds are within reach get the exact, per-segment test.
        x, y, kept, gone = point.x(), point.y(), [], QRectF()
        for stroke in self.strokes:
            bounds = self.shape(stroke)[1]
            reach = bounds.adjusted(-ERASER, -ERASER, ERASER, ERASER)
            if reach.contains(point) and touches(stroke, x, y, ERASER):
                gone = gone.united(bounds)
            else:
                kept.append(stroke)
        if not gone.isNull():
            self.strokes = kept
            self.update(gone.toAlignedRect())

    def paintEvent(self, event):
        painter = QPainter(self)
        self.paint(painter, QRectF(event.rect()))
        self.paint_selection(painter)

    def paint_selection(self, painter):
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        accent = self.palette().color(QPalette.ColorRole.Highlight)
        dashed = QPen(accent, 1.2, Qt.PenStyle.DashLine)
        if self.lasso is not None:
            painter.setPen(dashed)
            painter.drawPolyline(self.lasso)
        if not (self.selected or self.blocks):
            return
        tint = QColor(accent)
        tint.setAlpha(40)
        for block in self.blocks:
            painter.fillRect(self.block_rect(block), tint)
        if self.ghosts:
            painter.setOpacity(0.8)
            for rect, pixmap in self.ghosts:
                painter.drawPixmap(QPointF(rect.left(), rect.top() + self.transform.dy()), pixmap)
            painter.setOpacity(1)
            target, layout = self.slot(self.transform.dy()), self.text.document().documentLayout()
            last = layout.blockBoundingRect(self.text.document().lastBlock()).bottom()
            y = layout.blockBoundingRect(target).top() if target is not None else last
            painter.setPen(QPen(accent, 2))
            painter.drawLine(QPointF(16, y), QPointF(self.width() - 16, y))
        box = self.transform.mapRect(self.box())
        painter.setPen(dashed)
        painter.drawRect(box)
        if not self.blocks:
            painter.setPen(QPen(accent, 1.2))
            painter.setBrush(self.palette().color(QPalette.ColorRole.Base))
            for fx, fy in HANDLES:
                center = QPointF(box.left() + fx * box.width(), box.top() + fy * box.height())
                painter.drawEllipse(center, 4, 4)

    def paint(self, painter, area=None):
        """Draw the strokes that meet area, or all of them."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        moving = {id(s) for s in self.selected} if self.drag else set()
        for stroke in self.strokes:
            # Strokes being dragged are drawn transformed, so their cached shape doesn't apply.
            shape = None if id(stroke) in moving else self.shape(stroke)
            if shape and area is not None and not shape[1].intersects(area):
                continue
            if shape and shape[2] is None:
                shape[2] = stroke_path(stroke["p"])
            color = QColor(stroke["c"])
            highlighter = bool(stroke.get("hl"))
            if highlighter:
                # Translucent as well as multiplied, so text stays readable on any backend.
                color.setAlpha(140)
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_Multiply
                if highlighter
                else QPainter.CompositionMode.CompositionMode_SourceOver
            )
            painter.setPen(
                QPen(
                    color,
                    stroke["w"],
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            if shape:
                painter.drawPath(shape[2])
            else:
                painter.drawPath(stroke_path([self.transform.map(x, y) for x, y in stroke["p"]]))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = event.position()
        if self.tool == "lasso":
            handle = self.handle_at(point)
            if handle or (self.selected or self.blocks) and self.box().contains(point):
                self.drag = (point, handle, self.box())
                rects = [self.block_rect(b).toAlignedRect() for b in self.blocks]
                self.ghosts = [(r, self.text.viewport().grab(r)) for r in rects]
            else:
                self.deselect()
                self.lasso = QPolygonF([point])
            return self.update()
        self.history.append((list(self.strokes), None))
        if self.tool == "erase":
            self.erase(point)
            return
        highlighter = self.tool == "highlight"
        self.current = {
            "c": HIGHLIGHTER if highlighter else self.color,
            "w": 16 if highlighter else 2.2,
            "p": [[round(point.x(), 1), round(point.y(), 1)]],
        }
        if highlighter:
            self.current["hl"] = True
        self.strokes.append(self.current)
        self.repaint_rect(stroke_rect(self.current))

    def mouseMoveEvent(self, event):
        point, pressed = event.position(), event.buttons() & Qt.MouseButton.LeftButton
        if self.tool == "lasso" and pressed and (self.lasso is not None or self.drag):
            if self.lasso is not None:
                self.lasso.append(point)
            else:
                self.transform = self.dragged(point)
            return self.update()
        if self.tool == "lasso":
            handle = self.handle_at(point)
            if handle:
                fx, fy = handle
                shape = (
                    Qt.CursorShape.SizeVerCursor
                    if fx == 0.5
                    else Qt.CursorShape.SizeHorCursor
                    if fy == 0.5
                    else Qt.CursorShape.SizeFDiagCursor
                    if fx == fy
                    else Qt.CursorShape.SizeBDiagCursor
                )
            elif (self.selected or self.blocks) and self.box().contains(point):
                shape = Qt.CursorShape.SizeAllCursor
            else:
                shape = Qt.CursorShape.CrossCursor
            return self.setCursor(shape)
        if not pressed:
            return
        if self.tool == "erase":
            self.erase(point)
        elif self.current:
            x, y = self.current["p"][-1]
            if math.hypot(point.x() - x, point.y() - y) >= 1.5:
                self.current["p"].append([round(point.x(), 1), round(point.y(), 1)])
                # A new point only reshapes the path around the last three points.
                self.repaint_rect(stroke_rect(dict(self.current, p=self.current["p"][-3:])))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.tool == "lasso":
            if self.lasso is not None:
                lasso, self.lasso = self.lasso, None
                self.select(lasso)
            elif self.drag:
                self.transform = self.dragged(event.position())
                self.commit()
            return
        if not self.history:
            return
        if self.history[-1][0] == self.strokes:
            self.history.pop()
        else:
            self.changed.emit()
        self.current = None

    def keyPressEvent(self, event):
        key, step = event.key(), 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
        elif (self.selected or self.blocks) and key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete()
        elif (self.selected or self.blocks) and key == Qt.Key.Key_Escape:
            self.deselect()
        elif self.selected and not self.blocks and key in NUDGES:
            dx, dy = NUDGES[key]
            self.apply(QTransform.fromTranslate(dx * step, dy * step))
        else:
            super().keyPressEvent(event)


class NoteText(QTextEdit):
    link_clicked = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("noteText")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setPlaceholderText("Start typing, or pick a pen to draw…")
        self.setAccessibleName("Note text")
        self.document().setDocumentMargin(22)
        self.math = note_math.MathObjects(self)
        self.document().documentLayout().registerHandler(MATH_OBJECT, self.math)
        self.math_timer = QTimer(self, singleShot=True, interval=0)
        self.math_timer.timeout.connect(self.render_math)
        self.document().contentsChanged.connect(self.math_timer.start)
        self.cursorPositionChanged.connect(self.math_timer.start)
        self.rendering = False
        self.paired_undo = lambda: False

    def render_math(self, everywhere=False):
        """Show equations rendered, except the one being edited at the caret."""
        if self.rendering:
            return
        self.rendering = True
        try:
            caret = None if everywhere else self.textCursor().position()
            invalid = note_math.collapse_all(self.document(), caret)
        finally:
            self.rendering = False
        selections = []
        for cursor in invalid:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = cursor
            selection.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            selection.format.setUnderlineColor(QColor("#c0392b"))
            selections.append(selection)
        self.setExtraSelections(selections)

    def math_at(self, point) -> int | None:
        caret = self.cursorForPosition(point).position()
        for position in (caret - 1, caret):
            cursor = QTextCursor(self.document())
            cursor.setPosition(max(0, position))
            left = self.cursorRect(cursor).left()
            if not cursor.movePosition(
                QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor
            ):
                continue
            if cursor.charFormat().objectType() == MATH_OBJECT and position >= 0:
                cursor.clearSelection()
                if left <= point.x() <= self.cursorRect(cursor).left():
                    return position
        return None

    def is_math(self, position) -> bool:
        if not 0 <= position < self.document().characterCount() - 1:
            return False
        cursor = QTextCursor(self.document())
        cursor.setPosition(position + 1)
        return cursor.charFormat().objectType() == MATH_OBJECT

    def edit_math(self, position, at_end=False):
        length, closing = note_math.expand(self.document(), position)
        cursor = self.textCursor()
        cursor.setPosition(position + (length if at_end else length - closing))
        self.setTextCursor(cursor)

    def undo(self):
        if not self.paired_undo():
            super().undo()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo):
            return self.undo()
        caret = self.textCursor()
        if not caret.hasSelection() and event.key() == Qt.Key.Key_Backspace:
            if self.is_math(caret.position() - 1):
                return self.edit_math(caret.position() - 1, at_end=True)
        if not caret.hasSelection() and event.key() == Qt.Key.Key_Delete:
            if self.is_math(caret.position()):
                self.edit_math(caret.position())
                cursor = self.textCursor()
                cursor.setPosition(caret.position())
                return self.setTextCursor(cursor)
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.render_math(everywhere=True)

    def createMimeDataFromSelection(self):
        document = QTextDocument()
        QTextCursor(document).insertFragment(self.textCursor().selection())
        note_math.expand_all(document, "\n")
        mime = QMimeData()
        mime.setText(document.toPlainText())
        mime.setHtml(document.toHtml())
        mime.setData("text/markdown", document.toMarkdown().encode())
        return mime

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor
            if self.anchorAt(event.position().toPoint())
            else Qt.CursorShape.IBeamCursor
        )

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            position = self.math_at(event.position().toPoint())
            if position is not None:
                return self.edit_math(position)
        href = self.anchorAt(event.position().toPoint())
        if href and event.button() == Qt.MouseButton.LeftButton:
            if not self.textCursor().hasSelection():
                self.link_clicked.emit(href)

    def wheelEvent(self, event):
        event.ignore()


class InkPage(QScrollArea):
    """One scrolling page: auto-height text with an ink overlay that can extend below it."""

    # ponytail: ink uses absolute page coordinates, so reflowing text (narrower pane, edits
    # above a drawing) can drift away from strokes. Anchoring strokes to blocks fixes this.

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas = QWidget(objectName="noteCanvas")
        self.canvas.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.text = NoteText(self.canvas)
        self.ink = InkLayer(self.canvas, self.text)
        # Growing the page then repaints only the new strip, not every stroke on screen.
        for widget in self.canvas, self.ink:
            widget.setAttribute(Qt.WidgetAttribute.WA_StaticContents)
        self.text.paired_undo = self.ink.undo_move
        self.setWidget(self.canvas)
        self.text.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.text.cursorPositionChanged.connect(self.reveal_cursor)
        self.ink.changed.connect(self.fit)

    def fit(self, *_args):
        width, visible = self.viewport().width(), self.viewport().height()
        document = self.text.document()
        if document.textWidth() != width:
            # Even an unchanged width relays out and repaints the text, and with it all ink.
            document.setTextWidth(width)
        text_height = math.ceil(document.size().height())
        height = max(visible, text_height + 80, math.ceil(self.ink.bottom()) + 240)
        self.text.setGeometry(0, 0, width, max(text_height, visible))
        self.ink.setGeometry(0, 0, width, height)
        self.canvas.setMinimumHeight(height)

    def write_pdf(self, path, title) -> str | None:
        """Print the page to A4 and return an error, if any.

        Typed pages reflow to the paper width. Pages with ink keep their on-screen layout,
        scaled down to fit, because strokes are positioned against that layout.
        """
        writer = QPdfWriter(path)
        writer.setTitle(title)
        writer.setCreator("Papercraft")
        writer.setResolution(96)
        writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        writer.setPageMargins(QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter)
        page = writer.pageLayout().paintRectPixels(writer.resolution())
        self.text.render_math(everywhere=True)
        source = self.text.document()
        width = source.textWidth() if self.ink.strokes else page.width()
        scale = min(1, page.width() / width)
        document = source.clone()
        document.documentLayout().registerHandler(MATH_OBJECT, self.text.math)
        document.setDefaultFont(source.defaultFont())
        document.setDocumentMargin(source.documentMargin())
        document.setTextWidth(width)
        painter = QPainter()
        if not painter.begin(writer):
            return "the file could not be written"
        self.text.math.print_color = "#000000"
        try:
            heading = QFont(document.defaultFont())
            heading.setPixelSize(round(QFontMetricsF(heading).height() * 1.4))
            heading.setBold(True)
            margin, full_width = document.documentMargin(), page.width() / scale
            title_rect = QFontMetricsF(heading).boundingRect(
                QRectF(margin, 0, full_width - 2 * margin, 1e6), Qt.TextFlag.TextWordWrap, title
            )
            title_height = title_rect.height() + margin
            total = title_height + max(document.size().height(), self.ink.bottom())
            layout = document.documentLayout()
            breaks, block = [], document.begin()
            while block.isValid():
                # A block is drawn whenever its rect, spacing included, meets the page, so a
                # break after its last line goes below that spacing to keep it off the next page.
                rect, lines = layout.blockBoundingRect(block), block.layout()
                breaks += [
                    title_height + rect.top() + lines.lineAt(i).rect().bottom()
                    for i in range(lines.lineCount() - 1)
                ] + [title_height + rect.bottom()]
                block = block.next()
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.ColorRole.Text, QColor("#000000"))
            top = 0.0
            while True:
                limit = top + page.height() / scale
                # Cut between text lines so no line is split across pages.
                bottom = (
                    limit
                    if limit >= total
                    else max((y for y in breaks if top < y <= limit), default=limit)
                )
                painter.save()
                painter.scale(scale, scale)
                painter.translate(0, -top)
                painter.setClipRect(QRectF(0, top, full_width, bottom - top))
                if not top:
                    painter.setFont(heading)
                    painter.setPen(QColor("#000000"))
                    painter.drawText(title_rect, Qt.TextFlag.TextWordWrap, title)
                painter.translate(0, title_height)
                # Inset, as blocks that only touch the clip's edge are drawn too.
                context.clip = QRectF(0, top - title_height + 0.5, full_width, bottom - top - 1)
                layout.draw(painter, context)
                self.ink.paint(painter)
                painter.restore()
                top = bottom
                if top >= total:
                    break
                writer.newPage()
        finally:
            self.text.math.print_color = None
            painter.end()
        return None

    def reveal_cursor(self):
        if self.text.hasFocus():
            rect = self.text.cursorRect()
            self.ensureVisible(rect.center().x(), rect.center().y(), 0, rect.height() + 24)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class NotePane(QFrame):
    """The open notebook page. Its header owns placement: beside the paper or expanded."""

    placement_requested = Signal(bool)
    close_requested = Signal()
    link_activated = Signal(str)
    ink_parsed = Signal(int, object)

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.setObjectName("notePane")
        self.setMinimumWidth(300)
        self.library, self.note, self.dirty, self.loading = library, None, set(), False
        self.ink_load = 0
        self.ink_parsed.connect(self.ink_loaded)
        self.saver = NoteSaver(library, self)
        self.saver.saved.connect(self.written)
        self.saver.failed.connect(self.write_failed)
        self.link_target = lambda: None
        self.timer = QTimer(self, singleShot=True, interval=500)
        self.timer.timeout.connect(self.flush)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QVBoxLayout()
        header.setContentsMargins(22, 10, 12, 4)
        header.setSpacing(2)
        row = QHBoxLayout()
        self.section = QLabel(objectName="sectionLabel")
        self.section.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.section, 1)
        self.export = QToolButton(objectName="iconButton")
        self.export.setToolTip("Export note as PDF")
        self.export.setAccessibleName("Export note as PDF")
        self.export.clicked.connect(self.export_pdf)
        row.addWidget(self.export)
        self.shrink = QToolButton(objectName="iconButton")
        self.shrink.setToolTip("Shrink note beside the paper")
        self.shrink.setAccessibleName("Shrink note beside the paper")
        self.shrink.clicked.connect(lambda: self.placement_requested.emit(False))
        row.addWidget(self.shrink)
        self.expand = QToolButton(objectName="iconButton")
        self.expand.setToolTip("Expand note to the reading area")
        self.expand.setAccessibleName("Expand note to the reading area")
        self.expand.clicked.connect(lambda: self.placement_requested.emit(True))
        row.addWidget(self.expand)
        self.close_button = QToolButton(objectName="iconButton")
        self.close_button.setToolTip("Close note")
        self.close_button.setAccessibleName("Close note")
        self.close_button.clicked.connect(self.close_requested)
        row.addWidget(self.close_button)
        header.addLayout(row)
        self.title = QLineEdit(objectName="noteTitle")
        self.title.setPlaceholderText(UNTITLED)
        self.title.setAccessibleName("Note title")
        self.title.textEdited.connect(lambda: self.mark("title"))
        self.title.returnPressed.connect(lambda: self.page.text.setFocus())
        header.addWidget(self.title)
        self.meta = QLabel()
        self.meta.setProperty("muted", True)
        header.addWidget(self.meta)
        layout.addLayout(header)
        self.page = InkPage()
        self.page.text.document().contentsChanged.connect(lambda: self.mark("body"))
        self.page.ink.changed.connect(lambda: self.mark("ink"))
        self.page.text.link_clicked.connect(self.link_activated)
        self.page.text.currentCharFormatChanged.connect(
            lambda fmt: self.bold.setChecked(fmt.fontWeight() >= QFont.Weight.Bold.value)
        )
        layout.addWidget(self.page, 1)
        toolbar = QFrame(objectName="noteToolbar")
        toolbar.setAccessibleName("Note tools")
        flow = FlowLayout(toolbar, spacing=3)
        flow.setContentsMargins(12, 6, 12, 6)
        self.tools, self.buttons = QButtonGroup(self), {}
        specs = [
            ("type", "Type text", None),
            ("bold", "Bold", None),
            ("list", "Bulleted list", None),
            ("checklist", "Checklist", None),
            ("link", "Link the reader's current page", None),
            ("math", "Equation: type $…$ inline or $$…$$ on its own line", None),
            ("lasso", "Lasso select: circle ink or text, then drag, resize, or delete it", None),
        ]
        specs += [(f"pen{i}", name, color) for i, (name, color) in enumerate(PENS)]
        specs += [(key, key.title(), None) for key in ("highlight", "erase", "undo")]
        for key, name, color in specs:
            button = QPushButton()
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(32, 30)
            if color:
                button.setIcon(icon("color", color))
            if key in {"type", "lasso", "highlight", "erase"} or color:
                button.setCheckable(True)
                self.tools.addButton(button)
                button.clicked.connect(lambda _c=False, k=key: self.set_tool(k))
            self.buttons[key] = button
            flow.addWidget(button)
        self.bold = self.buttons["bold"]
        self.bold.setCheckable(True)
        self.bold.clicked.connect(self.toggle_bold)
        self.buttons["list"].clicked.connect(lambda: self.toggle_list(checklist=False))
        self.buttons["checklist"].clicked.connect(lambda: self.toggle_list(checklist=True))
        self.buttons["link"].clicked.connect(self.insert_page_link)
        self.buttons["math"].clicked.connect(self.insert_math)
        self.buttons["undo"].clicked.connect(self.undo)
        layout.addWidget(toolbar)
        self.set_tool("type", focus=False)
        self.set_placement(False)

    def set_theme(self, theme):
        self.export.setIcon(icon("export", theme.muted))
        self.expand.setIcon(icon("expand", theme.muted))
        self.shrink.setIcon(icon("shrink", theme.muted))
        self.close_button.setIcon(icon("close", theme.muted))
        keys = ("type", "bold", "list", "checklist", "link", "math", "lasso", "highlight")
        keys += ("erase", "undo")
        for key in keys:
            self.buttons[key].setIcon(icon(key, theme.accent if key == "type" else theme.ink))

    def set_placement(self, expanded: bool):
        self.shrink.setVisible(expanded)
        self.expand.setVisible(not expanded)

    def open(self, note: Note):
        self.flush()
        self.note, self.loading = note, True
        self.title.setText(note.title)
        self.section.setText(note.section.upper())
        # Qt's Markdown writer leaves "<" unescaped, so typed tag-like text must stay literal.
        features = QTextDocument.MarkdownFeature
        self.page.text.document().setMarkdown(
            note.body, features.MarkdownDialectGitHub | features.MarkdownNoHTML
        )
        self.page.text.document().setDocumentMargin(22)
        self.page.text.render_math(everywhere=True)
        self.page.text.document().clearUndoRedoStacks()
        self.ink_load += 1
        if len(note.ink) < 100_000:
            self.ink_loaded(self.ink_load, parse_strokes(note.ink))
        else:
            # Drawing and export wait for a big drawing to load in the background, so a
            # half-loaded page can never be saved over the real one.
            self.page.ink.load([])
            self.page.ink.setEnabled(False)
            self.export.setEnabled(False)
            number, raw = self.ink_load, note.ink
            threading.Thread(
                target=lambda: self.ink_parsed.emit(number, parse_strokes(raw)),
                name="ink-loader",
                daemon=True,
            ).start()
        self.loading = False
        self.dirty.clear()
        self.meta.setText(f"Edited {edited(note.updated)}")
        self.page.verticalScrollBar().setValue(0)
        self.page.fit()

    def ink_loaded(self, number, items):
        if number == self.ink_load:
            self.page.ink.load([stroke for stroke, _text in items])
            self.saver.prime(items)
            self.page.ink.setEnabled(True)
            self.export.setEnabled(True)
            self.page.fit()

    def refresh(self):
        """Pick up section or title changes made from the sidebar."""
        if self.note and (note := self.library.note(self.note.id)):
            self.note = note
            self.section.setText(note.section.upper())

    def mark(self, part):
        if not self.loading and self.note:
            self.dirty.add(part)
            self.timer.start()

    def flush(self):
        """Queue the unsaved parts for the background writer; this never waits on the database."""
        self.timer.stop()
        if not self.note or not self.dirty:
            return
        values = {}
        if "title" in self.dirty:
            values["title"] = self.title.text().strip() or UNTITLED
        if "body" in self.dirty:
            values["body"] = note_math.to_markdown(self.page.text.document())
        if "ink" in self.dirty:
            values["ink"] = self.page.ink.snapshot()
        self.saver.save(self.note.id, **values)
        self.dirty.clear()

    def written(self, note_id, values, stamp):
        if self.note and self.note.id == note_id:
            self.note = replace(self.note, **values, updated=stamp)
            self.meta.setText(f"Edited {edited(stamp)}")

    def write_failed(self, note_id, error):
        if self.note and self.note.id == note_id:
            self.meta.setText(f"Not saved yet, retrying: {error}")

    def export_pdf(self):
        if not self.note:
            return
        self.flush()
        title = self.title.text().strip() or UNTITLED
        name = re.sub(r'[\\/:*?"<>|]+', " ", title).strip() or UNTITLED
        target, _ = QFileDialog.getSaveFileName(
            self, "Export note as PDF", str(Path(self.note.root) / f"{name}.pdf"), "PDF (*.pdf)"
        )
        if target:
            error = self.page.write_pdf(target, title)
            self.meta.setText(
                f"Not exported: {error}" if error else f"Exported {Path(target).name}"
            )

    def release(self):
        self.flush()
        self.note = None

    def discard(self):
        self.timer.stop()
        self.dirty.clear()
        self.note = None

    def set_tool(self, key, focus=True):
        self.buttons[key].setChecked(True)
        tool = "pen" if key.startswith("pen") else key
        color = PENS[int(key[3:])][1] if tool == "pen" else None
        self.page.ink.set_tool(tool, color)
        if focus:
            (self.page.text if tool == "type" else self.page.ink).setFocus()

    def undo(self):
        if self.page.ink.tool == "type":
            self.page.text.undo()
        else:
            self.page.ink.undo()

    def toggle_bold(self):
        self.set_tool("type")
        fmt = QTextCharFormat()
        bold = self.page.text.fontWeight() >= QFont.Weight.Bold.value
        fmt.setFontWeight((QFont.Weight.Normal if bold else QFont.Weight.Bold).value)
        self.page.text.mergeCurrentCharFormat(fmt)

    def toggle_list(self, checklist: bool):
        self.set_tool("type")
        cursor = self.page.text.textCursor()
        document = self.page.text.document()
        block = document.findBlock(cursor.selectionStart())
        last = document.findBlock(cursor.selectionEnd())
        unchecked = QTextBlockFormat.MarkerType.Unchecked
        none = QTextBlockFormat.MarkerType.NoMarker
        is_checklist = cursor.blockFormat().marker() != none
        remove = cursor.currentList() is not None and is_checklist == checklist
        cursor.beginEditBlock()
        if not remove and cursor.currentList() is None:
            cursor.createList(QTextListFormat.Style.ListDisc)
        while block.isValid():
            if remove and block.textList():
                block.textList().remove(block)
            fmt = block.blockFormat()
            if remove:
                fmt.setIndent(0)
            fmt.setMarker(unchecked if checklist and not remove else none)
            QTextCursor(block).setBlockFormat(fmt)
            if block == last:
                break
            block = block.next()
        cursor.endEditBlock()

    def insert_page_link(self):
        target = self.link_target()
        button = self.buttons["link"]
        if not target:
            QToolTip.showText(
                button.mapToGlobal(button.rect().topLeft()),
                "Open a paper in the reader to link its current page.",
                button,
            )
            return
        path, page, text = target
        self.set_tool("type")
        cursor = self.page.text.textCursor()
        plain = cursor.charFormat()
        link = QTextCharFormat(plain)
        link.setAnchor(True)
        link.setAnchorHref(page_link(path, page))
        link.setForeground(QApplication.palette().link())
        link.setFontUnderline(True)
        cursor.insertText(text, link)
        cursor.insertText(" ", plain)
        self.page.text.setTextCursor(cursor)

    def insert_math(self):
        """Wrap the selection as an equation, or start an empty one at the caret."""
        self.set_tool("type")
        text = self.page.text
        cursor = text.textCursor()
        source = cursor.selectedText().strip()
        cursor.insertText(f"${source}$" if source else "$$")
        if not source:
            cursor.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
        text.setTextCursor(cursor)
        if source:
            text.render_math(everywhere=True)


class NoteDelegate(QStyledItemDelegate):
    """Section headers and page rows in the sidebar, drawn like the paper list."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def sizeHint(self, option, index):
        return QSize(200, 30 if isinstance(index.data(Qt.ItemDataRole.UserRole), str) else 56)

    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole)
        theme = self.window.theme
        ink = QColor(theme.sidebar_ink or theme.ink)
        muted = QColor(theme.sidebar_muted or theme.muted)
        font = QFont(self.window.search.font())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if isinstance(data, str):
            font.setPixelSize(10)
            font.setWeight(QFont.Weight.DemiBold)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
            painter.setFont(font)
            painter.setPen(muted)
            rect = option.rect.adjusted(4, 8, -4, 0)
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(
                    data.upper(), Qt.TextElideMode.ElideRight, rect.width()
                ),
            )
            painter.restore()
            return
        rect = option.rect.adjusted(2, 2, -2, -2)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.selection))
            painter.drawRoundedRect(rect, theme.radius, theme.radius)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(QColor(theme.sidebar_muted or theme.accent), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), theme.radius, theme.radius)
        text = rect.adjusted(12, 8, -12, -8)
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(ink)
        title_rect = QRect(text.x(), text.y(), text.width(), 19)
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(data.title, Qt.TextElideMode.ElideRight, text.width()),
        )
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(muted)
        details = " · ".join(filter(None, [edited(data.updated), preview(data.body)]))
        painter.drawText(
            QRect(text.x(), text.y() + 21, text.width(), 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(details, Qt.TextElideMode.ElideRight, text.width()),
        )
        painter.restore()

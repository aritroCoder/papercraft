import json
import re
import sqlite3
import sys
import threading
from pathlib import Path

from pypdf import PdfReader
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QMouseEvent, QPainter, QTextCursor
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication, QFileDialog

from papercraft import note_math
from papercraft.indexing import index_folder
from papercraft.notebook import InkPage, NotePane, load_strokes, page_link, parse_page_link, touches
from papercraft.window import MainWindow


def open_window(qtbot, library, tmp_path, folder):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    return window


def test_page_links_strokes_and_eraser_hits():
    # Library paths are native, so Windows links must come back with backslashes.
    path = str(Path("/papers/with space/ä #1.pdf"))
    assert parse_page_link(page_link(path, 3)) == (path, 3)
    assert parse_page_link("https://example.com/#page=2") is None
    assert parse_page_link("file:///x.pdf#page=zero") is None
    stroke = {"c": "#000000", "w": 2, "p": [[0, 0], [100, 0]]}
    # The eraser tests segments, not just sampled points, so fast strokes are still hit.
    assert touches(stroke, 50, 4) and not touches(stroke, 50, 30)
    assert load_strokes('[{"c":"#000","w":2,"p":[[1,2]]},{"p":"bad"},3]') == [
        {"c": "#000", "w": 2, "p": [[1, 2]]}
    ]
    assert load_strokes("not json") == [] and load_strokes('{"p": 1}') == []


def test_ink_saves_in_background_batches(qtbot, library, monkeypatch, tmp_path):
    note = library.create_note(str(tmp_path), "Notes", "Sketch")
    pane = NotePane(library)
    qtbot.addWidget(pane)
    pane.open(note)
    ink, gate, writes, save_note = pane.page.ink, threading.Event(), [], library.save_note

    def slow_save(note_id, **values):
        writes.append(values.get("ink"))
        assert gate.wait(5)
        if len(writes) == 2:
            raise sqlite3.OperationalError("database is locked")
        return save_note(note_id, **values)

    monkeypatch.setattr(library, "save_note", slow_save)

    def draw(n):
        ink.current = {"c": "#000", "w": 2, "p": [[n, n]]}
        ink.strokes.append(ink.current)
        pane.mark("ink")
        pane.flush()

    # The UI only queues; edits made while a write is stuck are merged into one next batch.
    draw(1)
    qtbot.waitUntil(lambda: len(writes) == 1)
    for n in range(2, 6):
        draw(n)
    assert len(writes) == 1 and not pane.saver.wait(timeout=0)
    # The stroke still being drawn was copied when queued, so later points don't race the write.
    ink.current["p"].append([9, 9])
    assert pane.saver.pending[note.id]["ink"][-1]["p"] == [[5, 5]]
    ink.current["p"].pop()
    gate.set()
    # The merged batch fails once and is kept, then retried as soon as there is a new edit.
    qtbot.waitUntil(lambda: pane.meta.text().startswith("Not saved yet"))
    draw(6)
    assert pane.saver.wait()
    assert len(writes) == 3
    assert [s["p"] for s in load_strokes(library.note(note.id).ink)] == [
        [[n, n]] for n in range(1, 7)
    ]
    qtbot.waitUntil(lambda: pane.meta.text().startswith("Edited"))
    assert pane.note.ink == library.note(note.id).ink


def test_eraser_and_repaints_stay_local(qtbot):
    page = InkPage()
    qtbot.addWidget(page)
    ink = page.ink
    ink.resize(800, 800)
    diagonal = {"c": "#000000", "w": 2, "p": [[0, 0], [100, 100]]}
    far = {"c": "#000000", "w": 2, "p": [[500, 500], [600, 500]]}
    ink.load([diagonal, far])
    repainted = []
    ink.update = lambda *args: repainted.append(args)
    # Inside the diagonal's bounding box but well off its line: nothing is erased.
    ink.erase(QPointF(90, 10))
    assert ink.strokes == [diagonal, far] and not repainted
    ink.erase(QPointF(52, 50))
    assert ink.strokes == [far] and len(repainted) == 1
    assert repainted[0][0].contains(QRect(0, 0, 100, 100))
    assert not repainted[0][0].intersects(QRect(500, 499, 100, 2))

    # Painting an area skips strokes outside it; a full paint (PDF export) draws them all.
    def ink_at(area, x, y):
        image = QImage(800, 800, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.white)
        ink.paint(QPainter(image), area)
        return image.pixelColor(x, y) != QColor(Qt.GlobalColor.white)

    assert ink_at(None, 550, 500) and not ink_at(QRectF(0, 0, 200, 200), 550, 500)
    # A highlighter dot's antialiased edge, past half its width, still counts as its area.
    ink.load([{"c": "#000000", "w": 16, "hl": True, "p": [[300, 300]]}])
    assert ink_at(QRectF(308, 290, 20, 20), 308, 300)
    # PDF page breaks use the exact ink bottom, not the padded paint bounds.
    ink.load([{"c": "#000000", "w": 2.2, "p": [[45, 1036], [50, 2052.8]]}])
    assert ink.bottom() == 2052.8 + 2.2


def test_big_drawings_load_in_background(qtbot, library, tmp_path):
    strokes = [{"c": "#000", "w": 2, "p": [[x, y] for y in range(60)]} for x in range(400)]
    big = library.create_note(str(tmp_path), "Notes", "Big")
    library.save_note(big.id, ink=json.dumps(strokes))
    small = library.create_note(str(tmp_path), "Notes", "Small")
    pane = NotePane(library)
    qtbot.addWidget(pane)
    # Drawing and export wait for the strokes, so an empty page can't be saved over them.
    pane.open(library.note(big.id))
    assert not pane.page.ink.isEnabled() and not pane.export.isEnabled()
    qtbot.waitUntil(lambda: pane.page.ink.isEnabled())
    assert pane.page.ink.strokes == strokes and pane.export.isEnabled()
    # Reopening without drawing replaces the saver's cached JSON instead of adding to it.
    pane.open(library.note(big.id))
    qtbot.waitUntil(lambda: pane.page.ink.isEnabled())
    assert len(pane.saver.encoded) == len(strokes)
    # A load that finishes after another note opened is dropped.
    pane.open(library.note(big.id))
    pane.open(library.note(small.id))
    assert pane.page.ink.isEnabled() and pane.page.ink.strokes == []
    qtbot.wait(300)
    assert pane.page.ink.strokes == []

    # The page's height follows the lowest point, including the stroke still being drawn.
    ink = pane.page.ink
    ink.strokes = [dict(s) for s in strokes[:2]]
    assert ink.bottom() == 61
    ink.current = {"c": "#000", "w": 2, "p": [[0, 10]]}
    ink.strokes.append(ink.current)
    assert ink.bottom() == 61
    ink.current["p"].append([0, 90])
    assert ink.bottom() == 92
    ink.current = None
    ink.strokes.pop(0)
    assert ink.bottom() == 92


def gesture(widget, *points):
    """A left-button press, drag through the points, and release."""
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    steps = [(QEvent.Type.MouseButtonPress, left, left)]
    steps += [(QEvent.Type.MouseMove, none, left)] * (len(points) - 2)
    steps += [(QEvent.Type.MouseButtonRelease, left, none)]
    for (kind, button, buttons), point in zip(steps, points, strict=True):
        point = QPointF(*point)
        event = QMouseEvent(
            kind, point, widget.mapToGlobal(point), button, buttons, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(widget, event)


def lasso(widget, left, top, right, bottom):
    gesture(widget, (left, top), (right, top), (right, bottom), (left, bottom), (left, top + 1))


def test_lasso_moves_resizes_and_deletes_ink_and_paragraphs(qtbot, library, tmp_path):
    pane = NotePane(library)
    qtbot.addWidget(pane)
    pane.resize(520, 700)
    pane.show()
    pane.open(library.create_note(str(tmp_path), "Notes", "Lasso"))
    text, ink = pane.page.text, pane.page.ink
    document, layout = text.document(), text.document().documentLayout()
    original = "First paragraph\n\nSecond \ufffc here\n\nThird"
    text.setPlainText("First paragraph\n\nSecond $x^2$ here\n\nThird")
    text.render_math(everywhere=True)
    first, second, third = (
        layout.blockBoundingRect(document.findBlockByNumber(n)) for n in (0, 2, 4)
    )
    underline = {"c": "#000", "w": 2, "p": [[30, second.bottom() - 2], [120, second.bottom() - 2]]}
    doodle = {"c": "#000", "w": 2, "p": [[300, first.center().y()], [340, first.center().y()]]}
    drawing = {"c": "#000", "w": 2, "p": [[60, 400], [100, 410], [140, 400]]}
    tick = {"c": "#000", "w": 2, "p": [[30, third.bottom() - 2], [60, third.bottom() - 2]]}
    ink.load([underline, doodle, drawing, tick])
    pane.set_tool("lasso")

    # Ink alone moves freely, and resizes from the opposite handle, from wherever on the
    # handle it was grabbed.
    lasso(ink, 40, 380, 200, 430)
    assert ink.selected == [drawing] and not ink.blocks
    gesture(ink, (100, 405), (130, 425), (150, 435))
    assert ink.strokes[2]["p"] == [[110, 430], [150, 440], [190, 430]] and ink.strokes[1] is doodle
    box = ink.box()
    corner = (box.right() - 3, box.bottom() - 3)
    gesture(ink, corner, (corner[0] + box.width(), corner[1]))
    assert ink.strokes[2]["p"][2][0] == round(box.left() + 2 * (190 - box.left()), 1)
    ink.undo()
    ink.undo()
    assert ink.strokes == [underline, doodle, drawing, tick] and not ink.selected

    # Blank lines between selected paragraphs are selected too.
    lasso(ink, 10, first.top() - 3, 260, second.bottom() + 3)
    assert [b.blockNumber() for b in ink.blocks] == [0, 1, 2]
    # Paragraphs a lasso picks apart close up, each one's ink landing with it, and one
    # text undo puts back the ink too.
    gesture(
        ink,
        (10, first.top() - 3),
        (260, first.top() - 3),
        (260, first.bottom() + 3),
        (18, first.bottom() + 3),
        (18, third.top() - 3),
        (260, third.top() - 3),
        (260, third.bottom() + 3),
        (10, third.bottom() + 3),
        (10, first.top() - 2),
    )
    assert [b.blockNumber() for b in ink.blocks] == [0, 4] and ink.selected == [tick]
    start = ink.box().center()
    gesture(ink, (start.x(), start.y()), (start.x(), start.y() - 3), (start.x(), start.y() - 5))
    assert text.toPlainText().split("\n")[:2] == ["First paragraph", "Third"]
    landed = layout.blockBoundingRect(document.findBlockByNumber(1)).top() - third.top()
    assert ink.strokes[3]["p"][0][1] == round(tick["p"][0][1] + landed, 1)
    # Text undo takes back ink drawn since the move first, then the move itself.
    pane.set_tool("pen0")
    gesture(ink, (300, 500), (320, 510))
    pane.set_tool("type")
    qtbot.keyClick(text, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(ink.strokes) == 4 and text.toPlainText() != original
    qtbot.keyClick(text, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert text.toPlainText() == original and ink.strokes == [underline, doodle, drawing, tick]
    pane.set_tool("lasso")

    # A paragraph moves with the ink on it into the gap it is dropped in, keeping its
    # equation, and the ink on the paragraphs it passes follows them.
    lasso(ink, 10, second.top() - 3, 260, second.bottom() + 3)
    assert ink.selected == [underline] and [b.blockNumber() for b in ink.blocks] == [2]
    start = ink.box().center()
    gesture(ink, (start.x(), start.y()), (start.x(), start.y() - 30), (start.x(), first.top()))
    assert text.toPlainText().split("\n") == [
        "Second \ufffc here",
        "First paragraph",
        "",
        "",
        "Third",
    ]
    assert len(note_math.positions(document)) == 1
    lift = layout.blockBoundingRect(document.firstBlock()).top() - second.top()
    drop = layout.blockBoundingRect(document.findBlockByNumber(1)).top() - first.top()
    assert ink.strokes[0]["p"][0][1] == round(underline["p"][0][1] + lift, 1)
    assert ink.strokes[1]["p"][0][1] == round(doodle["p"][0][1] + drop, 1) and drop > 0
    assert ink.strokes[2] is drawing and {"body", "ink"} <= pane.dirty
    # One undo puts back both the text and the ink.
    ink.undo()
    assert text.toPlainText() == original and ink.strokes == [underline, doodle, drawing, tick]

    lasso(ink, 10, second.top() - 3, 260, second.bottom() + 3)
    qtbot.keyClick(ink, Qt.Key.Key_Delete)
    assert text.toPlainText() == "First paragraph\n\n\nThird"
    raised = layout.blockBoundingRect(document.lastBlock()).top() - third.top()
    assert ink.strokes[:2] == [doodle, drawing] and raised < 0
    assert ink.strokes[2]["p"][0][1] == round(tick["p"][0][1] + raised, 1)


def test_library_notebook_flow(qtbot, library, make_pdf, tmp_path):
    root, other = tmp_path / "papers", tmp_path / "other"
    paper = make_pdf(root / "one.pdf", title="Memory and context in long documents")
    make_pdf(root / "two.pdf", title="A second paper")
    make_pdf(other / "three.pdf", title="Elsewhere")
    index_folder(library, root)
    index_folder(library, other)
    library.set_reader_state(str(paper), notes="Legacy *note* <b>kept</b>")
    window = open_window(qtbot, library, tmp_path, root)

    # Legacy per-paper notes move into this library's notebook once, literally.
    adopted = library.notes(window.root)
    assert [n.section for n in adopted] == ["Paper notes"] and not library.get(str(paper)).notes
    window.open_note(adopted[0].id)
    assert window.note_pane.page.text.toPlainText() == "Legacy *note* <b>kept</b>"

    window.new_note()
    note = window.note_pane.note
    qtbot.keyClicks(window.note_pane.title, "Reading log")
    window.note_pane.page.text.setPlainText("Compare with the baseline")
    window.note_pane.page.ink.strokes.append({"c": "#3569ce", "w": 2.2, "p": [[30, 40], [90, 60]]})
    window.note_pane.page.ink.changed.emit()
    assert window.note_pane.isVisible() and window.mode_pages.isVisible()

    # The chat sidebar is the rightmost column: paper, then note, then chat.
    def left(widget):
        return widget.mapTo(window, widget.rect().topLeft()).x()

    window.chat_button.setChecked(True)
    assert left(window.mode_pages) < left(window.note_pane) < left(window.chat)

    # Expanded notes cover the paper but keep the chat beside them.
    window.open_note(note.id, expanded=True)
    assert not window.mode_pages.isVisible() and window.note_pane.shrink.isVisible()
    assert not window.note_pane.expand.isVisible()
    assert window.chat.isVisible() and left(window.note_pane) < left(window.chat)
    window.chat_button.setChecked(False)
    # ...and give the document back whenever a paper is chosen.
    window.paper_list.setCurrentRow(3)
    assert window.mode_pages.isVisible() and window.note_pane.note.id == note.id

    # Page links jump the reader to that page of the paper.
    window.paper_list.setCurrentRow(2)
    window.read_paper()
    qtbot.waitUntil(lambda: window.reader.document.status() == QPdfDocument.Status.Ready)
    window.reader.jump(2)
    window.note_pane.insert_page_link()
    assert "#page=3" in window.note_pane.page.text.toMarkdown()
    window.show_abstract()
    window.open_note_link(page_link(str(paper), 1))
    qtbot.waitUntil(lambda: window.reader.page.value() == 2)

    # Notes belong to the library: switching folders swaps the notebook.
    window.set_folder(other)
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    assert window.note_pane.isHidden() and window.notes_list.count() == 0
    assert window.note_pane.saver.wait()
    saved = library.note(note.id)
    assert saved.title == "Reading log" and "#page=3" in saved.body
    assert load_strokes(saved.ink)[0]["p"] == [[30, 40], [90, 60]]
    window.set_folder(root)
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    window.open_note(note.id, expanded=True)
    window.set_sidebar_tab(1)
    window.close()
    # Closing waits for background metadata lookups before saving window state.
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=10000)

    reopened = open_window(qtbot, library, tmp_path, root)
    assert reopened.notes_page.isVisible() and reopened.note_pane.note.id == note.id
    assert not reopened.mode_pages.isVisible()
    assert "Compare with the baseline" in reopened.note_pane.page.text.toPlainText()
    assert len(reopened.note_pane.page.ink.strokes) == 1
    reopened.close_note()
    assert reopened.note_pane.isHidden() and reopened.mode_pages.isVisible()


def test_stuck_note_saves_block_stale_reopen_and_first_close(qtbot, library, tmp_path):
    (tmp_path / "papers").mkdir()
    window = open_window(qtbot, library, tmp_path, tmp_path / "papers")
    window.new_note()
    note = window.note_pane.note
    window.close_note()
    window.note_pane.saver.wait = lambda *_args, **_kwargs: False
    window.open_note(note.id)
    assert window.note_pane.note is None and window.note_pane.isHidden()
    window.close()
    assert window.isVisible() and "Close again" in window.statusBar().currentMessage()
    # Permission to drop unsaved notes lasts for one close attempt only.
    vetoes = [False]
    window.reader.close_document = lambda: vetoes.pop() if vetoes else True
    window.close()
    assert window.isVisible() and not window.drop_unsaved_notes
    window.close()
    assert window.isVisible()
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=10000)


def test_note_latex_renders_edits_copies_and_saves(qtbot, library, tmp_path):
    (tmp_path / "papers").mkdir()
    window = open_window(qtbot, library, tmp_path, tmp_path / "papers")
    window.new_note()
    text = window.note_pane.page.text
    text.setFocus()
    text.setPlainText(
        "Inline \\(a_1\\) costs $5 and $10.\n\n$$\n\\int_0^1 x\\,dx\n$$\n\n"
        "\\begin{align}\na &= b \\\\\nc &= d\n\\end{align}\n\nBad $\\frac{1}{$ end"
    )
    text.render_math(everywhere=True)
    # Prices stay text, every delimiter style renders, and bad LaTeX is flagged, not hidden.
    assert len(note_math.positions(text.document())) == 3
    assert "$5 and $10" in text.toPlainText()
    assert [s.cursor.selectedText() for s in text.extraSelections()] == ["$\\frac{1}{$"]

    # Typing past an equation renders it; undo reopens its source instead of fighting back.
    text.moveCursor(QTextCursor.MoveOperation.End)
    qtbot.keyClicks(text, " $x^2$ ")
    qtbot.waitUntil(lambda: len(note_math.positions(text.document())) == 4)
    text.undo()
    qtbot.wait(20)
    assert len(note_math.positions(text.document())) == 3
    assert text.toPlainText().endswith(" $x^2$ ")
    qtbot.keyClick(text, Qt.Key.Key_End)
    qtbot.waitUntil(lambda: len(note_math.positions(text.document())) == 4)
    # Backspace into an equation reopens its source instead of deleting it.
    qtbot.keyClick(text, Qt.Key.Key_Backspace)
    qtbot.keyClick(text, Qt.Key.Key_Backspace)
    assert text.toPlainText().endswith(" $x^2$") and text.textCursor().atEnd()
    qtbot.wait(20)
    assert len(note_math.positions(text.document())) == 3
    text.render_math(everywhere=True)

    text.selectAll()
    mime = text.createMimeDataFromSelection()
    assert "\\(a_1\\)" in mime.text() and "\\begin{align}\na &= b" in mime.text()
    note = window.note_pane.note
    window.close_note()
    assert window.note_pane.saver.wait()
    body = library.note(note.id).body
    text.clear()
    window.open_note(note.id)
    # Saved Markdown keeps the LaTeX source and reopens to the same rendered equations.
    assert len(note_math.positions(text.document())) == 4
    assert note_math.to_markdown(text.document()) == body
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=10000)


def test_note_exports_to_pdf(qtbot, library, tmp_path, monkeypatch):
    root = tmp_path / "papers"
    root.mkdir()
    window = open_window(qtbot, library, tmp_path, root)
    window.new_note()
    pane = window.note_pane
    pane.title.setText("Plan: week 1?")
    pane.page.text.setPlainText("\n\n".join(f"Paragraph {n} $x^{n}$" for n in range(80)))
    pane.page.ink.strokes.append({"c": "#3569ce", "w": 2.2, "p": [[30, 40], [90, 60]]})
    target = tmp_path / "out.pdf"
    suggested = []

    def save_dialog(_parent, _caption, path, _filter):
        suggested.append(path)
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)
    pane.export.click()
    # The suggestion sits in the papers folder with a filename-safe title.
    assert suggested == [str(root / "Plan  week 1.pdf")]
    assert pane.meta.text() == "Exported out.pdf"
    pdf = PdfReader(target)
    assert len(pdf.pages) > 1 and pdf.metadata.title == "Plan: week 1?"
    assert not pane.page.text.math.print_color
    if sys.platform == "win32" and QGuiApplication.platformName() == "offscreen":
        return  # Offscreen Qt on Windows has no font database, so text is written as outlines.
    text = " ".join(" ".join(page.extract_text().split()) for page in pdf.pages)
    assert "Plan: week 1?" in text and "Paragraph 0" in text and "Paragraph 79" in text
    # The title heads only the first page, and page breaks fall between lines, never inside.
    assert text.count("Plan: week 1?") == 1
    assert [int(n) for n in re.findall(r"Paragraph (\d+)", text)] == list(range(80))
    # Equations print rendered, not as their LaTeX source.
    assert "$x^" not in text

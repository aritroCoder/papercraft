import io
from dataclasses import asdict

import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import FloatObject, NameObject, RectangleObject
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QMessageBox

from papercraft.annotations import Annotation, AnnotationDocument, DraftStore, validate_marks
from papercraft.reader import Reader
from papercraft.themes import THEMES


def ink(page=0):
    return Annotation.create(page, "ink", "#3569ce", paths=(((50, 80), (100, 100)),))


def highlight():
    return Annotation.create(
        0,
        "highlight",
        "#f4d958",
        opacity=0.35,
        quads=(((50, 120), (170, 120), (170, 140), (50, 140)),),
    )


def rendered_difference(data):
    with pdfium.PdfDocument(data) as document:
        page = document[0]
        marked = page.render(scale=1, draw_annots=True).to_pil()
        plain = page.render(scale=1, draw_annots=False).to_pil()
        return ImageChops.difference(marked, plain).getbbox()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("unit", [1, 2])
def test_pdf_roundtrip_geometry_and_rendering(make_pdf, tmp_path, rotation, unit):
    path = make_pdf(tmp_path / "sample.pdf")
    writer = PdfWriter(clone_from=path)
    writer.pages[0].cropbox = RectangleObject((20, 30, 500, 750))
    writer.pages[0].rotate(rotation)
    writer.pages[0][NameObject("/UserUnit")] = FloatObject(unit)
    writer.write(path)
    document = AnnotationDocument.load(path)
    marks = [ink(), highlight()]
    output = document.save(marks)
    assert rendered_difference(output) == (49, 79, 170, 140)
    again = AnnotationDocument.load(path)
    assert again.marks == marks
    assert not PdfReader(io.BytesIO(again.view_data)).pages[0].get("/Annots")
    again.save(again.marks)
    assert len(PdfReader(path).pages[0]["/Annots"]) == 2
    # Deleting a saved mark persists, without removing the remaining annotation.
    again = AnnotationDocument.load(path)
    again.save(again.marks[1:])
    assert AnnotationDocument.load(path).marks == [marks[1]]


def test_pdf_preserves_other_annotations_metadata_and_links(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "sample.pdf")
    writer = PdfWriter(clone_from=path)
    writer.add_annotation(0, Text(text="Existing note", rect=(10, 20, 30, 40)))
    writer.add_uri(0, "https://example.com/", (10, 50, 30, 70))
    writer.write(path)
    before = PdfReader(path)
    document = AnnotationDocument.load(path)
    document.save([ink(), highlight()])
    after = PdfReader(path)
    assert after.metadata == before.metadata
    assert after.pages[0].extract_text() == before.pages[0].extract_text()
    assert [a.get_object()["/Subtype"] for a in after.pages[0]["/Annots"]] == [
        "/Text",
        "/Link",
        "/Ink",
        "/Highlight",
    ]
    assert after.pages[0]["/Annots"][0].get_object()["/Contents"] == "Existing note"
    assert after.pages[0]["/Annots"][1].get_object()["/A"]["/URI"] == "https://example.com/"


def test_failed_save_and_external_changes_preserve_original(make_pdf, tmp_path, monkeypatch):
    import papercraft.annotations as module

    path = make_pdf(tmp_path / "sample.pdf")
    document = AnnotationDocument.load(path)
    original = path.read_bytes()
    replace = module.os.replace
    monkeypatch.setattr(
        module.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("disk full"))
    )
    with pytest.raises(OSError, match="disk full"):
        document.save([ink()])
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".papercraft-*"))
    monkeypatch.setattr(module.os, "replace", replace)
    path.write_bytes(original + b"\n% external change")
    with pytest.raises(ValueError, match="changed outside"):
        document.save([ink()])
    assert path.read_bytes() == original + b"\n% external change"


def test_protected_documents_are_not_rewritten(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "locked.pdf")
    writer = PdfWriter(clone_from=path)
    writer.encrypt("secret", algorithm="AES-256")
    writer.write(path)
    original = path.read_bytes()
    document = AnnotationDocument.load(path, "secret")
    assert "Encrypted" in document.read_only
    with pytest.raises(ValueError, match="Encrypted"):
        document.save([ink()])
    assert path.read_bytes() == original
    assert PdfReader(path).is_encrypted


def test_drafts_are_validated_and_tied_to_source(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "sample.pdf")
    doc = AnnotationDocument.load(path)
    store = DraftStore(tmp_path / "drafts")
    marks = [ink(), highlight()]
    store.save(doc, marks)
    assert store.load(doc) == marks
    assert validate_marks([asdict(m) for m in marks], 3) == marks
    path.write_bytes(path.read_bytes() + b"\n% changed")
    with pytest.raises(ValueError, match="older PDF"):
        store.load(AnnotationDocument.load(path))
    assert store.path(doc).exists()
    bad = asdict(ink())
    bad["paths"] = [[[float("nan"), 20]]]
    with pytest.raises(ValueError, match="coordinates"):
        validate_marks([bad], 3)


def open_reader(qtbot, make_pdf, tmp_path, recovery=True):
    reader = Reader(recovery_directory=tmp_path / "drafts" if recovery else None)
    qtbot.addWidget(reader)
    reader.resize(850, 700)
    reader.show()
    path = make_pdf(tmp_path / "sample.pdf")
    assert reader.open(str(path))
    qtbot.waitUntil(lambda: reader.document.status() == QPdfDocument.Status.Ready)
    return reader, path


def test_native_drawing_highlighting_history_and_save(qtbot, make_pdf, tmp_path):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    view = reader.view
    view.set_tool("pen")
    rect, scale = view.viewport_page(0)
    start = (rect.topLeft() + QPointF(300, 300) * scale).toPoint()
    end = (rect.topLeft() + QPointF(400, 310) * scale).toPoint()
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert len(view.annotations) == 1
    view.set_tool("highlight")
    height = reader.document.pagePointSize(0).height()
    start = (rect.topLeft() + QPointF(50, height - 783) * scale).toPoint()
    end = (rect.topLeft() + QPointF(240, height - 783) * scale).toPoint()
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert [m.kind for m in view.annotations] == ["ink", "highlight"]
    assert not view.selected_text()
    view.undo()
    assert len(view.annotations) == 1
    view.redo()
    assert len(view.annotations) == 2
    view.set_tool("erase")
    view.erase_at(rect.topLeft() + QPointF(300, 300) * scale)
    assert [m.kind for m in view.annotations] == ["highlight"]
    view.undo()
    assert len(view.annotations) == 2
    assert not reader.grab().isNull()
    reader.save_recovery()
    assert reader.drafts.path(reader.annotation_document).exists()
    with qtbot.waitSignal(reader.save_finished) as signal:
        reader.save_annotations()
    assert signal.args == [True]
    assert not view.dirty
    assert not reader.drafts.path(reader.annotation_document).exists()
    assert len(AnnotationDocument.load(path).marks) == 2
    assert reader.open(str(path))
    assert len(view.annotations) == 2
    assert not view.dirty


def test_recovery_is_not_deleted_during_open(qtbot, make_pdf, tmp_path, monkeypatch):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    marks = [ink(), highlight()]
    reader.drafts.save(reader.annotation_document, marks)
    assert reader.close_document()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    assert reader.open(str(path))
    assert reader.view.annotations == marks
    assert reader.view.dirty
    reader.save_recovery()
    assert reader.drafts.path(reader.annotation_document).exists()
    assert reader.close_document(force=True)


def test_leave_cancel_and_save_failure_keep_current_document(
    qtbot, make_pdf, tmp_path, monkeypatch
):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    reader.view.commit_annotations([ink()])
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Cancel)
    assert not reader.close_document()
    assert reader.path == str(path)
    original = path.read_bytes()
    monkeypatch.setattr(
        reader.annotation_document,
        "save",
        lambda *args: (_ for _ in ()).throw(OSError("disk full")),
    )
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Save)
    assert not reader.close_document()
    assert reader.view.dirty
    assert "Save failed" in reader.annotation_status.text()
    assert path.read_bytes() == original
    assert reader.drafts.load(reader.annotation_document) == reader.view.annotations
    reader.close_document(force=True)


def test_copy_keeps_original_active_and_new_edits_remain_dirty(qtbot, make_pdf, tmp_path):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    original = path.read_bytes()
    reader.view.commit_annotations([ink()])
    target = tmp_path / "copy.pdf"
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations(target=target)
    assert AnnotationDocument.load(target).marks == reader.view.annotations
    assert reader.path == str(path)
    assert reader.view.dirty
    assert path.read_bytes() == original
    reader.close_document(force=True)


def test_edits_during_save_remain_dirty(qtbot, make_pdf, tmp_path, monkeypatch):
    import threading

    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    reader.view.commit_annotations([ink()])
    started, proceed = threading.Event(), threading.Event()
    save = reader.annotation_document.save

    def delayed(*args):
        started.set()
        assert proceed.wait(5)
        return save(*args)

    monkeypatch.setattr(reader.annotation_document, "save", delayed)
    reader.save_annotations()
    qtbot.waitUntil(started.is_set)
    reader.view.commit_annotations([*reader.view.annotations, highlight()])
    with qtbot.waitSignal(reader.save_finished):
        proceed.set()
    assert reader.view.dirty
    assert len(AnnotationDocument.load(path).marks) == 1
    assert reader.drafts.load(reader.annotation_document) == reader.view.annotations
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations()
    assert not reader.view.dirty
    assert len(AnnotationDocument.load(path).marks) == 2


@pytest.mark.parametrize("theme", list(THEMES))
def test_native_dropdown_icons_and_anchor(qtbot, make_pdf, tmp_path, theme):
    reader, _ = open_reader(qtbot, make_pdf, tmp_path, recovery=False)
    reader.set_theme(THEMES[theme])
    toolbar = reader.annotation_toolbar
    for width in (850, 430):
        reader.resize(width, 700)
        qtbot.wait(10)
        for kind in ("pen", "highlight", "save"):
            trigger = toolbar.dropdowns[kind]
            assert not trigger.icon().isNull()
            qtbot.mouseClick(trigger, Qt.MouseButton.LeftButton)
            popup = toolbar.popup
            assert popup.isVisible()
            anchor = trigger.mapToGlobal(QPoint(0, trigger.height() + 4))
            assert popup.pos().y() == anchor.y()
            assert popup.pos().x() <= anchor.x() < popup.pos().x() + popup.width()
            qtbot.keyClick(popup, Qt.Key.Key_Escape)
            assert not popup.isVisible()


def test_read_only_file_requires_copy(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "readonly.pdf")
    doc = AnnotationDocument.load(path)
    original = path.read_bytes()
    path.chmod(0o444)
    try:
        with pytest.raises(PermissionError, match="read-only"):
            doc.save([ink()])
        assert path.read_bytes() == original
        copy = tmp_path / "annotated.pdf"
        doc.save([ink()], copy)
        assert len(AnnotationDocument.load(copy).marks) == 1
    finally:
        path.chmod(0o644)


def test_signature_fields_are_read_only(make_pdf, tmp_path):
    from pypdf.generic import ArrayObject, DictionaryObject, TextStringObject

    path = make_pdf(tmp_path / "signed.pdf")
    writer = PdfWriter(clone_from=path)
    field = DictionaryObject(
        {NameObject("/FT"): NameObject("/Sig"), NameObject("/T"): TextStringObject("signature")}
    )
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {NameObject("/Fields"): ArrayObject([writer._add_object(field)])}
    )
    writer.write(path)
    doc = AnnotationDocument.load(path)
    assert "Signed" in doc.read_only
    with pytest.raises(ValueError, match="Signed"):
        doc.save([ink()])


def test_invalid_draft_shape_is_kept(make_pdf, tmp_path):
    path = make_pdf(tmp_path / "sample.pdf")
    doc = AnnotationDocument.load(path)
    store = DraftStore(tmp_path / "drafts")
    store.save(doc, [ink()])
    store.path(doc).write_text("[]")
    with pytest.raises(ValueError, match="Invalid"):
        store.load(doc)
    assert store.path(doc).read_text() == "[]"
    store.save(doc, [ink()])
    assert len(list(store.directory.glob("*.conflict-*.json"))) == 1
    assert len(store.load(doc)) == 1


def test_cancel_switch_and_source_citation_preserve_paper(
    qtbot, library, make_pdf, tmp_path, monkeypatch
):
    from PySide6.QtCore import QSettings

    from papercraft.indexing import index_folder
    from papercraft.window import MainWindow

    folder = tmp_path / "papers"
    make_pdf(folder / "one.pdf", title="First")
    second = make_pdf(folder / "two.pdf", title="Second")
    index_folder(library, folder)
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    window.read_paper()
    initial = window.current.path
    window.reader.view.commit_annotations([ink()])
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Cancel)
    window.paper_list.setCurrentRow(1)
    assert window.current.path == initial
    assert window.paper_list.currentRow() == 0
    window.open_source_citation(str(second), 1)
    assert window.current.path == initial
    assert window.reader.path == initial
    assert window.reader.view.dirty
    window.reader.close_document(force=True)


def test_cancel_recovery_keeps_the_draft(qtbot, make_pdf, tmp_path, monkeypatch):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    snapshot = reader.annotation_document
    reader.drafts.save(snapshot, [ink()])
    reader.close_document()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
    assert not reader.open(str(path))
    assert len(reader.drafts.load(snapshot)) == 1
    assert reader.path == ""


def test_form_values_survive_pdf_save(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "form.pdf"
    canvas = Canvas(str(path))
    canvas.acroForm.textfield(name="researcher", value="Maya Chen", x=40, y=600)
    canvas.showPage()
    canvas.save()
    document = AnnotationDocument.load(path)
    document.save([ink(), highlight()])
    reader = PdfReader(path)
    assert reader.get_fields()["researcher"]["/V"] == "Maya Chen"
    assert reader.pdf_header >= "%PDF-1.4"
    assert reader.pages[0]["/Annots"][0].get_object()["/Subtype"] == "/Widget"


def test_freehand_highlighter_clips_and_saves(qtbot, make_pdf, tmp_path):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    view = reader.view
    view.highlight_mode = "freehand"
    view.set_tool("highlight")
    rect, scale = view.viewport_page(0)
    start = (rect.topLeft() + QPointF(50, 200) * scale).toPoint()
    end = (rect.topRight() + QPointF(30, 200 * scale)).toPoint()
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert len(view.annotations) == 1
    mark = view.annotations[0]
    assert mark.kind == "ink" and mark.opacity == 0.35 and mark.width == 18
    assert mark.paths[0][-1][0] == reader.document.pagePointSize(0).width()
    assert view.stroke is None
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations()
    restored = AnnotationDocument.load(path).marks[0]
    assert (restored.id, restored.kind, restored.color, restored.width, restored.opacity) == (
        mark.id,
        mark.kind,
        mark.color,
        mark.width,
        mark.opacity,
    )
    assert [n for p in restored.paths[0] for n in p] == pytest.approx(
        [n for p in mark.paths[0] for n in p], abs=1e-5
    )


def test_tablet_captures_dots_and_interrupted_strokes_without_duplicate_mouse(
    qtbot, make_pdf, tmp_path
):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QPointingDevice, QTabletEvent
    from PySide6.QtWidgets import QApplication

    reader, _ = open_reader(qtbot, make_pdf, tmp_path)
    view = reader.view
    view.set_tool("pen")
    viewport = view.viewport()
    rect, scale = view.viewport_page(0)
    device = QPointingDevice(
        "test pen",
        42,
        QPointingDevice.DeviceType.Stylus,
        QPointingDevice.PointerType.Pen,
        QPointingDevice.Capability.Position | QPointingDevice.Capability.Pressure,
        1,
        1,
    )
    left = Qt.MouseButton.LeftButton
    no_button = Qt.MouseButton.NoButton

    def send(kind, x, y, button, buttons):
        pos = rect.topLeft() + QPointF(x, y) * scale
        event = QTabletEvent(
            kind,
            device,
            pos,
            viewport.mapToGlobal(pos),
            float(bool(buttons)),
            0,
            0,
            0,
            0,
            0,
            Qt.KeyboardModifier.NoModifier,
            button,
            buttons,
        )
        QApplication.sendEvent(viewport, event)
        assert event.isAccepted()
        return pos

    dot = send(QEvent.Type.TabletPress, 80.25, 88.75, left, left)
    qtbot.mouseClick(viewport, left, pos=dot.toPoint())
    send(QEvent.Type.TabletRelease, 80.25, 88.75, left, no_button)
    assert len(view.annotations) == 1
    assert len(view.annotations[0].paths[0]) == 1
    assert view.annotations[0].paths[0][0] == pytest.approx((80.25, 88.75))

    send(QEvent.Type.TabletPress, 95, 90, left, left)
    send(QEvent.Type.TabletMove, 97, 95, no_button, left)
    QApplication.sendEvent(view, QEvent(QEvent.Type.FocusOut))
    send(QEvent.Type.TabletRelease, 97, 95, left, no_button)
    assert len(view.annotations) == 2
    assert view.annotations[1].paths[0][-1] == pytest.approx((97, 95))
    assert view.stroke is None


@pytest.mark.parametrize("corner", ["topLeft", "topRight", "bottomLeft", "bottomRight"])
def test_corner_grace_area_preserves_ink_and_joins_undo_and_recovery(
    corner, qtbot, make_pdf, tmp_path, monkeypatch
):
    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    view = reader.view
    view.set_tool("pen")
    view.setZoomMode(view.ZoomMode.FitInView)
    snapshot = reader.annotation_document
    original_box = snapshot.geometries[0].crop
    qtbot.waitUntil(lambda: view.viewport_page(0) is not None)
    rect, scale = view.viewport_page(0)
    edge = getattr(rect, corner)()
    x_sign = -1 if "Left" in corner else 1
    y_sign = -1 if corner.startswith("top") else 1
    outward = QPointF(x_sign, y_sign)
    start = (edge - outward * 6).toPoint()
    outside = (edge + outward * 12).toPoint()
    assert view.viewport().rect().contains(outside)
    viewport = view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert not view.page_boxes
    view.undo()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, outside)
    assert view.stroke is not None
    assert view.viewport_page(0)[0] == rect
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=outside)

    marks, boxes = list(view.annotations), dict(view.page_boxes)
    box = boxes[0]
    assert (box[2] - box[0]) > (original_box[2] - original_box[0])
    assert (box[3] - box[1]) > (original_box[3] - original_box[1])
    assert snapshot.geometries[0].pdf(marks[0].paths[0][-1]) == pytest.approx(
        snapshot.geometries[0].pdf(
            ((outside.x() - rect.x()) / scale, (outside.y() - rect.y()) / scale)
        )
    )
    view.undo()
    assert not view.annotations and not view.page_boxes and not view.dirty
    view.redo()
    assert view.annotations == marks and view.page_boxes == boxes and view.dirty
    reader.save_recovery()
    assert reader.drafts.load_state(snapshot) == (marks, boxes)
    reader.close_document(force=True)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    assert reader.open(str(path))
    assert view.annotations == marks and view.page_boxes == boxes
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations()
    assert not view.dirty
    saved = AnnotationDocument.load(path)
    assert saved.geometries[0].crop == pytest.approx(box)
    assert saved.geometries[1:] == snapshot.geometries[1:]
    assert saved.geometries[0].pdf(saved.marks[0].paths[0][-1]) == pytest.approx(
        snapshot.geometries[0].pdf(marks[0].paths[0][-1])
    )
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations()
    assert AnnotationDocument.load(path).geometries == saved.geometries


def test_expanding_rotated_pdf_keeps_previously_cropped_content_hidden(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "cropped.pdf"
    canvas = Canvas(str(path), pagesize=(200, 200))
    canvas.setFillColorRGB(1, 0, 0)
    canvas.rect(0, 0, 60, 200, fill=1, stroke=0)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.drawString(80, 100, "Original selectable text")
    canvas.save()
    writer = PdfWriter(clone_from=path)
    writer.pages[0].cropbox = RectangleObject((60, 30, 180, 170))
    writer.pages[0].rotate(90)
    writer.add_uri(0, "https://example.com/", (80, 90, 120, 110))
    writer.write(path)
    document = AnnotationDocument.load(path)
    bounds = {0: (-20, 30, 180, 170)}
    mark = Annotation.create(0, "ink", "#3569ce", paths=(((50, -15), (90, -20)),))
    output = document.save([mark], page_boxes=bounds)
    page = PdfReader(path).pages[0]
    assert tuple(page.cropbox) == bounds[0]
    assert tuple(page.mediabox) == (-20, 0, 200, 200)
    assert "Original selectable text" in page.extract_text()
    assert tuple(page["/Annots"][0].get_object()["/Rect"]) == (80, 90, 120, 110)
    with pdfium.PdfDocument(output) as pdf:
        image = pdf[0].render(draw_annots=False).to_pil()
        assert image.getpixel((50, 20)) == (255, 255, 255)
    assert rendered_difference(output) is not None


def test_undo_page_growth_during_save_recovers_original_bounds(
    qtbot, make_pdf, tmp_path, monkeypatch
):
    import threading

    reader, path = open_reader(qtbot, make_pdf, tmp_path)
    view = reader.view
    snapshot = reader.annotation_document
    original = snapshot.geometries[0].crop
    x1, y1, x2, y2 = original
    boxes = {0: (x1 - 40, y1, x2, y2)}
    mark = Annotation.create(0, "ink", "#3569ce", paths=(((-20, 80), (-15, 85)),))
    view.commit_annotations([mark], boxes)
    started, proceed = threading.Event(), threading.Event()
    save = snapshot.save

    def delayed(*args):
        started.set()
        assert proceed.wait(5)
        return save(*args)

    monkeypatch.setattr(snapshot, "save", delayed)
    reader.save_annotations()
    qtbot.waitUntil(started.is_set)
    view.undo()
    with qtbot.waitSignal(reader.save_finished):
        proceed.set()
    assert view.dirty
    assert reader.annotation_document.geometries[0].crop == boxes[0]
    assert reader.drafts.load_state(reader.annotation_document) == ([], {0: original})

    copy = tmp_path / "copy.pdf"
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations(target=copy)
    page = PdfReader(copy).pages[0]
    assert tuple(page.cropbox) == original
    assert tuple(page.mediabox) == original
    assert view.dirty
    assert AnnotationDocument.load(path).marks
    with qtbot.waitSignal(reader.save_finished):
        reader.save_annotations()
    assert not view.dirty
    assert AnnotationDocument.load(path).geometries == snapshot.geometries
    assert reader.open(str(path))
    assert not view.annotations and not view.dirty

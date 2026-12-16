import io
from dataclasses import asdict

import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import FloatObject, NameObject, RectangleObject

from papercraft.annotations import Annotation, AnnotationDocument, DraftStore, validate_marks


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

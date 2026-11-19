"""Editable PDF ink/highlights, page transforms, atomic saves, and recovery drafts.

The displayed document omits editable annotations; the view paints those exactly
once. Unsupported annotations remain in the PDF and are never erased by our tools.
"""

import hashlib
import io
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    RectangleObject,
    TextStringObject,
)

Point = tuple[float, float]
PageBox = tuple[float, float, float, float]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Annotation:
    id: str
    page: int
    kind: str
    color: str
    width: float = 2
    opacity: float = 1
    paths: tuple[tuple[Point, ...], ...] = ()
    quads: tuple[tuple[Point, ...], ...] = ()

    @classmethod
    def create(cls, page, kind, color, **kwargs):
        return cls("papercraft-" + uuid4().hex, page, kind, color, **kwargs)


@dataclass(frozen=True)
class PageGeometry:
    crop: PageBox
    rotation: int

    def display(self, point):
        x, y = point
        left, bottom, right, top = self.crop
        return {
            0: (x - left, top - y),
            90: (y - bottom, x - left),
            180: (right - x, y - bottom),
            270: (top - y, right - x),
        }[self.rotation]

    def pdf(self, point):
        x, y = point
        left, bottom, right, top = self.crop
        return {
            0: (left + x, top - y),
            90: (left + y, bottom + x),
            180: (right - x, bottom + y),
            270: (right - y, top - x),
        }[self.rotation]

    def pdf_box(self, bounds: PageBox) -> PageBox:
        left, top, right, bottom = bounds
        x1, y1 = self.pdf((left, top))
        x2, y2 = self.pdf((right, bottom))
        return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)


def rebase_marks(marks, source, destination):
    """Express marks in a different crop box without moving their PDF coordinates."""
    offsets = {}

    def shift(groups, dx, dy):
        return tuple(tuple((x + dx, y + dy) for x, y in group) for group in groups)

    result = []
    for mark in marks:
        page = mark.page
        if page not in offsets:
            offsets[page] = destination[page].display(source[page].pdf((0, 0)))
        dx, dy = offsets[page]
        if dx or dy:
            mark = replace(mark, paths=shift(mark.paths, dx, dy), quads=shift(mark.quads, dx, dy))
        result.append(mark)
    return result


class AnnotationDocument:
    def __init__(self, path, data, password=""):
        self.path = str(Path(path).resolve())
        self.data = data
        self.fingerprint = digest(data)
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(password):
            raise ValueError("Incorrect PDF password")
        self.read_only = ""
        if reader.is_encrypted:
            self.read_only = "Encrypted PDFs are read-only; annotation encryption is not supported."
        if "/ByteRange" in str(reader.trailer) or reader.trailer["/Root"].get("/Perms"):
            self.read_only = "Signed PDFs are read-only to preserve their signatures."
        if any(f.get("/FT") == "/Sig" for f in (reader.get_fields() or {}).values()):
            self.read_only = "Signed PDFs are read-only to preserve their signatures."
        self.geometries = [
            PageGeometry(tuple(float(n) for n in p.cropbox), int(p.rotation) % 360)
            for p in reader.pages
        ]
        self.marks = []
        self.originals = {}
        if not self.read_only:
            for page_index, page in enumerate(reader.pages):
                for index, ref in enumerate(page.get("/Annots", [])):
                    annotation = ref.get_object()
                    try:
                        mark = self._read(annotation, page_index)
                    except (
                        KeyError,
                        TypeError,
                        ValueError,
                        IndexError,
                        OverflowError,
                        AttributeError,
                    ):
                        mark = None  # Preserve unsupported/malformed marks in the base PDF.
                    if mark:
                        if any(m.id == mark.id for m in self.marks):
                            mark = Annotation.create(
                                mark.page,
                                mark.kind,
                                mark.color,
                                width=mark.width,
                                opacity=mark.opacity,
                                paths=mark.paths,
                                quads=mark.quads,
                            )
                        self.marks.append(mark)
                        self.originals[mark.id] = (page_index, index, mark)
        if not self.marks:
            self.view_data = data
        else:
            writer = PdfWriter(clone_from=reader)
            self._strip(writer)
            buffer = io.BytesIO()
            writer.write(buffer)
            self.view_data = buffer.getvalue()

    @classmethod
    def load(cls, path, password=""):
        return cls(path, Path(path).read_bytes(), password)

    def _read(self, obj, page):
        subtype = obj.get("/Subtype")
        if subtype not in ("/Ink", "/Highlight") or int(obj.get("/F", 0)) & (
            1 | 2 | 32 | 64 | 128 | 512
        ):
            return None
        if obj.get("/IRT") or obj.get("/Popup") or obj.get("/OC"):
            return None
        border = obj.get("/BS", DictionaryObject()).get_object()
        if border.get("/S", "/S") != "/S":
            return None
        color = obj.get("/C", [1, 1, 0] if subtype == "/Highlight" else [0, 0, 0])
        if len(color) == 1:
            color = color * 3
        if len(color) != 3:
            return None
        color = "#" + "".join(f"{round(max(0, min(1, float(c))) * 255):02x}" for c in color)
        geometry = self.geometries[page]
        paths, quads = (), ()
        if subtype == "/Ink":
            paths = tuple(
                tuple(geometry.display((float(p[i]), float(p[i + 1]))) for i in range(0, len(p), 2))
                for p in obj["/InkList"]
            )
            if not paths or any(not p for p in paths):
                return None
        else:
            raw = obj["/QuadPoints"]
            if not raw or len(raw) % 8:
                return None
            quads = tuple(
                tuple(
                    geometry.display((float(raw[i + j]), float(raw[i + j + 1])))
                    for j in (0, 2, 6, 4)
                )
                for i in range(0, len(raw), 8)
            )
        mark = Annotation(
            str(obj.get("/NM") or "papercraft-" + uuid4().hex),
            page,
            "ink" if subtype == "/Ink" else "highlight",
            color,
            float(border.get("/W", 2)),
            float(obj.get("/CA", 1)),
            paths,
            quads,
        )
        validate_marks([asdict(mark)], len(self.geometries))
        return mark

    def _strip(self, writer):
        removed = {(page, index) for page, index, _ in self.originals.values()}
        for page_index, page in enumerate(writer.pages):
            if "/Annots" in page:
                page[NameObject("/Annots")] = ArrayObject(
                    ref
                    for index, ref in enumerate(page["/Annots"])
                    if (page_index, index) not in removed
                )

    def preview(self, page_boxes):
        if not page_boxes:
            return self.view_data
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(self.view_data)))
        resize_pages(writer, page_boxes)
        buffer = io.BytesIO()
        writer.write(buffer)
        return buffer.getvalue()

    def export(self, marks, page_boxes=None):
        if self.read_only:
            raise ValueError(self.read_only)
        validate_marks([asdict(m) for m in marks], len(self.geometries))
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(self.data)))
        if marks:
            writer.pdf_header = max(writer.pdf_header, "%PDF-1.4")
        originals = {
            ident: writer.pages[page]["/Annots"][index].get_object()
            for ident, (page, index, _) in self.originals.items()
        }
        self._strip(writer)
        page_boxes = validate_page_boxes(page_boxes or {}, len(self.geometries))
        resize_pages(writer, page_boxes)
        for mark in marks:
            original = self.originals.get(mark.id)
            if original and original[2] == mark:
                obj = originals[mark.id]
                obj[NameObject("/NM")] = TextStringObject(mark.id)
                writer.pages[mark.page]["/Annots"].append(writer._add_object(obj))
            else:
                writer.add_annotation(mark.page, self._annotation(writer, mark))
        buffer = io.BytesIO()
        writer.write(buffer)
        output = buffer.getvalue()
        pages = PdfReader(io.BytesIO(output)).pages
        if len(pages) != len(self.geometries) or any(
            not all(
                math.isclose(float(actual), expected, abs_tol=1e-5)
                for actual, expected in zip(pages[page].cropbox, box, strict=True)
            )
            for page, box in page_boxes.items()
        ):
            raise ValueError("The annotated PDF failed validation.")
        return output

    def _annotation(self, writer, mark):
        geometry = self.geometries[mark.page]
        paths = tuple(tuple(geometry.pdf(p) for p in path) for path in mark.paths)
        quads = tuple(tuple(geometry.pdf(p) for p in quad) for quad in mark.quads)
        points = [p for group in (paths or quads) for p in group]
        padding = mark.width / 2 if paths else 0
        bounds = [
            min(p[0] for p in points) - padding,
            min(p[1] for p in points) - padding,
            max(p[0] for p in points) + padding,
            max(p[1] for p in points) + padding,
        ]
        color = [int(mark.color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        obj = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Ink" if paths else "/Highlight"),
                NameObject("/Rect"): numbers(bounds),
                NameObject("/NM"): TextStringObject(mark.id),
                NameObject("/F"): NumberObject(4),
                NameObject("/C"): numbers(color),
                NameObject("/CA"): FloatObject(mark.opacity),
                NameObject("/BS"): DictionaryObject({NameObject("/W"): FloatObject(mark.width)}),
            }
        )
        commands = ["q /GS gs", " ".join(f"{c:.6f}" for c in color) + (" RG" if paths else " rg")]
        if paths:
            obj[NameObject("/InkList")] = ArrayObject(
                numbers(n for p in path for n in p) for path in paths
            )
            commands.append(f"{mark.width:.4f} w 1 J 1 j")
            for path in paths:
                commands.append(f"{path[0][0]:.4f} {path[0][1]:.4f} m")
                # A dot still needs a nonempty path for all PDF renderers.
                tail = path[1:] or ((path[0][0] + 0.001, path[0][1]),)
                commands.extend(f"{x:.4f} {y:.4f} l" for x, y in tail)
                commands.append("S")
        else:
            obj[NameObject("/QuadPoints")] = numbers(
                n for quad in quads for p in (quad[0], quad[1], quad[3], quad[2]) for n in p
            )
            for quad in quads:
                commands.append(f"{quad[0][0]:.4f} {quad[0][1]:.4f} m")
                commands.extend(f"{x:.4f} {y:.4f} l" for x, y in quad[1:])
                commands.append("h f")
        commands.append("Q")
        appearance = DecodedStreamObject()
        appearance.set_data("\n".join(commands).encode("ascii"))
        state = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/ExtGState"),
                NameObject("/CA"): FloatObject(mark.opacity),
                NameObject("/ca"): FloatObject(mark.opacity),
                NameObject("/BM"): NameObject("/Multiply" if mark.opacity < 1 else "/Normal"),
            }
        )
        appearance.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Form"),
                NameObject("/BBox"): numbers(bounds),
                NameObject("/Resources"): DictionaryObject(
                    {NameObject("/ExtGState"): DictionaryObject({NameObject("/GS"): state})}
                ),
            }
        )
        obj[NameObject("/AP")] = DictionaryObject(
            {NameObject("/N"): writer._add_object(appearance)}
        )
        return obj

    def save(self, marks, target=None, page_boxes=None):
        """Write only a validated snapshot; conflicts and failed writes keep the original."""
        target = Path(target or self.path).resolve()
        if target.exists() and not target.stat().st_mode & 0o222:
            raise PermissionError("This PDF is read-only. Use Save a copy…")
        expected_target = digest(target.read_bytes()) if target.exists() else None
        output = self.export(marks, page_boxes)
        destination_mode = target.stat().st_mode & 0o777 if target.exists() else None
        fd, temporary = tempfile.mkstemp(prefix=".papercraft-", suffix=".pdf", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                if destination_mode is not None:
                    os.chmod(temporary, destination_mode)
                stream.write(output)
                stream.flush()
                os.fsync(stream.fileno())
            if digest(Path(self.path).read_bytes()) != self.fingerprint:
                raise ValueError("The PDF changed outside Papercraft. Reopen it before saving.")
            current = digest(target.read_bytes()) if target.exists() else None
            if current != expected_target:
                raise ValueError("The destination changed while saving. Choose another location.")
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return output


def validate_page_boxes(records, pages):
    if not isinstance(records, dict) or len(records) > pages:
        raise ValueError("Invalid PDF page bounds")
    boxes = {}
    for page, box in records.items():
        if (
            type(page) is not int
            or not 0 <= page < pages
            or not isinstance(box, (list, tuple))
            or len(box) != 4
            or any(type(n) not in (int, float) or not math.isfinite(n) for n in box)
            or not (box[0] < box[2] and box[1] < box[3])
        ):
            raise ValueError("Invalid PDF page bounds")
        boxes[page] = tuple(box)
    return boxes


def resize_pages(writer, page_boxes):
    for index, box in page_boxes.items():
        page = writer.pages[index]
        left, bottom, right, top = map(float, page.cropbox)
        if (left, bottom, right, top) == box:
            continue
        x1, y1, x2, y2 = box
        if (x1 < left or y1 < bottom or x2 > right or y2 > top) and "/Contents" in page:
            # The old crop may hide real drawing commands. Preserve that clip and
            # leave the original (possibly compressed) content streams in place.
            contents = page.raw_get("/Contents")
            streams = contents.get_object()
            if not isinstance(streams, ArrayObject):
                streams = [contents]
            begin = DecodedStreamObject()
            begin.set_data(
                f"q\n{left:.8f} {bottom:.8f} {right - left:.8f} {top - bottom:.8f} re W n\n".encode(
                    "ascii"
                )
            )
            end = DecodedStreamObject()
            end.set_data(b"\nQ\n")
            page[NameObject("/Contents")] = ArrayObject(
                [writer._add_object(begin), *streams, writer._add_object(end)]
            )
        # Move coincident edges together and retain physical margins that
        # extend beyond the crop on other edges.
        ml, mb, mr, mt = map(float, page.mediabox)
        page.mediabox = RectangleObject(
            (
                min(ml, x1) if ml < left else x1,
                min(mb, y1) if mb < bottom else y1,
                max(mr, x2) if mr > right else x2,
                max(mt, y2) if mt > top else y2,
            )
        )
        page.cropbox = RectangleObject(box)


def numbers(values):
    return ArrayObject(FloatObject(n) for n in values)


def validate_marks(records, pages):
    if not isinstance(records, list) or len(records) > 100_000:
        raise ValueError("Invalid annotation draft")
    marks, identifiers = [], set()
    for record in records:
        mark = Annotation(**record)
        if (
            not isinstance(mark.id, str)
            or mark.id in identifiers
            or not mark.id
            or type(mark.page) is not int
            or not 0 <= mark.page < pages
            or mark.kind not in ("ink", "highlight")
            or len(mark.color) != 7
            or not mark.color.startswith("#")
            or not 0 <= int(mark.color[1:], 16) <= 0xFFFFFF
            or not math.isfinite(mark.width)
            or not 0 < mark.width <= 1000
            or not math.isfinite(mark.opacity)
            or not 0 <= mark.opacity <= 1
        ):
            raise ValueError("Invalid annotation draft")
        paths = tuple(tuple(tuple(float(n) for n in p) for p in path) for path in mark.paths)
        quads = tuple(tuple(tuple(float(n) for n in p) for p in quad) for quad in mark.quads)
        if (mark.kind == "ink" and (not paths or quads or any(not p for p in paths))) or (
            mark.kind == "highlight" and (paths or not quads or any(len(q) != 4 for q in quads))
        ):
            raise ValueError("Invalid annotation geometry")
        if any(
            len(p) != 2 or any(not math.isfinite(n) or abs(n) > 10_000_000 for n in p)
            for group in (*paths, *quads)
            for p in group
        ):
            raise ValueError("Invalid annotation coordinates")
        marks.append(
            Annotation(
                mark.id, mark.page, mark.kind, mark.color, mark.width, mark.opacity, paths, quads
            )
        )
        identifiers.add(mark.id)
    return marks


class DraftStore:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, document):
        return self.directory / (digest(document.path.encode()) + ".json")

    def load(self, document):
        state = self.load_state(document)
        return state[0] if state is not None else None

    def load_state(self, document):
        path = self.path(document)
        if not path.exists():
            return None
        record = json.loads(path.read_text())
        if not isinstance(record, dict):
            raise ValueError("Invalid annotation recovery draft. It was kept but not applied.")
        if record.get("version") != 1 or record.get("fingerprint") != document.fingerprint:
            raise ValueError(
                "A recovery draft belongs to an older PDF. It was kept but not applied."
            )
        pages = len(document.geometries)
        boxes = record.get("page_boxes", {})
        if not isinstance(boxes, dict) or any(not key.isdecimal() for key in boxes):
            raise ValueError("Invalid recovery page bounds")
        return validate_marks(record["marks"], pages), validate_page_boxes(
            {int(page): box for page, box in boxes.items()}, pages
        )

    def save(self, document, marks, page_boxes=None):
        self.directory.mkdir(parents=True, exist_ok=True)
        existing = self.path(document)
        if existing.exists():
            try:
                previous = json.loads(existing.read_text())
                if (
                    not isinstance(previous, dict)
                    or previous.get("fingerprint") != document.fingerprint
                ):
                    raise ValueError("Conflicting draft")
                self.load_state(document)
            except (ValueError, TypeError, KeyError):
                # Keep conflicted/corrupt recovery data when starting a new draft.
                os.replace(existing, existing.with_suffix(".conflict-" + uuid4().hex + ".json"))
        fd, temporary = tempfile.mkstemp(prefix=".draft-", dir=self.directory)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(
                    {
                        "version": 1,
                        "fingerprint": document.fingerprint,
                        "marks": [asdict(m) for m in marks],
                        "page_boxes": page_boxes or {},
                    },
                    stream,
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path(document))
        finally:
            Path(temporary).unlink(missing_ok=True)

    def discard(self, document):
        self.path(document).unlink(missing_ok=True)

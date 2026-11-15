# PDF annotation design and implementation plan

Status: native v1 implemented on `design/pdf-annotations`, rebased onto current
`origin/main` (`9a363e1`). The original design remains below as a reference.

## Implementation notes

- Native controls and anchored chevron popups live in `annotation_controls.py`;
  the existing reader/view own input, per-page overlays, and history.
- `annotations.py` combines the typed model, page transforms, PDF adapter, atomic
  writes, and local recovery storage. No new runtime dependency is required.
- Qt reads an in-memory PDF snapshot with supported editable marks removed.
  The overlay paints these once; the source file is never held open by the viewer
  during replacement. Successful saves therefore preserve the current viewport.
- Save writes editable `/Ink` and `/Highlight` annotations with `/AP` appearances
  on a worker. Edits arriving during a save remain dirty and receive a new draft.
- Save a copy exports while keeping the source paper active, preserving its notes
  and conversation identity. It does not mark the source PDF saved.
- Encrypted/signed documents remain read-only. Unsupported or protected imported
  annotations remain in the base document and are not erased.
- Automated fixtures exercise Qt, pypdf, and PDFium, including rotation, crop boxes,
  UserUnit, repeated saves, save failures, and recovery. Manual Edge/Acrobat checks
  and Windows/macOS platform runs are still needed; do not treat these as completed.



## Proposed experience

Bring Edge's familiar pen, highlighter, eraser, and save workflow into Papercraft's
native reader. Keep Papercraft's five themes and its existing search, navigation,
text selection, notes, and Add to chat behavior.

The interactive [UI mockup](../mockups/pdf-annotations.html) shows three states:
pen settings and ink; text highlighting; and a failed save with a recoverable
draft. The sample paper is fictional. Its Save, Save a copy, and recovery actions
are simulations; no PDF is opened or modified.

### Toolbar and input

- Keep the existing reader navigation row. Add a separate annotation row below
  it: **Select · Pen ▾ · Highlighter ▾ · Eraser | Undo · Redo | Save · ▾**.
  This avoids squeezing more controls into the current 48px navigation bar.
- Use proper chevron icons for dropdown triggers. Each menu opens immediately
  below its own button, including in compact windows; clamp horizontally at the
  window edge. Keep a tool and its chevron together when the toolbar wraps.
  Click outside or press Escape to dismiss; Escape returns focus to the trigger.
- Select is the default mode. It keeps text selection, Copy, Add to chat, and
  normal link/navigation behavior. Selection actions gain Highlight.
- Pen uses mouse or stylus input and has remembered color and thickness (1–8
  PDF points). One pointer-down/up gesture creates one undoable ink annotation.
  Start with fixed width; pressure sensitivity is a later enhancement.
- Highlighter defaults to **Text**: drag across text to commit line-aligned
  highlights. Its menu offers **Freehand** for scanned pages and figures, with
  color and width. Use translucent ink for freehand strokes; do not convert
  them into text highlights. An empty text selection creates no annotation.
- On scanned pages without a selectable PDF text layer, explain the limitation
  and offer Freehand. Background OCR currently supplies chat text, not geometric
  text selection; do not imply OCR text can already be highlighted precisely.
- Eraser removes a whole supported ink/highlight annotation on hit, with undo.
  It never removes PDF text, images, or unsupported third-party annotation types.
- Escape cancels the current uncommitted gesture, closes a menu, then returns to
  Select. P/H/E activate tools only while the reader has focus and no editable
  field is active. Ctrl/Cmd+Z, redo, and Ctrl/Cmd+S follow platform conventions.
- Keep navigation available in drawing modes. Clip marks to their page and end
  a gesture at a page boundary. Do not join strokes across pages. Include pointer
  capture loss and document switching in cancellation handling.
- Compact windows wrap the annotation row without dropping Save or tool access.
  Preserve accessible labels, checked states, keyboard menus, and theme contrast.

### Saving: PDF persistence plus recovery

**Save writes real, editable PDF annotations into the current PDF.** It is not
merely a screenshot overlay, a flattened image, or a library-only annotation.
**Save a copy…** writes an annotated PDF at a chosen path and leaves the original
unchanged. The implemented v1 keeps the source paper active and dirty, preserving
its notes and chat identity; the copy can be opened separately.

1. A completed edit marks the document **Unsaved changes**. A short debounced
   local recovery write follows every completed command; flush on document
   switch/exit. Show **Recovery saved locally** only after that write succeeds.
   This is distinct from **Saved to PDF**. Draft write failures get their own
   visible status and must not imply the user's work is recoverable after exit.
2. Save snapshots the current revision, writes a sibling temporary file on a
   worker, validates the output, and atomically replaces the target. Handle open
   Qt PDF handles on Windows by rendering an in-memory snapshot instead of holding
   the source file open. Keep page, scroll, zoom, search, and tool state intact.
3. Show **Saving…**, then **Saved to PDF** only after replacement succeeds.
   Commands added during a save remain dirty. Keep the draft until its matching
   saved revision and updated source fingerprint are durably recorded.
4. If saving fails, retain all marks and undo history. Offer Retry and Save a
   copy… with a clear reason. Read-only paths use Save a copy. Disk-full and
   permission errors never truncate the original. Recheck the source fingerprint
   immediately before replacement to catch external modifications.
5. Before leaving an unsaved document, offer **Save / Discard / Cancel**.
   Discard deletes the draft only after explicit choice. Crash recovery offers
   **Restore draft / Discard draft** when the source fingerprint matches; an
   external-change conflict must never apply geometry to a different document.
6. Preserve existing third-party annotations, links, metadata, forms, and
   encryption. Encrypted PDFs need an explicit preservation strategy proven by
   fixtures; do not silently write an unencrypted result. Passwords stay in memory.
   Detect signed PDFs and keep them read-only for v1 rather than invalidating
   signatures. Unsupported protection disables edits with a clear explanation.

Save is explicit in v1, like the familiar desktop document workflow. Automatic
recovery protects unsaved work; automatic rewriting of the original is deferred.

## Current code and proposed architecture

The app uses PySide6 Qt PDF, not an embedded browser. `Reader` in
`src/papercraft/reader.py` owns the document, search, navigation, and zoom.
`SelectablePdfView` in `src/papercraft/pdf_selection.py` already maps viewport
positions to PDF points, obtains text selection polygons, and paints selection
overlays. `Library` stores SQLite state; the existing `pypdf[crypto]>=6,<7`
dependency is the first candidate for PDF reading/writing.

Qt's documented `QPdfDocument` API covers loading/rendering/selection and does
not expose annotation mutation/save methods. Consequently the proposal is a
native interaction/overlay layer plus a separate annotation persistence adapter.
The writer choice is provisional until the interoperability spike below passes.

| Area | Proposed responsibility |
| --- | --- |
| `annotations.py` (new) | Typed ink/highlight records, stable IDs, styles, page geometry, command history, revision and saved revision |
| `pdf_selection.py` | Reuse page layout; route input by tool; draw preview/committed overlays; annotation hit testing |
| `reader.py` | Annotation toolbar/menus, active document session, selection actions, status and save signals |
| `annotation_store.py` (new) | SQLite recovery drafts with schema version, canonical path + source fingerprint, document revision |
| `pdf_annotations.py` (new) | Read supported annotations; coordinate conversion; appearance streams; validated atomic save/copy |
| `window.py` | Save shortcuts, switch/exit prompt, source-change coordination and index/cache refresh |
| `icons.py`, `themes.py` | Native tool icons, active states, compact layouts, all five themes |

Store geometry in unscaled PDF points in a documented canonical page space.
Use explicit transforms to/from viewport and PDF user space, accounting for
CropBox, MediaBox, page rotation (0/90/180/270), and UserUnit. Keep style sizes
in PDF points. Reuse existing layout helpers but validate their assumptions on
these more demanding fixtures before extending them.

Serialize pen/freehand marks as standard `/Ink` annotations with `/InkList`;
text highlights as `/Highlight` with per-line `/QuadPoints`. Include stable
`/NM` identifiers, color, opacity, bounds, printable flags, and compatible `/AP`
appearance streams. Test translucent rendering in multiple readers; setting a
color alone does not prove interoperability. The document adapter must reconcile
saved annotation IDs rather than append duplicate marks on every save.

Rendering ownership is a required spike: Qt may render embedded annotations in
the base page. Do not paint an imported annotation twice. Prove a supported way
to suppress/hide the editable base marks or render a clean temporary view while
painting the canonical editable model. If Qt cannot support this reliably, use
the existing PDFium dependency behind a page-rendering adapter; retain native
Qt widgets and settle this choice before implementing interaction.

On successful save, refresh the source stamp and coordinate with indexing/OCR
workers that may hold the old file. Invalidate/rebuild existing fingerprinted
text caches as required, keeping notes, saved status, and chat references attached
to the original path. Save-copy paths remain separate library identities.

## Implementation sequence and completion gates

### 1. Prove round-trip persistence and rendering

Create a small technical spike with existing pypdf/PDFium dependencies. Generate
ink and multi-line highlights with appearances; save/reopen in Qt, Edge, and one
independent PDF reader. Test repeated saves, imported annotations, no double
painting, and deletion/recoloring of a saved supported mark. Test crop/rotation
and mixed page sizes, encryption, and document metadata/forms retention.
Deliver the adapter decision and fixtures before feature implementation.

### 2. Build the native annotation session

Add typed records, command history, modes, per-page overlays, pointer handling,
and text-highlight creation from actual selection bounds. Add the toolbar,
color/width menus, selection Highlight action, and scan fallback. Verify undo,
redo, erasing, zoom/scroll alignment, and interaction with Add to chat/search.

### 3. Add saving and recovery

Implement worker saves, atomic replacement, output validation, source-conflict
checks, read-only/copy flow, draft persistence, recovery, and leave prompts.
Keep pending commands dirty during an in-flight save. Ensure repeated saves do
not duplicate marks. Test local draft failures as well as PDF save failures.

### 4. Verify integration and release

Use targeted unit tests for geometry/history/serialization, Qt interaction tests
for mode routing, and real PDF round-trip fixtures. Cover disk-full/permission
failures, interrupted saves, source replacement, encrypted/signed fixtures,
and opening/switching/closing with dirty documents. Run the existing test suite,
lint, and the app smoke test. Manually inspect five themes, narrow layouts,
high-DPI displays, mouse/stylus, Windows open-file behavior, and external readers.

Done means a user can draw, highlight, erase, undo, save, close Papercraft,
and reopen the PDF with the same editable marks; another reader also displays
them. Failed saves preserve the original and retain the user's current work.

## Scope boundary

V1 includes pen, text/freehand highlighter, whole-annotation eraser, undo/redo,
explicit PDF save, save-copy, and local recovery. Sticky notes, typed PDF text,
shapes, signatures, pressure variation, collaboration, automatic original-file
autosave, and a dedicated annotations sidebar are later work. Existing paper
notes remain available and separate from PDF annotations.

## Primary references

- [Microsoft Edge PDF reader: ink and highlighting](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-pdf)
- [Qt QPdfDocument API](https://doc.qt.io/qt-6/qpdfdocument.html)
- [Qt QPdfSelection bounds](https://doc.qt.io/qt-6.11/qpdfselection.html)
- [pypdf 6 annotation creation and writing](https://pypdf.readthedocs.io/en/6.1.3/user/adding-pdf-annotations.html)

These document available APIs, not a guarantee that the proposed adapter has
already passed interoperability testing. The spike is the first required gate.

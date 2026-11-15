<img src="assets/icon.svg" width="64" height="64" alt="Papercraft">

# Papercraft

A quiet, native desktop library for research papers. Choose a folder, browse your
PDFs and their abstracts, and read the original papers inside the app.

The application uses **Qt Widgets and Qt PDF through PySide6**, with SQLite for
local persistence and pypdf for extraction. It does not use Electron, a webview,
HTML UI, or Qt WebEngine. The earlier HTML mockups remain in `mockups/` as design
references; they are not part of the application or installers.

## What works

- Recursive, PDF-only folder indexing in a background worker, with progress and cancellation.
- Incremental refresh: unchanged PDFs reuse cached metadata.
- Paper titles from document metadata or prominent front-page text, with filename fallback.
- Extracted abstracts, available author metadata, page counts, and file sizes.
- Search by title, author, filename, or abstract; sort by title or file modification time.
- Collapsible, resizable sidebar, with a saved-papers filter.
- **Reading / Explore** workspace switch, preserving the open PDF and chat draft.
- **Shared roots** reference graph with 1–4 levels, shared-paper deduplication, and paper previews.
- **Add as seed** imports a reference PDF into the folder and indexes it for reading and chat.
- Five persistent themes: **Fieldnotes, Margin, Moss, Prism, and Still**.
- Native embedded PDF reader with page navigation, zoom, text search, selection, and password prompts.
- **Ask Anything** chat sidebar in every theme, with per-paper conversation history and page links.
- Native Markdown and offline LaTeX rendering, with selectable text and vector equations.
- Select a PDF passage or abstract text and **Add to chat** with its source page.
- Multiple AWS Bedrock connections, model catalog lookup, and OS-protected credentials.
- Per-paper bookmarks, notes, and remembered reading pages.
- Folder drag-and-drop, native folder picker, and keyboard shortcuts.

Your PDFs stay where they are. Indexing and reading work offline; the app does
not alter existing PDF files or upload PDFs. Explore only adds a PDF when you choose
**Add as seed**. **Sending a chat question transmits extracted
paper text, your question, and recent conversation to your chosen Bedrock model.**
It stores its index, notes, bookmarks, chat history, connection preferences, and
log in your operating system's application data directory. API keys and access
credentials are stored separately in the OS credential store or only in memory. A file removed from a folder disappears
from that library on refresh, but its saved notes are retained if it returns at
the same path. Overlapping folders can share the same paper record.

## Run from source

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```sh
uv sync
uv run papercraft
```

Python 3.12 is selected by `.python-version`; uv can install it automatically.
You can also open a library immediately:

```sh
uv run papercraft "/path/to/research papers"
```

Use a separate workspace for testing without touching your usual library:

```sh
uv run papercraft --data-dir ./local-state "/path/to/papers"
```

On Debian/Ubuntu, install desktop runtime dependencies if they are missing:

```sh
sudo apt-get install libegl1 libgl1 libfontconfig1 libdbus-1-3 libxkbcommon0 \
  libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
  libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxcb-xkb1 libx11-xcb1
```

Open **Settings → Appearance** to choose Fieldnotes, Margin, Moss, Prism, or Still.
Settings opens inside the main window. **Back to paper** returns to your open
paper and chat. The title bar, sidebar, reader controls, and chat follow your theme.
The book icon in the title bar opens the File, View, and Help menus.
Refresh checks for added, changed, or removed PDFs. The library also refreshes
on startup. **File → Re-extract all metadata** bypasses the cache after an
extraction upgrade. Folder contents are not watched continuously.

| Shortcut | Action |
| --- | --- |
| Ctrl/Cmd + O | Choose a folder |
| Ctrl/Cmd + F | Search the active library, PDF, or Explore map |
| Ctrl/Cmd + B | Toggle the library sidebar |
| Ctrl/Cmd + R | Refresh the library |
| Enter on a selected paper | Open the embedded reader |
| Ctrl/Cmd + Shift + A | Toggle Ask Anything |
| Ctrl/Cmd + , | Open Settings |
| Enter in chat / Shift + Enter | Send / insert a line break |
| Ctrl/Cmd + C in the reader | Copy the selected PDF text |
| Ctrl/Cmd + A in the reader | Select text on the current PDF page |
| Escape | Clear PDF selection, or return to the abstract |

## Explore papers

Use the **Reading / Explore** menu below the Papercraft logo (also available in
**View**) to switch workspaces. Reading retains your open page, notes, chat, and
unsent question. Explore uses the **Shared roots** layout: folder papers are
level 0, direct references level 1, their references level 2, and so on through
level 4. A referenced paper appears once with multiple incoming links; cycles
are drawn without recursively duplicating nodes. Depth is the shortest citation
distance from any selected seed.

1. Check the folder papers you want to use as seeds in the sidebar.
2. Choose the reference depth and click **Build map**. Changing depth after a
   completed discovery rebuilds the map using cached metadata where available.
3. Click a paper or use the keyboard-accessible **Select paper** control to
   inspect its abstract, metadata, and citing papers. Search highlights matching
   titles, authors, and years. Drag to pan, use the zoom buttons or Ctrl+wheel,
   and use **Fit** to reset the view. Large maps retain a readable minimum scale
   and can be panned rather than being shrunk into dots.
4. **Preview** shows the full metadata of a discovered reference. For local
   papers, **Preview in Reading** returns to the existing paper overview.
5. **Add as seed** downloads a PDF when Crossref supplies a PDF link and an
   explicit Creative Commons license. Otherwise it opens a local PDF picker.
   **Choose local PDF…** remains available when a download source exists but
   cannot be used. The PDF is validated, copied into the active folder without
   overwriting files, indexed, and included as a level-0 seed. The map then
   rebuilds around the expanded seed set. Imports are limited to 64 MB; encrypted
   or invalid PDFs must be replaced with a valid, unlocked copy. Existing notes,
   bookmarks, reading pages, and source files are preserved.

Discovery uses the public [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)
without an API key. Only seed titles and DOI identifiers are sent; PDF contents
and local paths are not uploaded. Responses are cached in the local database
for seven days, including across restarts. PDF downloads contact the public
source supplied in the metadata. All network and import operations run off the
UI thread and can be cancelled. A cancelled or failed discovery retains its
partial map; failed imports remove partial files.

Coverage depends on the bibliography deposited with Crossref. This is not a
full-text reference extractor: unindexed papers, preprints without a matching
record, and references without DOIs may not expand. Exact, unambiguous title
matches are used automatically. For an unmatched seed, **Link DOI…** lets you
supply its identity explicitly. Bibliographic entries without DOIs remain
visible with an explanation. The map is bounded to 200 papers and 50 outgoing
references per paper; truncation is reported, and fewer seeds can be selected
to inspect another branch. Discovery errors and unmatched references are never
replaced with invented metadata.

## Ask Anything and Bedrock

1. Open **Settings → AI connections**, name your connection, and enter its AWS region.
2. Choose **Bedrock API key**, **AWS access keys** (with an optional session
   token), or **AWS profile / credential chain**. An empty profile uses the
   standard AWS credential chain; named profiles can use existing AWS SSO/role
   configuration. Complete any AWS SSO login outside the app first.
3. Enter a model ID or inference-profile ID/ARN. **Load models and inference profiles**
   fetches text model IDs and active inference profiles; it requires catalog permissions. You can always enter
   a deployment ID manually. The app does not hardcode a provider or model list.
4. Choose the context and output limit. Leave temperature at **Model default**
   for models that do not accept a sampling temperature. Optional JSON parameters
   go to Bedrock's `additionalModelRequestFields`.
5. **Save** or **Save & test connection**, then open **Chat** beside your paper.
   Testing sends a small inference request, without paper text, and may incur charges.

This integration uses AWS **Converse**, with bearer authentication for Bedrock
API keys and SigV4 for AWS credentials. It supports providers/models exposed by
Converse and accepts deployment/inference-profile identifiers. An embedding,
image-only, InvokeModel-only, or otherwise incompatible model cannot be used as
a chat model. Account permissions, model access, regional availability, and
provider-specific parameter limits still apply. Catalog membership alone does
not establish Converse support or account access. The app reports errors and
keeps your question and selection ready to retry.

Credentials use Windows Credential Manager, macOS Keychain, or a supported Linux
desktop credential store through `keyring`. There is no plaintext fallback. If a
keyring is unavailable, choose **Use credentials for this session only** or an
AWS profile. Session credentials must be entered again after quitting. Saved
credentials appear masked when you select a connection. Leave them unchanged to
keep them, or edit the fields to replace them. Deleting a connection removes its
stored credentials.

Drag across text in the PDF, then click **Add to chat** in the reader toolbar or
right-click the selection. Selection is confined to one PDF page at a time.
Abstract text also has **Add to chat** in its context menu. The exact selection
is attached with its PDF page number; attaching does not send it. Quotes and
questions are limited to 12,000 characters each. Click a response's page button
to check the cited page in the embedded reader. Model citations can be mistaken;
page links are navigation aids, not verification of a claim.

Context modes:

- **Relevant passages:** local word matching selects up to 24,000 characters of
  paper text, carrying PDF page numbers. No embeddings or extra model requests.
- **Whole paper:** up to 120,000 characters in document order. The conversation
  records when the paper exceeded that limit. Very large documents are scanned
  up to two million extracted characters or 2,000 pages, whichever comes first.
- **Selection only:** sends the attached quote and question, with no other paper
  passages or previous chat. This is useful for limiting shared context.

Other modes include up to eight previous turns, bounded to 20,000 characters.
Answers appear when the model request completes. **Stop** discards an active
answer; an already-submitted AWS request may still finish and incur charges.
Switching papers cancels the pending answer and preserves your draft. Closing
waits for active work to finish, with bounded network timeouts. There are no
background Bedrock calls. **Clear chat** deletes the current paper's local history.
PDF passwords are used only in memory, never persisted.

### Scanned PDFs and local OCR

Selecting a paper starts background text preparation. Pages with usable text
skip OCR; scanned or sparse-text pages use the bundled RapidOCR PP-OCRv6 small
models on the CPU (about 32 MB of model weights). No GPU, cloud OCR service,
additional API key, or first-run model download is needed. A question sent while
preparation is running waits for the text before contacting Bedrock. The reader
and chat show page progress. Switching papers cancels preparation after the
current page, and reopening resumes from cached pages.

Recognized text is cached beside the library in SQLite, with PDF page numbers
for citations. Changing the PDF invalidates its cache. Password-protected PDFs
must be unlocked in the reader; their extracted text stays in memory. The source
PDF is never modified. OCR supplies chat context; it does not add a selectable
text layer to the original scan. OCR can misread equations, tables, unusual
layouts, and poor scans; check the original page for precise notation.

### Markdown and equations

Chat messages support headings, emphasis, strikethrough, lists, blockquotes,
tables, footnotes, links, inline code, and fenced code blocks. Mathematical
expressions use `$...$` or `\(...\)` inline and `$$...$$` or `\[...\]` for display.
Equation/align environments also work without delimiters when placed in their
own block. Fractions, roots, sums, integrals, matrices, cases, aligned equations,
AMS/mathtools notation, and explicit equation tags are supported.

Qt's native text document renders Markdown; bundled MathJax runs in an isolated
V8 context to generate vector paths, which Qt SVG paints directly. No webview,
CDN, network connection, Node installation, or system TeX installation is needed.
Wide equations, tables, and code can scroll horizontally within a message without
stretching the chat sidebar. Model answers prepare their equations in the chat
worker, and rendered paths are cached for subsequent display and theme changes.

Use a message's **Copy** button or **Copy Markdown** context-menu action to copy
its original Markdown/LaTeX. Copying selected rendered text preserves equations
as LaTeX instead of placeholder characters. External links open only when clicked;
remote/local images remain descriptive alt text, and raw HTML is displayed
literally. The renderer never loads model-supplied files, scripts, or stylesheets.

This is a mathematical LaTeX renderer, not a full TeX document compiler. Arbitrary
LaTeX packages, TikZ, and shell/file commands are not supported. Incomplete,
unsupported, or excessively complex equations remain visible as their source;
the rest of the answer still renders. Each equation has source-size, execution-time,
and engine-memory limits.

## Installers and releases

The [desktop workflow](.github/workflows/desktop.yml) tests and packages these targets:

| Platform | Output | Build runner |
| --- | --- | --- |
| Windows 10/11, x64 | Per-user `.exe` installer with uninstall and shortcuts | Windows 2022 |
| macOS 14+, Apple Silicon | `.dmg` with an Applications shortcut | macOS 15 ARM64 |
| macOS 14+, Intel | Separate x64 `.dmg` | macOS 15 Intel |
| Linux x64, Ubuntu 22.04+ / comparable glibc desktop | `.deb` and portable `.tar.gz` | Ubuntu 22.04 |

Pushes to `main`, pull requests, and manual workflow runs produce downloadable
GitHub Actions artifacts. Every job installs the locked dependencies, runs lint,
format checks, and tests, builds the standalone app, and smoke-tests actual PDF
rendering from the frozen executable. Windows also silently installs, tests,
and uninstalls the `.exe`; Linux verifies the staged package payload; macOS
verifies the generated DMG. Each artifact includes a SHA-256 checksum.

To release, update the version in both `pyproject.toml` and
`src/papercraft/__init__.py`, run `uv lock`, commit, and push a matching version tag
such as `v0.0.1-rc1`. Release-candidate tags (`vX.Y.Z-rcN`) publish as
GitHub prereleases; stable tags (`vX.Y.Z`) publish as ordinary releases. After **all four platforms pass**, the workflow publishes the
installers to a GitHub Release. The release job alone receives repository-content
write permission; ordinary builds use read-only permissions. A rerun replaces
assets for that tag.

After a successful desktop workflow (including release publication on tags),
the [cleanup workflow](.github/workflows/cleanup.yml) deletes older completed
runs of that desktop workflow, including their logs and Actions artifacts.
It keeps the successful run that triggered cleanup and any newer or active runs.
Failed builds do not trigger cleanup, so the last working build survives.
Published releases, release assets, and tags are preserved. Cleanup has only
Actions write permission and runs without checking out repository code.

**Signing:** Windows Authenticode certificates and Apple Developer signing /
notarization credentials are not configured. Current builds are suitable for
development distribution, not a signed public release. macOS bundles use
PyInstaller's default ad-hoc signing; they are not notarized. Platform trust
prompts may appear. No certificates or other secrets are needed to run CI.

## Build locally

Build on the operating system you are targeting; PyInstaller does not
cross-compile these installers. Windows requires Inno Setup 6. macOS uses the
built-in `hdiutil`; Linux `.deb` packaging requires `dpkg-deb`.

```sh
uv sync --group build
uv run --group build python scripts/build.py
uv run --group build python scripts/package.py
```

The standalone application is in `dist/`; installers and checksums are in
`artifacts/`. A `.deb` can be installed with `sudo apt install ./Papercraft-*.deb`.
For the portable Linux build, extract the archive and run `Papercraft/Papercraft`.
Native dependencies remain shared libraries and third-party notices accompany
the distribution. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Development checks

```sh
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run pytest -q
```

The tests generate real PDFs and exercise extraction, corrupt/scanned/encrypted
documents, incremental updates, cancellation, persisted state, native widgets,
all themes, embedded PDF rendering/search/selection, credential isolation,
Bedrock request signing, chat cancellation, per-paper history, Markdown structure,
LaTeX typesetting, equation copying, resource isolation, and theme changes. Bedrock tests
use mocked HTTP/SDK responses; they do not require credentials or call AWS. They run with Qt's offscreen
platform plugin so a display server is not needed. To smoke-test the whole app:

```sh
QT_QPA_PLATFORM=offscreen uv run python -m papercraft --smoke-test
```

## Current limits

Abstract extraction is heuristic and examines the first three pages. The app
explicitly reports missing abstracts, scanned PDFs, locked files, and parse
errors. It does not invent summaries or fetch metadata online. Background OCR
provides chat context for scanned pages when you open a paper.
Complex layouts may need to be read in the original PDF. Author names are shown
when embedded author metadata is available; publication dates are not inferred
from PDF creation timestamps. Titles inferred from front-page typography can
still need correction in the original file.

Index cancellation finishes the current PDF before stopping. Extremely large
or damaged PDFs can take time to parse. Notes are local to a file's absolute
path; automatic relocation, cloud synchronization, PDF annotations, and automatic
app updates are not implemented.

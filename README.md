<img src="assets/icon.svg" width="64" height="64" alt="Papercraft">

# Papercraft

A quiet, native desktop library for research papers. Choose a folder, browse your
PDFs and their abstracts, and read the original papers inside the app.

The desktop app in [`desktop/`](desktop) is built with **Electron, React and pdf.js**. Its
window talks to a headless Python service (`papercraft.backend`) over line-delimited JSON on
stdio. The service reuses the same SQLite library, indexing, OCR, metadata, Bedrock chat,
review, citation-map and annotation code as before, so both front ends share one library,
notes, chats and reviews. The original **Qt Widgets** window (`uv run papercraft`) is still
available while the desktop app replaces it. The HTML mockups in `mockups/` are design
references only.

In the desktop app, tags replace the old **Saved** bookmark: filter by any tag from the
sidebar or the library's **Filter** menu.

## What works

- Recursive, PDF-only folder indexing in a background worker, with progress and cancellation.
- Incremental refresh: unchanged PDFs reuse cached metadata.
- Paper titles from document metadata or prominent front-page text, with filename fallback.
- Extracted abstracts, available author metadata, page counts, and file sizes.
- Background recovery of missing library details using local OCR and Explore's shared scholarly lookup.
- Search by title, author, filename, or abstract; sort by title or file modification time.
- Collapsible, resizable sidebar, with an icon-only filter for saved papers and tags.
- Custom name-and-color tags, with multiple labels per paper and tag management in Settings.
- **Reading / Explore** workspace switch, preserving the open PDF and chat draft.
- **Shared roots** reference graph with 1–4 levels, shared-paper deduplication, and paper previews.
- **Seed and Survey** headings in the library: Explore maps only Seed papers; Survey papers are
  kept for a literature review. New PDFs start in Survey.
- **Add** imports a reference paper as a Seed or Survey paper, with any PDF found online.
- Five persistent themes: **Fieldnotes, Margin, Moss, Prism, and Still**.
- Native embedded PDF reader with page navigation, zoom, text search, selection, and password prompts.
- PDF pen, text/freehand highlighter, whole-mark eraser, undo/redo, PDF saving, and recovery drafts.
- **Ask Anything** in every theme, with a multi-paper picker inside the composer,
  saved source selections, on-demand reading tools, activity, and source/page citations.
- Native Markdown and offline LaTeX rendering, with selectable text and vector equations.
- Select a PDF passage or abstract text and **Add to chat** with its source page.
- Multiple AWS Bedrock connections, model catalog lookup, and OS-protected credentials.
- A **Notes** tab per library folder: text, checklists, pen, and highlighter pages that open
  beside the paper or expanded, with page links that jump the reader and PDF export.
- Per-paper bookmarks and remembered reading pages.
- Folder drag-and-drop, native folder picker, and keyboard shortcuts.

Your PDFs stay where they are. Indexing and reading work offline. Saving
annotations explicitly updates the PDF; **Save a copy…** leaves the original
unchanged. PDFs are not uploaded by the reader. Explore only adds a PDF when you
choose **Add**. **Sending a question shares selected-paper metadata,
your question, any attached passage, and recent conversation with your Bedrock model.
Paper text is sent only when the model calls reading tools.**
It stores its index, notes, bookmarks, chat history, connection preferences, and
log in your operating system's application data directory. API keys and access
credentials are stored separately in the OS credential store or only in memory. A file removed from a folder disappears
from that library on refresh, but its bookmark and reading page are retained if it
returns at the same path. Overlapping folders can share the same paper record.

## Run from source

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js 22.12 or
newer, then start the desktop app:

```sh
uv sync
cd desktop
npm install
npm run app            # build once and open the app
npm run dev            # or: hot-reload the window while you edit
```

The app starts the Python service from the repository's `.venv` (or `uv run` when there is
none). Set `PAPERCRAFT_PYTHON` to use another interpreter. `npm start -- --folder=/path/to/papers`
opens a folder immediately and `--data-dir=./local-state` keeps a separate test library.

| Desktop app shortcut | Action |
| --- | --- |
| Ctrl/Cmd + O · B · R | Choose a folder · toggle the sidebar · refresh the library |
| `/` or Ctrl/Cmd + F | Search the library or review; find inside an open PDF |
| Ctrl/Cmd + Shift + A | Toggle Ask Anything |
| V / P / H / E | Select, pen, highlighter, eraser in the reader |
| Ctrl/Cmd + S · Z · Shift + Z | Save annotations into the PDF · undo · redo |
| J / K, I / M / E / U, N, C, X, Z | Move, decide, note, cite, check and undo in a review |
| Space in a review | Open the paper, or preview its PDF if it isn't in your folder |
| `@` in a chat message | Mention another chat so the assistant can read it |

Select text in any chat message to **Add to message** or **Ask in side chat**. A side chat
floats beside the conversation, follows up on it, and is discarded when you close it.
Note pages take pen and highlighter ink and export to PDF. Ink uses the Qt notebook's format
and is measured from the page corner; the two apps lay text out slightly differently, so ink
drawn over text in one can sit a little off that text in the other.

Build an installer for the current operating system (a `.deb`, portable `.tar.gz` and
AppImage on Linux, an `.exe` installer on Windows, a `.dmg` on macOS):

```sh
cd desktop
npm run package        # freezes the Python service, builds the window, runs electron-builder
```

Installers land in `desktop/release/`. The app bundles its own Python service
(`packaging/service.spec`), so users need neither Python nor uv. Installed builds check GitHub
main in the background and link to the newest installer; source checkouts can **Install
update** and **Restart now**, which runs `uv sync` and rebuilds the window first. Turn
background checks off in **Settings → Updates**.

To run the classic Qt window instead:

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

Create labels in **Settings → Tags**, choosing a name and color for each. Select
an existing tag to rename or recolor it. In a paper’s overview, use **Add tags** or
**Edit tags** to select multiple labels; the tag icon in the top bar also works
while reading a PDF. Changes apply immediately and survive restarts and reindexing.
Type a new name in the paper’s tag picker and click **Create tag** or press Enter
to create and apply it immediately. New tags use the default blue; change their
color in **Settings → Tags**.
Deleting a tag removes its assignments without deleting papers, bookmarks, or notes.

The filter icon beside the library sort control combines **Saved only** with a
searchable tag checklist. Papers match **any** selected tag; Saved only and the
library search further narrow those results. The icon shows the number of active
filters. Use **Clear all** in the popup to reset tag and saved filters. Tags are
shared across folders; filters apply to the current folder and reset when changing
folders or restarting the app.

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
| Ctrl/Cmd + S in the reader | Save annotations into the PDF |
| Ctrl/Cmd + Z / platform redo in the reader | Undo / redo an annotation |
| P / H / E with PDF focus | Pen / highlighter / eraser |
| Escape | Close a tool menu, cancel drawing/select, or return to the abstract |

## Annotate PDFs

Use the annotation toolbar below page navigation. **Pen** draws with a mouse or
stylus using a fixed width. **Highlighter** defaults to selectable text; its menu
also offers **Freehand** for scans and figures. Use each tool's chevron for color
and thickness settings. Menus open directly below their buttons. **Eraser** removes
an entire supported mark; undo/redo includes erasing and works across pages.
Select mode retains Copy and Add to chat, and its context menu includes Highlight.

**Save** writes standard editable ink and highlight annotations into the open
PDF, with appearance streams for other readers. **Save a copy…** exports to another
location and keeps the original paper active; the original remains unsaved until
Save or Discard. Save runs in the background and preserves your page, zoom,
selection context, and any edits made while an earlier snapshot is being saved.
A failed save keeps both the original PDF and your current annotations intact;
retry Save or choose Save a copy. Changes made outside Papercraft prevent overwrite.

Unsaved annotations have a local recovery draft in the application data directory.
Leaving a dirty paper offers Save, Discard, or Cancel; reopening after an interruption
offers to restore a matching draft. Drafts are tied to the PDF's contents. Conflicted
or invalid drafts are retained, and are archived rather than applied to a different
PDF. Notebook pages and chat remain separate from PDF annotations.

Encrypted and signed PDFs remain readable, but annotation editing is disabled to
preserve their protection. Unsupported, hidden, locked, or complex third-party
annotations are preserved and cannot be erased. Pressure-sensitive ink, typed PDF
text, signatures, and collaborative annotations are not implemented.

## Explore papers

Use the **Reading / Explore** menu below the Papercraft logo (also available in
**View**) to switch workspaces. Reading retains your open page, notes, chat, and
unsent question. Explore uses the **Shared roots** layout: folder papers are
level 0, direct references level 1, their references level 2, and so on through
level 4. A referenced paper appears once with multiple incoming links; cycles
are drawn without recursively duplicating nodes. Depth is the shortest citation
distance from any seed.

1. The library sidebar groups folder papers under **Seed papers** and **Survey papers**.
   Explore maps only Seed papers; Survey papers are kept for your literature review and
   are never expanded on their own. PDFs found in a folder start in Survey. Move a paper
   with its right-click menu, the **Move to Seed/Survey** button on its overview, or the
   same button in Explore's paper details. Moves take effect immediately. When upgrading,
   each folder keeps the seeds of its most recently used saved map. In Explore, select a
   sidebar paper to find it on the map.
2. Choose the reference depth and click **Build map**. The map is saved for this
   folder, seed selection, and depth. Reopening the folder restores its last saved
   map without network requests or OCR. Changing depth or seeds restores a matching
   saved map; use **Build map** to generate a configuration you have not saved yet.
   An unseen seed PDF with a readable bibliography can show its citation cards
   while online matching runs. Select a card to see its original PDF citation.
   **Rebuild map** starts from known links, then checks for missing or updated
   references. Folder changes show a notice before rebuilding.
3. Click a paper card (or focus it with Tab and press Enter) to inspect its
   abstract, metadata, and citing papers. Paper details show when an abstract is
   being fetched and offer a retry after a timeout. **Expand references** loads
   the selected branch into the next column, up to level 4. Drag the divider beside the details
   sidebar to widen or narrow it. Sidebar and preview abstracts render inline and
   display LaTeX with the bundled offline math renderer; copying retains LaTeX,
   and wide equations can scroll horizontally. If an older saved map already lost
   publisher TeX during metadata cleanup, rebuild it once to recover the source.
   Search highlights matching
   titles, authors, and years. Each fixed-width level column has a pinned heading
   and its own vertical scrollbar, so paper cards stay readable at any map size.
   Use the horizontal scrollbar to reach later levels when the window is narrow.
   Connections are hidden until you select a paper. Only its incoming citation
   arrows are shown, and only while both endpoints are in view. Click empty space
   in a column to clear the selection. Scrolling one level does not move the others. Discovery
   notices can be dismissed with their × button to free up vertical space; build
   status is available in the Build/Rebuild button tooltip.
   Each column's pinned sort menu orders by year, incoming reference count, title,
   author, or conference/journal venue in either direction. **Filter** combines a
   text search, inclusive year and incoming-count ranges, venue (including unknown),
   and local PDF availability. The default puts the most cited papers on this map
   first, preserving bibliography order for ties. Incoming counts include citing papers in earlier
   columns; same-level links and cycles do not inflate them. Counts use the full
   map even when other columns are filtered. Missing years and venues sort last.
   The heading shows the visible and total paper counts; **Clear filters** resets
   just that column. Options survive map updates and workspace/theme changes,
   and reset when changing folders or restarting the app. Rebuild older saved maps
   to fetch venue metadata that was not previously stored.
4. **Preview** opens a discovered paper in a native PDF reader with page navigation,
   zoom, and text search, alongside an **Abstract and details** tab. It tries available
   PDF sources and caches validated downloads outside the library folder, so
   previewing does not add the paper to your library. If a readable online copy cannot be found, use
   **Choose local PDF…** or **Open paper page**. Downloads can be cancelled.
   **Add** can copy the previewed PDF into your folder as a Seed or Survey paper when
   you want to keep it. For local papers, **Preview in Reading** opens the full PDF directly.
5. **Add** asks whether the paper is a Seed or a Survey paper, then looks for a PDF
   the same way **Preview** does. If none is found, the paper is still added with its
   metadata and marked **PDF needed**; select it in Reading and use **Find PDF…** to
   choose the file yourself (papers without a PDF can also be removed from their
   right-click menu). **Choose local PDF…** adds a PDF you already have. The PDF is
   validated, copied into the active folder without overwriting files, and indexed. A new Seed paper becomes level 0 and the map
   rebuilds around the expanded seed set; a new Survey paper leaves the map unchanged. Imports are limited to 64 MB; encrypted
   or invalid PDFs must be replaced with a valid, unlocked copy. Existing notes,
   bookmarks, reading pages, and source files are preserved.

Reading, Explore, and PDF previews use one **MetadataResolver**, backed by eight
metadata services:

| Service | Metadata and citation support |
| --- | --- |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | Publisher DOI metadata, deposited outgoing references, batch DOI lookup |
| [DataCite](https://support.datacite.org/docs/api) | DOI registry metadata and explicit Cites/References relations |
| [OpenAlex](https://help.openalex.org/api/) | Title/DOI/work-ID lookup, abstracts, outgoing references, batched incoming citations |
| [Semantic Scholar](https://api.semanticscholar.org/api-docs/graphs) | Title/DOI lookup, abstracts, outgoing references, incoming citations |
| [Europe PMC](https://dev.europepmc.org/RestfulWebService) | Biomedical title/DOI lookup, abstracts, outgoing references, incoming citations |
| [arXiv](https://info.arxiv.org/help/api/user-manual.html) | Preprint titles, authors, abstracts and preview links; no bibliography API |
| [PubMed](https://eutilities.github.io/site/API_Key/usageandkey/) | Biomedical title/DOI search, abstracts and deposited DOI references |
| [DBLP](https://dblp.org/faq/How+to+use+the+dblp+search+API.html) | Computer-science title/DOI search, authors, years and venues; no abstracts or bibliography |

Basic lookup uses public endpoints without requiring credentials, subject to each
service's availability and usage limits. An unavailable service does not prevent
other providers from resolving a paper. DBLP and PubMed candidates require an
indexed DOI; arXiv preprints use their `10.48550/arXiv.…` identifiers. Papercraft checks PDF
metadata, XMP, and the first two text pages for DOI
and arXiv identifiers, then verifies them against registry metadata. It also
searches by title, author, and year, and looks up bibliographic references that
lack a DOI. Exact titles are accepted when unambiguous and consistent with the
available metadata; small title variations require supporting author evidence.
Competing matches are left unresolved instead of guessing.

OpenAlex provides an independent title search when registry matching fails,
including when Crossref is unavailable. It also fills missing abstracts and
references for a verified DOI. The inspector identifies the metadata sources;
existing publisher abstracts and bibliographies are preserved. Explore follows
explicit citation relationships. Papers identified by OpenAlex without a DOI can
still expand using their OpenAlex IDs.

For scanned or sparse first pages, Explore runs the bundled local OCR on at most
two pages and reuses the same fingerprinted page cache as Reading. Extracted or
OCR front matter provides short title search hints; these matches need supporting
author evidence, and near matches must pass the title checks. A local PDF abstract
is retained when online sources have none. OCR failure or a provider outage leaves
a retryable partial map rather than requiring manual DOI linking.

Queries send titles, authors, years, reference citations, identifiers, and short
front-matter search hints to the metadata services. PDF files and local paths
stay on your device. Responses (including confirmed missing identifiers) are
cached locally for seven days, including across restarts. Full saved maps have no
automatic expiry. An interrupted rebuild preserves the last finished saved map;
a first, incomplete discovery can be restored as a partial map.

Discovery uses 16 concurrent paper lookup workers (configurable up to 32 in the
resolver API), pooled HTTP connections, and bounded parallel field completion.
Provider selection accounts for pacing, active requests and observed latency.
Provider budgets and duplicate-request suppression are shared across resolver
instances in the same app, so Reading and Explore cannot independently exhaust
the same service budget. Duplicate requests and complete paper resolutions are
coalesced, with cancellation-aware waits and separate raw-response and merged-work
caches. Cache reuse never changes a verified paper identity.

Rate-limited or unavailable providers enter a temporary cooldown immediately;
lookup continues through other sources without waiting through retries. Both
numeric and HTTP-date `Retry-After` values are honored in full. Advertised rate
and concurrency limits override defaults; arXiv is limited to one connection and
one request every three seconds, and PubMed to fewer than three requests per
second. Services recover automatically after cooldown. Failures are retryable
and are never cached as missing papers.

Known references are prefetched through OpenAlex and Crossref batches, with
Semantic Scholar POST batches for remaining DOI misses and incomplete records,
in groups of up to 50.
Explore checks references independently from abstracts. Cached citation links
are shared across maps and published before new lookups. Explore scans at most
16 pages from the end of a seed PDF for a text bibliography while checking
online sources. If the PDF is scanned or has an unusual bibliography layout,
online sources can still supply references. Interactive lookup phases have
a four-second budget and leave discovered links visible when a source stalls.
Abstracts are fetched separately when a reference is inspected. Progress
redraws are throttled so large maps do not redraw per request.

Enable **Parents** in Explore to follow incoming citations up to two levels
to the left of the seeds. Papercraft batches OpenAlex lookups and distributes
work across OpenAlex, Semantic Scholar, and Europe PMC based on available
identifiers, latency, pacing, and queued requests. It tries another source
when a lookup is unavailable or returns no papers, keeps pages already
discovered during interruptions, and reuses complete per-paper results across
maps for seven days.
PDF downloads contact the public source supplied in the metadata. All network
and import operations run off the UI thread and can be cancelled. A cancelled or
failed discovery retains its partial map; failed imports remove partial files.

A yellow **!** appears on a paper only when automatic matching finishes without
a unique paper identity. It appears on the map, in the paper selector, and beside
unmatched folder papers. Select the paper (or its sidebar row) and use **Link DOI…**
for manual linking as a last resort. Links are saved for future builds. Resolved
folder papers offer **Change DOI…** for corrections. Papers still awaiting lookup,
network errors, and papers with no deposited references do not get this warning.

Coverage depends on the bibliographies available from the metadata services.
Some papers have no matching indexed record or available references, so their
branches may not expand. This is not a full-text bibliography extractor. The map
is bounded to 200 papers, 50 outgoing references per paper, and
400 network requests per build. Space is shared across the requested levels and
sampled across seed/parent bibliographies so level 1 cannot consume the entire
map before deeper levels are explored. All requested columns remain visible;
empty levels and discovery notices explain when available metadata cannot reach
the selected depth. Limits are reported and fewer seeds can be
selected to inspect another branch. Cached responses do not count toward the
request limit. Discovery errors and unmatched references are never replaced with
invented metadata.

## Ask Anything and Bedrock

1. Open **Settings → AI connections**, name your connection, and enter its AWS region.
2. Choose **Bedrock API key**, **AWS access keys** (with an optional session
   token), or **AWS profile / credential chain**. An empty profile uses the
   standard AWS credential chain; named profiles can use existing AWS SSO/role
   configuration. Complete any AWS SSO login outside the app first.
3. Enter a model ID or inference-profile ID/ARN. **Load models and inference profiles**
   fetches text model IDs and active inference profiles; it requires catalog permissions. You can always enter
   a deployment ID manually. The app does not hardcode a provider or model list.
4. Optionally set an output limit. Leave temperature at **Model default**
   for models that do not accept a sampling temperature. Optional JSON parameters
   go to Bedrock's `additionalModelRequestFields`.
5. **Save** or **Save & test connection**, then open **Chat** beside your paper.
   Testing sends a small inference request, without paper text, and may incur charges.

This integration uses AWS **Converse**, with bearer authentication for Bedrock
API keys and SigV4 for AWS credentials. It requires a model supporting
Converse tool use and accepts deployment/inference-profile identifiers. An embedding,
image-only, InvokeModel-only, or otherwise incompatible model cannot be used as
a chat model. Account permissions, model access, regional availability, and
provider-specific parameter limits still apply. Catalog membership alone does
not establish Converse tool support or account access. The app reports errors and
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

Chat can search and read papers in the active library folder with any selection,
including an empty selection. Use the paper picker at the bottom left of the message
box to tell the model which papers to focus on. The first open paper is selected for
a new reading session, and the picker shows **+** when the selection is empty. Click
it to search the folder, select papers, or clear the selection. Selection changes
apply immediately. Escape or clicking outside
closes the picker. Arrow keys navigate, and Space or Enter toggles a paper. The
compact menu uses one-line titles with full metadata in tooltips; passage-bound
sources show a lock and a **Passage** label. Attached passages retain their paper
reference until the passage is removed. Source choices are saved per conversation.
The model selector sits beside the source control inside the composer, which grows
from a compact initial height as the question gets longer.

The initial request includes the local library's paper count and a separate list
of up to 20 selected paper references. The model can use these tools on demand:

- **list_papers:** browse local papers or find them by title, author, year, DOI,
  or abstract keywords. Results are paginated, with a scope for selected papers.
- **search_papers:** local word matching across any number of identified PDFs,
  returning the 8 best-matching pages by default. The model can request 1–50.
- **read_paper:** the complete text of a requested PDF page. PDF text extraction
  and OCR have no page-count or character cap.
- **search_research:** find publications by topic, keywords, title, or author, or
  look up a DOI or OpenAlex ID. Results include bibliographic details, available
  abstract excerpts, and links the assistant can cite. The tool works with an
  empty paper selection and requires no separate connector or API key. It sends
  the search query to scholarly metadata providers and shares Explore's cache,
  pacing, and fallback across providers. Each search returns up to five results
  by default, or up to ten when requested.

Local paper tools return all matching evidence. Independent calls in each model
response run concurrently, with shared per-paper text preparation. Native
PDFium/OCR access remains serialized for thread safety. **Settings → AI connections
→ Advanced settings → Max iterations** controls the number of model requests per
answer (default **20**), including a final request to answer using available evidence.
The model provider's context window still applies. Tool activity shows each call's
search, reading/OCR progress, completion, and errors; expand it after an answer to inspect the calls. Failed
reads are returned to the model explicitly. **Retry question** retries a completed
answer that encountered unavailable evidence. The protocol follows
[AWS's client-side Converse tool flow](https://docs.aws.amazon.com/bedrock/latest/userguide/tool-use-client-side.html).

Conversations are global across papers and folders. Open **All chats** from the
right chat sidebar to browse conversations grouped by last message activity, search
titles, messages, and sources, or resume a saved draft. Select a chat to open it in
the same sidebar.
**New chat** starts another conversation and preserves the previous one. Use the
pencil beside the title to rename it. **Settings → AI connections → Automatic chat
titles** controls the title connection and model; an empty model uses that
connection's model. Titles generate in the background after the first answer.
If naming is unavailable, the first question provides a fallback. Custom titles
are never overwritten. Existing paper-scoped histories migrate into this list.

Select content within any chat message to choose **Add to message** or **Ask in
side chat**. Context retains its text, formatting, originating conversation and
message, and citations. The context attachment can be removed before sending.
A side chat opens in a floating pane to the left of the main chat, within the
available screen. It is temporary: its messages, draft, and context stay in memory
and never enter the saved history. Closing the pane discards them and cancels any
active side-chat request. The main conversation and draft remain in place.

Up to eight previous complete turns are included, bounded to 20,000 characters;
previous full tool transcripts are not resent. **Stop** prevents further tool/model
calls; an already-submitted AWS request may still finish and incur charges. The
submitted question and stopped/failed attempt remain saved, with the draft ready
for editing or retrying. Changing papers preserves the active chat, draft, and
selected sources. Removing a paper from the active library stops the current
answer. Citation buttons open the original source and page. Closing waits for
background AI work with bounded network timeouts. Main-chat questions are saved
before requests start, and a failed answer save exposes **Retry save**. PDF
passwords stay in memory and are never persisted. You can also chat without papers.

### Connectors and web search

Open **Settings → Connectors → Web search**. **Tavily** is the available provider.
Enter a Tavily API key, enable web search, and save. The key uses the same OS
credential store as AI connections, under a separate connector entry; alternatively,
choose session-only storage. **Remove key** deletes the saved key and disables search.

When enabled, the assistant receives a **web_search** tool for external
information. Disabled connectors are
omitted from the model's tools, and disabling Tavily prevents subsequent searches.
Only model-generated search queries are submitted to Tavily; paper files and API
keys are not included in model context. Search results provide titles, URLs, and
content; the assistant is instructed to cite web evidence with clickable links
and distinguish it from paper evidence. Web calls share the parallel tool loop,
iteration setting, and visible activity/error reporting. Stop discards a pending
search result; a request already sent may complete and incur Tavily usage.

The integration uses the [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search).
Tavily's account limits and the model provider's context window still apply.

### Scanned PDFs and local OCR

After indexing, missing library metadata is enriched in the background. The first
three pages are read with the same local OCR engine used by chat. Reading and
Explore share one resolver, response cache, and abstract parser, using the same eight metadata services to fill missing authors, publication year,
abstract, and DOI when a confident match is available. Verified seed metadata found in Explore
also updates Reading immediately. Papers without a DOI can use a verified
OpenAlex record. Only identifiers and bibliographic search hints leave the
device; PDF files and body text stay local. No API key is needed.
The overview and search update automatically, with the metadata source shown
below the abstract. Existing metadata, notes, tags, bookmarks, and reading
position are preserved. Locked PDFs must still be unlocked in the reader.

Results are saved locally. Unsuccessful matches are cached for a day; connection
failures can be retried by refreshing after 15 minutes. **File → Re-extract all
metadata** clears the lookup cache immediately. If offline, recovered local text
is still available. Coverage varies, and some records omit abstracts. Older
metadata attempts are retried automatically with the expanded shared resolver.

Selecting a paper starts background text preparation. Pages with usable text
skip OCR; scanned or sparse-text pages use the bundled RapidOCR PP-OCRv6 small
models on the CPU (about 32 MB of model weights). No GPU, cloud OCR service,
additional API key, or first-run model download is needed. A question sent while
preparation is running can contact Bedrock with source references immediately;
a reading tool waits for local text/OCR when needed. The reader and chat show
page progress. Switching papers cancels preparation after the
current page, and reopening resumes from cached pages.

Recognized text is cached beside the library in SQLite, with PDF page numbers
for citations. Changing the PDF invalidates its cache. Password-protected PDFs
must be unlocked in the reader; their extracted text stays in memory. The source
PDF is never modified. OCR supplies library metadata and chat context; it does
not add a selectable text layer to the original scan. OCR can misread equations, tables, unusual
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

Notes accept the same LaTeX delimiters and environments. An equation renders as
soon as the caret leaves it, and clicking it (or pressing Backspace/Delete into
it) reopens the source for editing. The **Σ** tool wraps the selection as inline
math. Invalid LaTeX stays as text with a red underline, a lone `$` such as
"$5 and $10" stays literal, and notes save and copy the original LaTeX.
Display math written over several lines is saved on one line.

This is a mathematical LaTeX renderer, not a full TeX document compiler. Arbitrary
LaTeX packages, TikZ, and shell/file commands are not supported. Incomplete,
unsupported, or excessively complex equations remain visible as their source;
the rest of the answer still renders. Each equation has source-size, execution-time,
and engine-memory limits.

## Installers and releases

Installers are built locally on each target platform (see [Build locally](#build-locally));
the repository has no hosted build CI. A cleanup workflow
([`.github/workflows/cleanup.yml`](.github/workflows/cleanup.yml)) runs daily and whenever a
release is published. It keeps the two newest workflow artifacts and the two newest published
releases and deletes the rest; deleted releases keep their Git tags. Run it from the Actions tab
with **dry run** to preview what it would delete.

| Platform | Output |
| --- | --- |
| Windows 10/11, x64 | Per-user `.exe` installer with uninstall and shortcuts |
| macOS 14+, Apple Silicon | `.dmg` with an Applications shortcut |
| macOS 14+, Intel | Separate x64 `.dmg` |
| Linux x64, Ubuntu 22.04+ / comparable glibc desktop | `.deb` and portable `.tar.gz` |

The packaging script smoke-tests PDF rendering from the frozen executable. On
Windows it also silently installs, tests, and uninstalls the `.exe`; on Linux it
verifies the staged package payload; on macOS it verifies the generated DMG. Each
installer gets a SHA-256 checksum.

To release, update the version in both `pyproject.toml` and
`src/papercraft/__init__.py`, run `uv lock`, commit, and push a matching version tag
such as `v0.0.1-rc1`. Build the installers on each platform, then attach them and
their checksums to a GitHub Release for that tag (a prerelease for `vX.Y.Z-rcN`).

**Signing:** Windows Authenticode certificates and Apple Developer signing /
notarization credentials are not configured. Current builds are suitable for
development distribution, not a signed public release. macOS bundles use
PyInstaller's default ad-hoc signing; they are not notarized. Platform trust
prompts may appear.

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
cd desktop && npm run build
PAPERCRAFT_TEST_FOLDER=/path/to/a/few/pdfs npm test   # drives the built app with Playwright
PAPERCRAFT_TEST_FOLDER=/path/to/a/few/pdfs PAPERCRAFT_TEST_ONLINE=1 node tests/features.mjs
```

`tests/features.mjs` covers side chats, chat mentions, note ink and PDF export, map column
filters and, with `PAPERCRAFT_TEST_ONLINE=1`, a live citation map and reference preview.


The tests generate real PDFs and exercise extraction, corrupt/scanned/encrypted
documents, incremental updates, cancellation, persisted state, native widgets,
all themes, embedded PDF rendering/search/selection, credential isolation,
Bedrock request signing, chat cancellation, global history and migration, temporary side chats, Markdown structure,
LaTeX typesetting, equation copying, resource isolation, and theme changes. Bedrock tests
use mocked HTTP/SDK responses; they do not require credentials or call AWS. They run with Qt's offscreen
platform plugin so a display server is not needed. To smoke-test the whole app:

```sh
QT_QPA_PLATFORM=offscreen uv run python -m papercraft --smoke-test
```

## Current limits

Abstract extraction is heuristic and examines the first three pages. The app
explicitly reports missing abstracts, scanned PDFs, locked files, and parse
errors. It does not invent summaries. Local OCR and confident Crossref matches
can fill missing library details; unavailable or ambiguous records stay missing.
Background OCR also provides chat context for scanned pages when you select a paper.
Complex layouts may need to be read in the original PDF. Author names come from
embedded metadata or matched records; publication dates are not inferred
from PDF creation timestamps. Titles inferred from front-page typography can
still need correction in the original file.

Index cancellation finishes the current PDF before stopping. Extremely large
or damaged PDFs can take time to parse. Notebooks belong to a folder's absolute
path; automatic relocation, cloud synchronization, and automatic
app updates are not implemented.

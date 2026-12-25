<img src="assets/icon.svg" width="64" height="64" alt="Papercraft">

# Papercraft

**Reading at inference speed for the agentic era**

A quiet, native desktop library for research papers. Choose a folder, browse your
PDFs and their abstracts, and read the original papers inside the app.

## Screenshots

<img src="assets/screenshots/library.png" width="720" alt="The library, with continue reading, search, tags, and Seed and Survey shelves">

<img src="assets/screenshots/overview.png" width="720" alt="A paper overview, with authors, abstract, and actions to read, ask, or cite">

<img src="assets/screenshots/alphaxiv.png" width="720" alt="The alphaXiv tab, with the paper in alphaXiv's reader and a citation preview">

<img src="assets/screenshots/explore.png" width="720" alt="Explore's shared-roots citation map">

The app in [`desktop/`](desktop) is built with **Electron, React and pdf.js**. Its window
talks to a headless Python service (`papercraft.backend`) over line-delimited JSON on stdio.
The service owns the SQLite library, indexing, OCR, metadata, Bedrock chat, review,
citation-map and annotation code. The HTML mockups in `mockups/` are design references only.

Tags replace the old **Saved** bookmark: filter by any tag from the sidebar or the library's
**Filter** menu.

## What works

- Recursive, PDF-only folder indexing in a background worker, with progress and cancellation.
- Incremental refresh: unchanged PDFs reuse cached metadata.
- Paper titles from document metadata or prominent front-page text, with filename fallback.
- Extracted abstracts, available author metadata, page counts, and file sizes.
- Background recovery of missing library details using local OCR and Explore's shared scholarly lookup.
- Search by title, author, filename, or abstract, with sorting and tag filters.
- Custom name-and-color tags, with multiple labels per paper and tag management in Settings.
- **Library / Explore / Notes / Chats** in the sidebar, preserving the open PDF and chat draft.
- Background checks for new GitHub releases, with an install prompt and optional restart.
- Saved literature reviews per folder, keyboard screening, online scholarly search,
  review notes, citation keys and BibTeX export.
- **Shared roots** reference graph with 1–4 levels, shared-paper deduplication, and paper previews.
- **Seed and Survey** shelves in the sidebar: Explore maps only Seed papers; Survey papers are
  kept for a literature review. New PDFs start in Survey.
- **Add** imports a reference paper as a Seed or Survey paper, with any PDF found online.
- Six persistent themes: **Still, Fieldnotes, Margin, Moss, Prism, and Night**.
- Embedded PDF reader with page navigation, zoom, text search, selection, and password prompts.
- PDF pen, text/freehand highlighter, whole-mark eraser, undo/redo, PDF saving, and recovery drafts.
- **Ask Anything**, with a multi-paper picker inside the composer, saved source selections,
  on-demand reading tools, activity, and source/page citations.
- Markdown and offline LaTeX rendering in chats, notes and abstracts.
- Select a PDF passage or abstract text and **Add to chat** with its source page.
- An **alphaXiv** tab beside Overview and PDF that opens arXiv papers in alphaXiv's reader,
  with selections, page links and reading position shared with Papercraft.
- Multiple AWS Bedrock connections, model catalog lookup, and OS-protected credentials.
- A **Notes** tab per library folder: text, checklists, pen, and highlighter pages that open
  beside the paper or expanded, with page links that jump the reader and PDF export.
- Remembered reading pages.
- Native folder picker and keyboard shortcuts.

Your PDFs stay where they are. Indexing and reading work offline. Saving
annotations explicitly updates the PDF; **Save a copy…** leaves the original
unchanged. PDFs are not uploaded by the reader. Explore only adds a PDF when you
choose **Add** or **Add to library**. **Sending a question shares selected-paper metadata,
your question, any attached passage, and recent conversation with your Bedrock model.
Paper text is sent only when the model calls reading tools.**
The **alphaXiv** tab loads alphaxiv.org, which follows alphaXiv's privacy policy; finding a
paper's arXiv ID by title sends the title to arXiv. **Recommended** sends selected titles,
your question, keywords and filters to alphaXiv when you run a search. It looks up
result IDs on arXiv for full metadata. No local PDF, file path or review note is sent
by this feature.
Papercraft stores its index, notes, chat history, connection preferences, and
log in your operating system's application data directory. API keys and access
credentials are stored separately in the OS credential store or only in memory. A file removed from a folder disappears
from that library on refresh, but its tags and reading page are retained if it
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

Python 3.12 is selected by `.python-version`; uv can install it automatically.
The app starts the Python service from the repository's `.venv` (or `uv run` when there is
none). Set `PAPERCRAFT_PYTHON` to use another interpreter. `npm start -- --folder=/path/to/papers`
opens a folder immediately and `--data-dir=./local-state` keeps a separate test library.

| Shortcut | Action |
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
floats beside the conversation and stays out of chat history. By default, closing it discards it.
Note pages take pen and highlighter ink and export to PDF. Ink is measured from the page
corner, so ink drawn over text can sit a little off that text if the text later reflows.

Build an installer for the current operating system (a `.deb`, portable `.tar.gz` and
AppImage on Linux, an `.exe` installer on Windows, a `.dmg` on macOS):

```sh
cd desktop
npm run package        # freezes the Python service, builds the window, runs electron-builder
```

Installers land in `desktop/release/`. The app bundles its own Python service
(`packaging/service.spec`), so users need neither Python nor uv. Installed builds check GitHub
releases in the background. Use **Download update** and **Install and restart** in the
app. Source checkouts offer **Install update** and **Restart now**, which runs
`uv sync` and rebuilds the window first.
Turn background checks off in **Settings → About**.

Open **Settings → Appearance** to choose a theme. Refresh checks for added, changed, or
removed PDFs. The library also refreshes on startup. **Settings → About → Re-extract all
metadata** bypasses the cache after an extraction upgrade. Folder contents are not watched
continuously.

Create labels in **Settings → Tags**, choosing a name and color for each. Select
an existing tag to rename or recolor it. Changes apply immediately and survive restarts
and reindexing. Deleting a tag removes its assignments without deleting papers or notes.
Papers match **any** selected tag filter. Tags are shared across folders.

## Annotate PDFs

Choose a tool from the reader toolbar or press **V**, **P**, **H** or **E**. **Pen** draws
with a mouse or stylus. **Highlighter** defaults to selectable text and also offers
**Freehand** for scans and figures. **Eraser** removes an entire supported mark; undo/redo
includes erasing and works across pages. Select mode keeps Copy and Add to chat.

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

## Read in alphaXiv

Open a paper and choose **alphaXiv** next to Overview and PDF. Papercraft opens the
paper in [alphaXiv](https://www.alphaxiv.org)'s own reader, so citation previews, Skim
highlights and future reader updates appear without a Papercraft update. Papercraft
doesn't load the alphaXiv browser extension, and disables alphaXiv's built-in AI
assistant and selection AI toolbar so all AI features stay inside Papercraft.

Papercraft finds the arXiv ID from an arXiv DOI, the PDF's arXiv stamp or links, or a
unique exact title match on arXiv. If none of these find it, the tab says the paper isn't
on arXiv and offers **Open PDF tab**, since papers that aren't on arXiv can't open in
alphaXiv. If the paper does have an arXiv version, choose **Enter arXiv ID…** and paste an
ID or an arXiv or alphaXiv link; the arXiv ID chip in the tab's toolbar changes or clears
it.

Selecting text in alphaXiv shows Papercraft's **Add to chat**, **Side chat**, **Explain**
and **Copy** actions; right-click a selection for the same actions plus **Show page N in
the PDF tab**. Quotes keep their page. Chat and note page links jump within alphaXiv, the
tab remembers your reading page, **Link page** in Notes works there, and Papercraft
shortcuts such as Ctrl/Cmd + B and Ctrl/Cmd + Shift + A keep working. alphaXiv uses its
dark theme with Papercraft's Night theme. Links that leave alphaXiv open in your browser.

Papercraft manages one alphaXiv sign-in for the tab and recommendations. Choosing
**Sign in** in the tab opens Papercraft's alphaXiv sign-in window; enter your email.
If you usually sign in with Google, Apple or Hugging Face, enter the email associated
with that account and choose **Email me a one-time code**. Google refuses sign-in
inside apps, so Papercraft hides those provider buttons. Then choose **Continue to
Papercraft**, and the tab reloads signed in.

Page numbers follow the arXiv version alphaXiv shows, which can differ from your PDF.

## Explore papers

Choose **Explore** in the sidebar. The reader keeps your open page, notes, chat, and
unsent question while you are away.

### Recommended papers

In the Library, choose **Find related**, select papers and confirm the selection.
You can also use **Find related papers** in a paper’s menu or open **Explore →
Recommended** and choose your starting papers there. This keeps your Seed and
Survey shelves intact. The review picker determines where searches and saved
candidates go.

Choose **Connect alphaXiv** to sign in once for recommendations and the alphaXiv
tab, as described above. The sign-in window only shows alphaXiv's sign-in steps;
other links open in your browser. OAuth credentials stay in Electron’s main process and use
OS-backed encryption on disk where available. **This session only** means
Papercraft will forget the tokens on exit. **Disconnect** signs out of both and
keeps your saved searches.

1. Enter a focused question, such as “Which methods reported worse results on
   out-of-domain data?” Edit the suggested keywords to target exact method names.
   **Deep** is the default. Higher effort can take longer. Each **Find papers**
   request uses [alphaXiv assistant quota](https://www.alphaxiv.org/docs/mcp).
   You can read or screen papers while a search runs.
2. Try **Foundational** and **Newest** with the same question. Publication dates
   are inclusive limits. Choose **All searches** to see which papers recur, with
   each paper’s rank in the original searches. **Copy search log** copies the
   settings and ranked links before filtering. The last 12 searches per review
   are stored locally. Reopening one costs no quota. Delete a search with the
   trash button to remove its history without changing screening decisions.
3. **Hide known papers** filters by library identifiers, library title matches
   and review DOIs. Turn it off to inspect possible preprint and journal versions.
   Results cover identifiable arXiv papers. Check other databases via **Search
   online** and citation links via **Map** for wider coverage.
4. **Find relevant pages** sends the result’s arXiv link and your questions to
   alphaXiv. Compare the extracted text with **Verify in PDF** before citing it.
   Page numbers can differ between versions. **Use as starting paper** brings a
   discovery into your next search without requiring a download.
5. Check several candidates and choose **Add to review** for screening and
   citation export. **Add to library** can also fetch the PDF. Check authors and
   dates before citing, especially if only an abstract preview was available.

### Saved reviews

Every folder starts with a **Default review** that collects its library papers.
Choose **List** to screen them. Use **+** beside the review selector to start a
named review, either empty or with the current Seed papers. Each review remembers
its candidates, decisions, notes, bibliography, list selection, filters, sort
order and last submitted online query. Reopening a folder restores its active
review locally. The Seed and Survey shelves, citation map and citation keys
belong to the folder and are shared across its reviews.

- **Collect papers.** In List, select a sidebar paper to inspect it. Choose
  **Add to review** to keep it. **Add papers** can collect the current map or
  all the folder's papers. Individual map cards also offer **Add to review**.
  Adding the same identified work again preserves its decision and notes.
- **Search online.** Enter a topic, title, author, DOI or OpenAlex ID and
  press Enter or **Search**. This sends the query to the shared metadata
  services and returns up to ten works. No AI connection is required.
  Add individual results or use the checkboxes for several at once.
  **Add to review** stores metadata locally. **Add to library** also looks for
  a PDF and asks which shelf to use. Reviews keep their metadata when a PDF
  leaves the folder.
- **Screen and take notes.** With the list focused, use **J/K** to move,
  **I/M/E** to include, mark as maybe or exclude, and **U** to clear.
  A decision advances to the next unreviewed match. **Undo** reverses the
  latest decision or batch. Use **Space** to preview, **N** for a review
  note and **/** for search. The decision tabs and **Filters** narrow the
  list. Checked rows can be screened or cited together.
- **Cite and export.** Press **C** or select **Cite**. Edit the shared key,
  copy BibTeX, a LaTeX citation, Markdown, plain references or DOIs, or add
  papers to the review's **Bibliography**. The bibliography can add all
  included papers at once. **Save .bib…** exports the displayed set as UTF-8
  BibTeX regardless of the clipboard format. Check the metadata before
  submitting. Unclassified records use `@misc`, and missing DOIs are omitted
  from the DOI-only output.

### Citation map

Choose **Map** for the **Shared roots** layout. Seed papers are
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
4. **Preview** opens a discovered paper in a PDF reader with page navigation,
   zoom, and text search, alongside an **Abstract and details** tab. It tries available
   PDF sources and caches validated downloads outside the library folder, so
   previewing does not add the paper to your library. If a readable online copy cannot be found, use
   **Choose local PDF…** or **Open paper page**. Downloads can be cancelled.
   **Add** can copy the previewed PDF into your folder as a Seed or Survey paper when
   you want to keep it. Local papers open directly in the reader.
5. **Add** asks whether the paper is a Seed or a Survey paper, then looks for a PDF
   the same way **Preview** does. If none is found, the paper is still added with its
   metadata and marked **PDF needed**; select it in the library and use **Find PDF…** to
   choose the file yourself (papers without a PDF can also be removed from their
   right-click menu). **Choose local PDF…** adds a PDF you already have. The PDF is
   validated, copied into the active folder without overwriting files, and indexed. A new Seed paper becomes level 0 and the map
   rebuilds around the expanded seed set; a new Survey paper leaves the map unchanged. Imports are limited to 64 MB; encrypted
   or invalid PDFs must be replaced with a valid, unlocked copy. Existing notes,
   tags, reading pages, and source files are preserved.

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

Enable **Cited by** in Explore to follow incoming citations up to two levels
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
The exact selection is attached with its PDF page number; attaching does not
send it. Selecting abstract text in a paper's overview shows **Add selection to
chat**, which attaches it labelled as the abstract; **Ask about this paper**
focuses the chat on the whole paper. Quotes and
questions are limited to 12,000 characters each. Click a response's page button
to check the cited page in the embedded reader. Model citations can be mistaken;
page links are navigation aids, not verification of a claim.

Chat can search and read papers in the active library folder with any selection,
including an empty selection. Use the paper picker at the bottom left of the message
box to tell the model which papers to focus on. Opening a chat beside a paper
selects that paper by default; if you clear it, it stays cleared for that chat until
you restart Papercraft. Click the picker to search the folder, select papers, or clear
the selection. Selection changes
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
reads are returned to the model explicitly. The protocol follows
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
available screen. Its draft stays in memory and its messages never enter chat history.
Closing the pane cancels any active side-chat request. If you explicitly enable
side-chat collection, the research dataset retains submitted requests and responses.
The main conversation and draft remain in place.

Up to eight previous complete turns are included, bounded to 20,000 characters;
previous full tool transcripts are not resent. **Stop** prevents further tool/model
calls; an already-submitted AWS request may still finish and incur charges. The
submitted question and stopped/failed attempt remain saved, with the draft ready
for editing or retrying. Changing papers preserves the active chat, draft, and
selected sources. Removing a paper from the active library stops the current
answer. Citation buttons open the original source and page. Closing waits for
background AI work with bounded network timeouts. Main-chat questions are saved
before requests start. PDF
passwords stay in memory and are never persisted. You can also chat without papers.

### Local AI research data

**Settings → Privacy & data → AI research data collection** is off by default.
Choose a private local storage folder with **Choose folder…** or use the default
`research-data` directory under app data. Enable **Collect AI usage data on this
device** to start a separate dataset for future research and model training.
Papercraft does not upload it or make extra model requests for collection.

- New Bedrock chat attempts, automatic titles, tag suggestions and connection
  tests are recorded. There is no history import. A new request can still contain
  earlier conversation context, quotes, tool results from other chats, web results
  and text from PDFs, including unlocked pages.
- Each record includes the model, request settings, messages, tool schemas,
  tool arguments and results, elapsed timestamps, retries, token usage, sources,
  responses and completion status. Reasoning text and separate reasoning counts
  depend on what the provider returns. Encrypted reasoning is marked as redacted.
  Interrupted streams keep unfinished output and any token
  usage in the step's `partial` list.
- Side chats, full extracted text of unencrypted papers accessed by tools, and
  reading positions and saved PDF annotations each require a separate opt-in.
  PDF files and unsent drafts are not copied.
- Collection excludes connection credentials, transport headers and PDF passwords.
  **The database and exports are unencrypted.** Anything you type, or that appears
  in source material or model output, can still be sensitive. Avoid shared or
  cloud-synced folders. Check privacy, source licenses and provider terms before
  using or sharing an export.

Open a record under **Collected data** to inspect it and, while collection is on,
add a rating or correction. **Export JSONL…** writes one self-contained JSON
object per attempt or activity. Each chat episode groups attempts by conversation.
For replay, start with `request.messages`, use the current step's `system`, append
its assistant `message`, then append a user message containing the step's
`tools[].result` blocks in order. This rebuilds training conversations. Provider
reasoning signatures are dropped, so steps cannot be resubmitted to Bedrock as is.
Timestamps are Unix seconds. Ratings are human
feedback. Training eligibility and rewards are left for subsequent review.

Changing folders directs future records to the new location and leaves the old
database in place. Turning collection off keeps existing records. A settings
change or dataset deletion discards pending captures. If a write fails, the app
shows a warning and continues the AI task. Optional age and compressed size
limits prune older records on subsequent writes. SQLite can reuse freed space
without shrinking the file. **Delete episode** and **Delete all** only affect
the selected database. Chat history, source documents and previous exports are
independent.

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
below the abstract. Existing metadata, notes, tags, and reading
position are preserved. Locked PDFs must still be unlocked in the reader.

Results are saved locally. Unsuccessful matches are cached for a day; connection
failures can be retried by refreshing after 15 minutes. **Settings → About →
Re-extract all metadata** clears the lookup cache immediately. If offline, recovered local text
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

KaTeX renders equations offline inside the window. No CDN, network connection, or
system TeX installation is needed. Wide equations, tables, and code can scroll
horizontally within a message without stretching the chat sidebar.

Use a message's **Copy** button to copy its original Markdown/LaTeX. External links
open only when clicked; remote/local images remain descriptive alt text, and raw HTML
is displayed literally. The renderer never loads model-supplied files, scripts, or
stylesheets.

Notes accept the same LaTeX delimiters and environments, and save the original LaTeX.

This is a mathematical LaTeX renderer, not a full TeX document compiler. Arbitrary
LaTeX packages, TikZ, and shell/file commands are not supported. Incomplete,
unsupported, or excessively complex equations remain visible as their source;
the rest of the answer still renders.

## Updating Papercraft

**Settings → About** shows the running version and a **Check for updates** button with
the time of the last check. By default the app also checks shortly after launch and once
per hour while open; turn off automatic checks there to check only on request. Background
failures stay quiet. Use the manual check for an error message.

Papercraft updates only to published
[GitHub releases](https://github.com/aritroCoder/papercraft/releases), never to
unreleased commits on main. It compares its version with release tags (`vX.Y.Z` or
`vX.Y.Z-rcN`). Builds on a release candidate are offered newer candidates and final
releases; builds on a final release are offered final releases only. A newer release
shows **Update available** in the sidebar, and the app remembers it across restarts until
you install it. When GitHub's API rate limit is reached, the check reads the public
release feed instead. Updates rely on GitHub HTTPS and the repository's maintainers. They
have no separate publisher signature. Checks contact GitHub without sending library
files, notes or chat data.

- **Running from source.** **Install update** requires a clean checkout of `main`
  with `origin` pointing to this repository. It fetches the release tag and
  fast-forwards to its commit only. Local edits, untracked files, a different
  branch, a moved tag or diverging history stop the update. A checkout already
  ahead of the newest release has nothing to install. Papercraft never resets or
  stashes work. **Restart now** runs `uv sync --locked` (when uv is on PATH),
  reinstalls the window's npm packages, rebuilds the window and relaunches.
- **Installed desktop app.** Choose **Download update** to fetch the matching installer
  inside Papercraft. The app checks it against the release’s `SHA256SUMS.txt` before
  enabling **Install and restart**. On Windows the installer runs after the app exits.
  On macOS, run Papercraft from a writable Applications folder. Linux AppImages and
  extracted archives update in place and need a writable location. Debian packages
  request administrator approval through polkit (`pkexec`). Automatic checks only
  notify you. They never install an update without your approval.

## Installers and releases

Pushing a version tag (`vX.Y.Z` or `vX.Y.Z-rcN`) runs
[`.github/workflows/release.yml`](.github/workflows/release.yml), which verifies the tag and Python
test suite, builds installers on macOS (arm64 and x64), Windows (x64), and Linux (x64), generates
`SHA256SUMS.txt`, and publishes or updates the GitHub Release (marked as a prerelease for
`vX.Y.Z-rcN`). You can also trigger it manually from the Actions tab with an existing tag.

To build locally for your current operating system, run `npm run package` in `desktop/` (see
[Run from source](#run-from-source)); electron-builder does not cross-compile across OSes.

A cleanup workflow ([`.github/workflows/cleanup.yml`](.github/workflows/cleanup.yml)) runs daily
and whenever a release is published. It keeps the two newest workflow artifacts and the two newest
published releases and deletes the rest; deleted releases keep their Git tags. Run it from the
Actions tab with **dry run** to preview what it would delete.

| Platform | Output |
| --- | --- |
| Windows 10/11, x64 | Per-user NSIS `.exe` installer with uninstall and shortcuts |
| macOS, Apple Silicon or Intel | `.dmg` for the architecture it was built on |
| Linux x64 | `.deb`, portable `.tar.gz` and AppImage |

The packaging script freezes the Python service with PyInstaller and smoke-tests it over its
stdio protocol before electron-builder runs. A `.deb` can be installed with
`sudo apt install ./desktop/release/*.deb`.

The Windows installer also removes a Papercraft 0.0.1-rc20 or older (Qt) installation, which
used a separate Inno Setup installer, so only one Papercraft remains in the Start menu. Library
data, notes and chats are kept.

To release, update the version in both `pyproject.toml` and
`src/papercraft/__init__.py`, run `uv lock`, commit, and push a matching version tag
such as `v0.0.1-rc23`. GitHub Actions will build and attach all desktop installers automatically.
Publishing the release is what offers the update to existing installs.

**Signing:** Windows Authenticode certificates and Apple Developer signing /
notarization credentials are not configured. Current builds are suitable for
development distribution, not a signed public release. Platform trust prompts may
appear. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for bundled components.

## Development checks

```sh
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run pytest -q
cd desktop && npm run build
PAPERCRAFT_TEST_FOLDER=/path/to/a/few/pdfs npm test   # drives the built app with Playwright
PAPERCRAFT_TEST_FOLDER=/path/to/a/few/pdfs PAPERCRAFT_TEST_ONLINE=1 node tests/features.mjs
node --test tests/discovery.mjs                       # OAuth, token refresh and MCP transport
node tests/recommendations.mjs                        # built app with simulated consent and MCP results
npm run test:alphaxiv                                 # drives alphaXiv's live site; needs network
```

`tests/features.mjs` covers side chats, chat mentions, note ink and PDF export, map column
filters and, with `PAPERCRAFT_TEST_ONLINE=1`, a live citation map and reference preview.

The Python tests generate real PDFs and exercise extraction, corrupt/scanned/encrypted
documents, incremental updates, cancellation, persisted state, PDF annotation saving,
credential isolation, Bedrock request signing, chat cancellation, history migration,
metadata lookup and the desktop service's protocol. Bedrock tests use mocked HTTP/SDK
responses; they do not require credentials or call AWS.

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
path. Automatic relocation and cloud synchronization are not implemented.

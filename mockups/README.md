# Papercraft design previews

## Paper sources in the composer

[paper-sources.html](paper-sources.html) preserves the initial interactive exploration
for the source picker. The native UI has since been refined to a compact
Cursor-style composer and menu, with single-line paper rows and no Done button.
The exploration includes all five themes, default/empty selection,
the upward multi-select checklist, selected passages, tool activity, citations,
and read failures. Responses and tool calls in this preview are simulated.

## PDF pen, highlighter, and saving

Open [pdf-annotations.html](pdf-annotations.html) to review the proposed native
reader annotation toolbar in Fieldnotes, Margin, Moss, Prism, and Still.
Switch between **Pen & ink**, **Text highlighting**, and **Save & recover**.
Draw on the sample page, change colors/thickness, highlight the sample passage,
erase marks, undo/redo, and try Save or Save a copy. Reload to explore a simulated
recovery prompt. Browser storage holds sample draft state only, when available.

All paper content is fictional. PDF saving, copy, reopening, and recovery are
simulated; no PDF or application data is modified. Scenario buttons reset the
sample scene. The native application now implements this workflow; the prototype
remains a simulated design reference.

See the [implementation plan](../docs/pdf-annotations-plan.md) for the proposed
PDF persistence architecture, scope, edge cases, and acceptance criteria.

## Paper chat and AI settings

Open [paper-chat.html](paper-chat.html) directly in a browser. This self-contained
gallery previews the new features in **Fieldnotes, Margin, Moss, Prism, and Still**.
Each theme includes three interactive views:

- **Reading + chat:** toggle the chat sidebar, draft questions, view scripted
  responses, follow page citations, switch connections, and start a new chat.
- **Select & ask:** select any text in the sample paper or use the highlighted
  example. “Add to chat” attaches the passage and page reference without sending
  it. Edit the question, remove the quote, or send it to see a sample response.
- **AI settings:** configure multiple example Bedrock connections, choose API-key,
  AWS-profile, or access-key authentication, select a sample model, or enter a
  custom model ID, inference-profile ID, or deployment ARN. Advanced parameters
  and paper-context controls are also included.

No requests are sent, credentials are not persisted, and replies are scripted.
Use dummy credentials. All state is reset on reload. These changes are design
previews; the native Qt app is unchanged.

The model catalog is illustrative, not a current list from an AWS account.
Implementation should discover accessible models/profiles and validate their
chat capabilities, authentication, and region. Any provider can be represented
by an editable model/deployment identifier, but not every Bedrock model supports
the same chat API. Relevant AWS references:
[API keys](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html),
[model and deployment identifiers](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html),
[API compatibility](https://docs.aws.amazon.com/bedrock/latest/userguide/models-api-compatibility.html).

## Original design exploration

Open `index.html` directly in a browser. No build, server, dependencies, or network connection is needed.

The gallery contains ten interactive directions for a future cross-platform desktop app:

1. **Fieldnotes** — warm paper, olive, scholarly typography.
2. **Afterhours** — charcoal reading studio with amber accents.
3. **Margin** — blue ink and notebook-inspired marginalia.
4. **Atlas** — midnight indigo, a constellation, compact metadata.
5. **Index** — Swiss typography, precise rules, red accents.
6. **Moss** — forest-green library and an inset ivory reading sheet.
7. **Prism** — soft lilac and modular information cards.
8. **Source** — monospaced, terminal-inspired workspace.
9. **Folio** — sepia, classic book typography, editorial details.
10. **Still** — a minimal, neutral reading environment.

Choose a direction using the thumbnails or arrows. Each includes paper selection, title/author/year/tag search, sidebar collapse, an abstract, bookmarks, notes, and an in-app reader preview with page and zoom controls. Press `/` to search and Escape to return from the reader. Notes and bookmarks last for the current page session.

These are UI mockups, not the desktop app. All six papers, abstracts, metadata, and reader pages are fictional demonstration content. Folder selection/indexing and PDF rendering are simulated; no local files are accessed or uploaded. The eventual application should use a native desktop UI and a real embedded PDF reader.

# Papercraft design previews

## Research workspace redesign

The desktop app in [`../desktop`](../desktop) implements this design. Its library has no
**Saved** button; tags cover that job.

Open [workspace.html](workspace.html) in a browser. This standalone prototype
starts in a sample ML Research folder. It works offline with no setup.
Reload to reset the session. The native application and library are untouched.

The design gives the folder a permanent home in the sidebar. A paper in
**Continue reading** goes straight to the last page. A paper in the list opens
its overview first, so you can skim the abstract, change shelves, and cite it
before opening the PDF. The covers are original mathematical illustrations.
The paper thumbnails and page layouts are illustrative.

| Start here | Try this |
| --- | --- |
| [Library](workspace.html#library) | Search with `/`, filter by a tag, switch to the grid, or move a paper between Seed and Survey from its menu. |
| [Overview](workspace.html#overview) | Select a passage from the abstract and attach it to a question. |
| [Reader and chat](workspace.html#chat) | Open the source picker, follow a page citation, or use `P`, `H`, and `E` to draw, highlight, and erase. |
| [Notebook](workspace.html#notes) | Edit a note or task. Follow its page link to keep the note beside the paper. |
| [Chat history](workspace.html#chats) | Search by message or paper, then open a conversation. |
| [Review](workspace.html#explore) | Navigate with `J` and `K`, screen with `I`, `M`, or `E`, add a note with `N`, and cite with `C`. |
| [Shared roots](workspace.html#map) | Select a node to see incoming citations. Change reference depth or collect a paper into the active review. |
| [Settings](workspace.html#settings) | Switch between five palette studies, manage tags, or inspect the Bedrock connection form. |

Search, imports, PDF rendering and saving, citation links, AI answers, and
connection tests use sample data. No credentials, files, or network access are
needed. **Save .bib** downloads an actual sample file. The research summaries
and example references are for layout review only.

## Seed and Survey shelves

[seed-and-survey.html](seed-and-survey.html) splits the library into two shelves.
**Seed** papers are the ones Explore maps references and citations from.
**Survey** papers are kept in the folder for a literature review and never
change the map. Every library paper sits on exactly one shelf. Explore only
maps Seed papers; the old per-paper seed checkboxes are gone. PDFs found when a
folder is opened, or added to it outside the app, start in Survey and are marked
"new in folder" until moved. With no seeds, Explore shows an empty state.

Switch between **Library**, **Explore**, and **Preview dialog**, in all five themes.
In Explore and the preview dialog, **Add as seed** becomes **Add**, which asks
whether the paper goes to Seed or Survey. Move papers between shelves from a
sidebar row's **⋯** menu or the shelf switch on the paper overview. Moves happen
immediately with no confirmation; the notice offers Undo. Survey papers that a seed cites still appear on the map
with a dashed outline, but they are not expanded. Downloads, indexing, and map
rebuilds are simulated.

## Global conversations and rich follow-ups

[global-chats.html](global-chats.html) is an interactive proposal with five states:
**Conversation**, **All chats**, **Rich follow-up**, **Side chat**, and
**AI connections**. The controls above the application switch mockup states;
the actual chat selector is available only inside the right sidebar.

Try searching titles, messages, or sources; opening a conversation; renaming it
with the pencil; and starting a new chat. Select part of a message or table to
attach it to the next message or start a side chat. Quotes retain
formatting, their originating conversation/message, and sample citations.
The context card can be inspected, collapsed, or removed before sending.

The side chat floats over the paper to the left of the main chat. It is temporary:
its messages, draft, and selected context exist only in memory, never in browser
storage or the global history. Closing it discards the conversation. The main
chat and its draft stay in place. On narrow screens, the floating pane stacks
above the main chat. New saved conversations get sample automatic titles;
custom titles are preserved. Only AI connections exposes the chat-title
connection/model selectors. Chat history rows have no leading icons.

This mockup stores **demo state only** in browser storage when available, under
`papercraft-global-chat-design-v1`. Responses, automatic naming, connections, and
save indicators are simulated. No AI requests are sent from the mockup and application data is untouched.
The native Qt app now implements this workflow. Model choices here are illustrative.
The mockup adapts to the host theme and collapses the paper view on small screens.

The intended implementation must persist all main chats, drafts,
messages, partial responses, context attachments, and citations
independently of the selected paper or library. Starting a new chat, changing
papers, closing the sidebar, or restarting the app must preserve that history.
Temporary side chats must never be persisted or included in history.
Existing paper-scoped conversations should be retained when migrating. A local
save failure must be reported with a retry action, never labeled “Saved.”
Automatic title generation should use the dedicated configured connection/model,
fall back to the first message on failure, and never overwrite a manual title.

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

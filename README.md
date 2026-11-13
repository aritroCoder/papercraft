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
- Five persistent themes: **Fieldnotes, Margin, Moss, Prism, and Still**.
- Native embedded PDF reader with page navigation, zoom, text search, and password prompts.
- Per-paper bookmarks, notes, and remembered reading pages.
- Folder drag-and-drop, native folder picker, and keyboard shortcuts.

Your PDFs stay where they are. The app does not modify, copy, or upload them.
It stores its index, notes, bookmarks, preferences, and log in your operating
system's application data directory. A file removed from a folder disappears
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

Use the theme picker in the top-right corner or **View → Reading theme**.
Refresh checks for added, changed, or removed PDFs. The library also refreshes
on startup. **File → Re-extract all metadata** bypasses the cache after an
extraction upgrade. Folder contents are not watched continuously.

| Shortcut | Action |
| --- | --- |
| Ctrl/Cmd + O | Choose a folder |
| Ctrl/Cmd + F | Search the library, or search inside the open PDF |
| Ctrl/Cmd + B | Toggle the library sidebar |
| Ctrl/Cmd + R | Refresh the library |
| Enter on a selected paper | Open the embedded reader |
| Escape | Return to the abstract |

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
such as `v0.1.0`. After **all four platforms pass**, the workflow publishes the
installers to a GitHub Release. The release job alone receives write permission;
ordinary builds use read-only permissions. A rerun replaces assets for that tag.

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
all themes, and embedded PDF rendering/search. They run with Qt's offscreen
platform plugin so a display server is not needed. To smoke-test the whole app:

```sh
QT_QPA_PLATFORM=offscreen uv run python -m papercraft --smoke-test
```

## Current limits

Abstract extraction is heuristic and examines the first three pages. The app
explicitly reports missing abstracts, scanned PDFs, locked files, and parse
errors. It does not invent summaries, fetch metadata online, or perform OCR.
Complex layouts may need to be read in the original PDF. Author names are shown
when embedded author metadata is available; publication dates are not inferred
from PDF creation timestamps. Titles inferred from front-page typography can
still need correction in the original file.

Index cancellation finishes the current PDF before stopping. Extremely large
or damaged PDFs can take time to parse. Notes are local to a file's absolute
path; automatic relocation, cloud synchronization, PDF annotations, and automatic
app updates are not implemented.

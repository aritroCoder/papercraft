# Third-party software

Papercraft uses unmodified, dynamically loaded Qt/PySide6 shared libraries. The
standalone distribution keeps these libraries as separate files (the `_internal`
directory on Windows/Linux, and `Contents/Frameworks` on macOS). The source and
build instructions in this repository permit rebuilding against compatible
replacement libraries. No Qt WebEngine or browser renderer is used.

- **Qt / PySide6 / Shiboken**: LGPL-3.0 or applicable upstream alternative licenses.
  [Qt source](https://code.qt.io/cgit/qt/),
  [PySide source](https://code.qt.io/cgit/pyside/pyside-setup.git/),
  [Qt licensing and third-party attributions](https://doc.qt.io/qt-6/licenses.html).
  The exact package versions are recorded in `uv.lock`. Copies of LGPL-3.0 and
  GPL-3.0 are shipped in `licenses/`.
- **Qt PDF / PDFium**: Qt PDF and its bundled PDFium code retain their upstream
  licenses and copyright notices. See
  [Qt PDF attributions](https://doc.qt.io/qt-6/qtpdf-index.html),
  [matching Qt WebEngine/PDF sources](https://code.qt.io/cgit/qt/qtwebengine.git/),
  and [PDFium's license](https://pdfium.googlesource.com/pdfium/+/refs/heads/main/LICENSE).
- **pypdf**: BSD-3-Clause. [Source](https://github.com/py-pdf/pypdf).
  Its license is copied from the installed distribution into packaged builds.
- **Python**: Python Software Foundation License.
  [Source and license](https://www.python.org/downloads/source/).
- **PyInstaller bootloader**: GPL-2.0 with the PyInstaller exception permitting
  distribution of applications under their own terms.
  [License](https://pyinstaller.org/en/stable/license.html).

The full versions and distribution hashes for development and build tools are
also in `uv.lock`. See the referenced upstream source trees for component-specific
copyright notices and corresponding source.

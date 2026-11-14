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
- **RapidOCR / PaddleOCR models**: Apache-2.0. Bundled PP-OCRv6 small detection
  and recognition models and PP-OCR mobile orientation classifier run locally.
  [RapidOCR source and model attribution](https://github.com/RapidAI/RapidOCR),
  [PaddleOCR source](https://github.com/PaddlePaddle/PaddleOCR).
- **ONNX Runtime**: MIT. CPU inference for the bundled OCR models.
  [Source](https://github.com/microsoft/onnxruntime).
- **pypdfium2 / PDFium**: PDF rasterization and text extraction for the OCR worker.
  [Source and licenses](https://github.com/pypdfium2-team/pypdfium2).
- **OpenCV / NumPy / Pillow / Shapely / pyclipper / OmegaConf**: OCR image processing
  and configuration. Their installed license and notice files are included in
  packaged builds along with the OCR runtime and model notices.
- **Boto3 / Botocore / s3transfer / JMESPath**: AWS SDK and JSON querying dependencies.
  [Boto3 source](https://github.com/boto/boto3),
  [Botocore source](https://github.com/boto/botocore).
- **HTTPX / httpcore / AnyIO / h11 / certifi / idna**: HTTP transport and TLS support.
  [HTTPX source](https://github.com/encode/httpx).
- **keyring and platform backends**: native credential storage and supporting libraries.
  [Source](https://github.com/jaraco/keyring).
- **cryptography / cffi**: encrypted PDF support and platform cryptographic bindings.
  [Source](https://github.com/pyca/cryptography).
  Installed runtime dependencies and their license/notice files are collected
  recursively into `licenses/` when packaging.
- **markdown-it-py / mdit-py-plugins / mdurl**: Markdown parsing and extensions.
  [Source](https://github.com/executablebooks/markdown-it-py).
- **MathJax 3.2.2**: Apache-2.0. Bundled offline TeX-to-SVG code and font paths.
  [Source](https://github.com/mathjax/MathJax-src/tree/3.2.2).
  The license is included as `licenses/MathJax-LICENSE.txt`; build source and
  locked dependencies are in `tools/math-renderer/`.
- **MiniRacer / V8 / ICU**: isolated JavaScript execution for mathematical typesetting.
  [MiniRacer source](https://github.com/bpcreech/PyMiniRacer).
  Runtime license and third-party notice files are copied from the installed distribution.
- **Python**: Python Software Foundation License.
  [Source and license](https://www.python.org/downloads/source/).
- **PyInstaller bootloader**: GPL-2.0 with the PyInstaller exception permitting
  distribution of applications under their own terms.
  [License](https://pyinstaller.org/en/stable/license.html).

The full versions and distribution hashes for development and build tools are
also in `uv.lock`. See the referenced upstream source trees for component-specific
copyright notices and corresponding source.

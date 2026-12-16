# Third-party software

The desktop app is an Electron window over a frozen Python service. Electron's own
Chromium and Node.js notices ship with every installer.

## Desktop window

- **Electron / Chromium / Node.js**: MIT, with Chromium's bundled third-party licenses.
  [Source](https://github.com/electron/electron).
- **React / React DOM**: MIT. [Source](https://github.com/facebook/react).
- **PDF.js (pdfjs-dist)**: Apache-2.0. PDF rendering, text layer and find.
  [Source](https://github.com/mozilla/pdf.js).
- **KaTeX**: MIT. Offline TeX rendering in chats, notes and abstracts.
  [Source](https://github.com/KaTeX/KaTeX).
- **markdown-it**: MIT. [Source](https://github.com/markdown-it/markdown-it).
- **Lucide icons (lucide-react)**: ISC. [Source](https://github.com/lucide-icons/lucide).
- **Inter (@fontsource-variable/inter)**: SIL Open Font License 1.1.
  [Source](https://github.com/rsms/inter).

The exact JavaScript package versions are recorded in `desktop/package-lock.json`.

## Python service

- **pypdf**: BSD-3-Clause. [Source](https://github.com/py-pdf/pypdf).
  Its license is copied from the installed distribution into packaged builds.
- **RapidOCR / PaddleOCR models**: Apache-2.0. Bundled PP-OCRv6 small detection
  and recognition models and PP-OCR mobile orientation classifier run locally.
  [RapidOCR source and model attribution](https://github.com/RapidAI/RapidOCR),
  [PaddleOCR source](https://github.com/PaddlePaddle/PaddleOCR).
- **ONNX Runtime**: MIT. CPU inference for the bundled OCR models.
  [Source](https://github.com/microsoft/onnxruntime).
- **pypdfium2 / PDFium**: PDF rasterization and text extraction for the OCR worker.
  [Source and licenses](https://github.com/pypdfium2-team/pypdfium2),
  [PDFium's license](https://pdfium.googlesource.com/pdfium/+/refs/heads/main/LICENSE)
  (shipped as `licenses/PDFium-LICENSE.txt`).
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
- **Python**: Python Software Foundation License.
  [Source and license](https://www.python.org/downloads/source/).
- **PyInstaller bootloader**: GPL-2.0 with the PyInstaller exception permitting
  distribution of applications under their own terms.
  [License](https://pyinstaller.org/en/stable/license.html).

The full versions and distribution hashes for the Python service and its build
tools are in `uv.lock`. See the referenced upstream source trees for component-specific
copyright notices and corresponding source.

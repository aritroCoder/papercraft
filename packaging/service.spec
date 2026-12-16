# -*- mode: python ; coding: utf-8 -*-
# The Electron app's headless service. It only needs QtCore for the shared worker classes,
# so every other Qt module stays out of the bundle.
import subprocess
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
revision = root / "build" / "revision.txt"
revision.parent.mkdir(parents=True, exist_ok=True)
try:
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL
    ).strip()
except (OSError, subprocess.CalledProcessError):
    commit = "unknown"
revision.write_text(commit, encoding="ascii")
licenses = [(str(root / "packaging" / "licenses"), "licenses")]
if (root / "build" / "licenses").is_dir():
    licenses.append((str(root / "build" / "licenses"), "licenses"))

qt_gui = [
    "PySide6." + name
    for name in (
        "QtGui QtWidgets QtPdf QtPdfWidgets QtSvg QtSvgWidgets QtNetwork QtOpenGL "
        "QtOpenGLWidgets QtPrintSupport QtQml QtQuick QtQuickWidgets QtWebEngineCore "
        "QtWebEngineWidgets QtWebEngineQuick QtMultimedia QtDBus QtXml QtTest"
    ).split()
]
a = Analysis(
    [str(root / "packaging" / "service_launcher.py")],
    pathex=[str(root / "src")],
    datas=[
        (str(revision), "."),
        (str(root / "pyproject.toml"), "."),
        (str(root / "THIRD_PARTY_NOTICES.md"), "."),
        *licenses,
    ]
    + collect_data_files("rapidocr", includes=["*.yaml", "models/*.onnx"]),
    hiddenimports=[],
    excludes=[*qt_gui, "tkinter", "py_mini_racer", "papercraft.window", "papercraft.app"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="papercraft-service",
    console=True,
    strip=False,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="papercraft-service")

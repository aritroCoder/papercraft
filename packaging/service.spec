# -*- mode: python ; coding: utf-8 -*-
# The Electron app's headless service.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
licenses = [(str(root / "packaging" / "licenses"), "licenses")]
if (root / "build" / "licenses").is_dir():
    licenses.append((str(root / "build" / "licenses"), "licenses"))

a = Analysis(
    [str(root / "packaging" / "service_launcher.py")],
    pathex=[str(root / "src")],
    datas=[
        (str(root / "pyproject.toml"), "."),
        (str(root / "THIRD_PARTY_NOTICES.md"), "."),
        *licenses,
    ]
    + collect_data_files("rapidocr", includes=["*.yaml", "models/*.onnx"]),
    hiddenimports=[],
    excludes=["tkinter"],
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
    icon=str(root / "assets" / "icon.png"),
    strip=False,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="papercraft-service")

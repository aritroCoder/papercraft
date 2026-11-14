# -*- mode: python ; coding: utf-8 -*-
import sys
import tomllib
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

root = Path(SPECPATH).parent
version = tomllib.loads((root / "pyproject.toml").read_text())['project']['version']
icon = root / "build" / "icons" / ("papercraft.icns" if sys.platform == "darwin" else "papercraft.ico")
a = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root / "src")],
    binaries=collect_dynamic_libs("py_mini_racer"),
    datas=[(str(root / "THIRD_PARTY_NOTICES.md"), "."),
           (str(root / "packaging" / "licenses"), "licenses"),
           (str(root / "build" / "licenses"), "licenses"),
           (str(root / "assets" / "icon.svg"), "assets")]
          + collect_data_files("papercraft", includes=["assets/*.js"])
          + collect_data_files("rapidocr", includes=["*.yaml", "models/*.onnx"])
          + collect_data_files("py_mini_racer", includes=["icudtl.dat"]),
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtWebEngineQuick", "PySide6.QtQml", "PySide6.QtQuick"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="Papercraft",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, icon=str(icon),
)
collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Papercraft")
if sys.platform == "darwin":
    app = BUNDLE(
        collection, name="Papercraft.app", icon=str(icon),
        bundle_identifier="io.github.aritroCoder.papercraft",
        info_plist={
            "CFBundleShortVersionString": version.split("-")[0],
            "CFBundleVersion": version.replace("-rc", "fc"),
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "14.0",
            "NSHumanReadableCopyright": "Papercraft contributors",
        },
    )

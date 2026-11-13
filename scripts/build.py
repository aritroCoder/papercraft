"""Build and smoke-test the native application on the current operating system."""

import os
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare_assets():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance() or QGuiApplication([])
    icons = ROOT / "build" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    renderer = QSvgRenderer(str(ROOT / "assets" / "icon.svg"))
    image = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    image.save(str(icons / "papercraft.png"))
    with Image.open(icons / "papercraft.png") as bitmap:
        bitmap.save(icons / "papercraft.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        bitmap.save(icons / "papercraft.icns")
    app.processEvents()
    # Preserve license files supplied with all installed runtime distributions.
    licenses = ROOT / "build" / "licenses"
    licenses.mkdir(parents=True, exist_ok=True)
    for name in ("pypdf", "PySide6-Essentials", "PySide6-Pdf", "shiboken6"):
        dist = distribution(name)
        for entry in dist.files or []:
            if any(word in str(entry).lower() for word in ("license", "copying", "notice")):
                source = Path(dist.locate_file(entry))
                if source.is_file():
                    destination = licenses / name / str(entry).replace("..", "_")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(source.read_bytes())


def main():
    prepare_assets()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            str(ROOT / "packaging" / "papercraft.spec"),
        ],
        cwd=ROOT,
        check=True,
    )
    executable = (
        ROOT / "dist" / "Papercraft.app" / "Contents" / "MacOS" / "Papercraft"
        if sys.platform == "darwin"
        else ROOT
        / "dist"
        / "Papercraft"
        / ("Papercraft.exe" if sys.platform == "win32" else "Papercraft")
    )
    subprocess.run(
        [str(executable), "--smoke-test"],
        cwd=ROOT,
        check=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=90,
    )
    print(f"Built and smoke-tested: {executable}")


if __name__ == "__main__":
    main()

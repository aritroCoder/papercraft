"""Produce platform installers from an already tested PyInstaller build."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
ARTIFACTS = ROOT / "artifacts"


def linux():
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    stage = ROOT / "build" / "deb"
    if stage.exists():
        shutil.rmtree(stage)
    target = stage / "opt" / "papercraft"
    shutil.copytree(ROOT / "dist" / "Papercraft", target, symlinks=True)
    binary_dir = stage / "usr" / "bin"
    binary_dir.mkdir(parents=True)
    (binary_dir / "papercraft").symlink_to("/opt/papercraft/Papercraft")
    desktop = stage / "usr" / "share" / "applications"
    desktop.mkdir(parents=True)
    shutil.copy(ROOT / "packaging" / "papercraft.desktop", desktop)
    icons = stage / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    icons.mkdir(parents=True)
    shutil.copy(ROOT / "assets" / "icon.svg", icons / "papercraft.svg")
    control = stage / "DEBIAN"
    control.mkdir()
    installed_kb = sum(p.stat().st_size for p in target.rglob("*") if p.is_file()) // 1024
    (control / "control").write_text(
        f"Package: papercraft\nVersion: {VERSION.replace('-rc', '~rc')}\nArchitecture: {arch}\n"
        "Maintainer: Papercraft contributors <noreply@github.com>\n"
        "Section: science\nPriority: optional\n"
        f"Installed-Size: {installed_kb}\n"
        "Depends: libc6 (>= 2.35), libgl1, libegl1, libfontconfig1, libdbus-1-3, "
        "libxkbcommon0, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, "
        "libxcb-image0, libxcb-keysyms1, libxcb-render-util0, libxcb-xinerama0, "
        "libxcb-xkb1, libx11-xcb1\n"
        "Homepage: https://github.com/aritroCoder/papercraft\n"
        "Description: A native desktop library for research papers\n"
        " Index local PDFs, read abstracts, and open papers in an embedded PDF reader.\n",
        encoding="utf-8",
    )
    package = ARTIFACTS / f"Papercraft-{VERSION}-linux-{arch}.deb"
    subprocess.run(
        ["dpkg-deb", "--build", "--root-owner-group", str(stage), str(package)], check=True
    )
    archive = ARTIFACTS / f"Papercraft-{VERSION}-linux-{arch}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(ROOT / "dist" / "Papercraft", arcname="Papercraft")
        tar.add(ROOT / "packaging" / "papercraft.desktop", arcname="Papercraft/papercraft.desktop")
        tar.add(ROOT / "assets" / "icon.svg", arcname="Papercraft/papercraft.svg")
    # Verify the installable payload, not only the original build directory.
    subprocess.run(
        [str(target / "Papercraft"), "--smoke-test"],
        check=True,
        timeout=90,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )


def macos():
    stage = ROOT / "build" / "dmg"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    subprocess.run(
        ["ditto", str(ROOT / "dist" / "Papercraft.app"), str(stage / "Papercraft.app")], check=True
    )
    (stage / "Applications").symlink_to("/Applications")
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    dmg = ARTIFACTS / f"Papercraft-{VERSION}-macos-{arch}.dmg"
    subprocess.run(
        [
            "hdiutil",
            "create",
            "-volname",
            "Papercraft",
            "-srcfolder",
            str(stage),
            "-ov",
            "-format",
            "UDZO",
            str(dmg),
        ],
        check=True,
    )
    subprocess.run(["hdiutil", "verify", str(dmg)], check=True)


def windows():
    compiler = shutil.which("ISCC.exe") or str(
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Inno Setup 6"
        / "ISCC.exe"
    )
    subprocess.run(
        [
            compiler,
            f"/DAppVersion={VERSION}",
            f"/DAppVersionNumeric={VERSION.split('-')[0]}",
            str(ROOT / "packaging" / "windows.iss"),
        ],
        check=True,
    )
    installer = ARTIFACTS / f"Papercraft-{VERSION}-windows-x64-setup.exe"
    install_dir = ROOT / "build" / "installer-smoke"
    subprocess.run(
        [
            str(installer),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/SP-",
            f"/DIR={install_dir}",
            "/PAPERCRAFTSMOKE=1",
            "/NOCLOSEAPPLICATIONS",
            "/NORESTARTAPPLICATIONS",
        ],
        check=True,
        timeout=180,
    )
    subprocess.run(
        [str(install_dir / "Papercraft.exe"), "--smoke-test"],
        check=True,
        timeout=90,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    subprocess.run(
        [str(install_dir / "unins000.exe"), "/VERYSILENT", "/NORESTART"], check=True, timeout=90
    )


def main():
    ARTIFACTS.mkdir(exist_ok=True)
    {"linux": linux, "darwin": macos, "win32": windows}[sys.platform]()
    for artifact in ARTIFACTS.iterdir():
        if artifact.suffix in {".deb", ".gz", ".dmg", ".exe"}:
            with artifact.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            artifact.with_name(artifact.name + ".sha256").write_text(
                f"{digest}  {artifact.name}\n", encoding="utf-8"
            )
    print(f"Installers and SHA-256 checksums: {ARTIFACTS}")


if __name__ == "__main__":
    main()

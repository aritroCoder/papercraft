"""Commit-pinned main updates for Git checkouts and PyInstaller distributions."""

import os
import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import httpx

REPOSITORY = "aritroCoder/papercraft"
API = f"https://api.github.com/repos/{REPOSITORY}"
SHA = re.compile(r"[0-9a-f]{40}")
MAX_ARCHIVE = 64 * 1024 * 1024


class UpdateError(Exception):
    """A message suitable for display without Git output, credentials or HTTP bodies."""


@dataclass(frozen=True)
class Update:
    current: str
    target: str
    subject: str


def revision(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise UpdateError("Could not verify the GitHub commit ID.")
    return value


def latest(client):
    response = client.get(f"{API}/commits/main")
    response.raise_for_status()
    try:
        data = response.json()
        subject = data["commit"]["message"].splitlines()
        return revision(data["sha"]), subject[0][:180] if subject else ""
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise UpdateError("GitHub returned unreadable commit information.") from exc


def git(root, *args, timeout=12):
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes",
    }
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            env=env,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise UpdateError("Install Git to update this checkout.") from exc
    if result.returncode:
        raise UpdateError(
            "Git could not complete the update. Check origin, connectivity and "
            "local branch history. No reset or stash was attempted."
        )
    return result.stdout.decode("utf-8", errors="replace").strip()


class Checkout:
    def __init__(self, root):
        self.root = root

    def current(self):
        if not (self.root / ".git").exists():
            raise UpdateError("Use a Papercraft Git checkout or an update-enabled desktop build.")
        if git(self.root, "branch", "--show-current") != "main":
            raise UpdateError("Switch to the main branch before updating.")
        remote = git(self.root, "remote", "get-url", "origin").removesuffix(".git").casefold()
        if remote not in {
            prefix + REPOSITORY.casefold()
            for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
        }:
            raise UpdateError(f"This checkout's origin must point to github.com/{REPOSITORY}.")
        return revision(git(self.root, "rev-parse", "HEAD"))

    def verify(self, update):
        if self.current() != update.current:
            raise UpdateError("The checkout changed. Check for updates again.")
        if git(self.root, "status", "--porcelain", "--untracked-files=normal"):
            raise UpdateError(
                "This checkout has local changes. Commit or move them before "
                "updating. Papercraft will leave your files untouched."
            )

    def install(self, update, client):
        self.verify(update)
        git(
            self.root,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "origin",
            "refs/heads/main:refs/remotes/origin/main",
            timeout=90,
        )
        if git(self.root, "rev-parse", "refs/remotes/origin/main") != revision(update.target):
            raise UpdateError("GitHub main changed since the check. Check again to review it.")
        try:
            git(self.root, "merge-base", "--is-ancestor", update.current, update.target)
        except UpdateError as exc:
            raise UpdateError(
                "Local main is ahead of GitHub or has diverged. "
                "Papercraft cannot fast-forward this checkout."
            ) from exc
        self.verify(update)
        git(
            self.root,
            "-c",
            "merge.autoStash=false",
            "merge",
            "--ff-only",
            "--no-overwrite-ignore",
            update.target,
        )


def runtime(project):
    metadata = tomllib.loads(project.decode("utf-8"))["project"]
    return metadata["requires-python"], sorted(metadata["dependencies"])


def validate_archive(path, sha, project):
    revision(sha)
    prefix = f"papercraft-{sha}/"
    try:
        with ZipFile(path) as archive:
            if (
                archive.comment != sha.encode()
                or sum(info.file_size for info in archive.infolist()) > MAX_ARCHIVE * 3
            ):
                raise UpdateError("The archive does not match the requested commit or size limit.")
            for name in ("__init__.py", "app.py", "updates.py", "assets/mathjax.js"):
                archive.getinfo(prefix + "src/papercraft/" + name)
            if runtime(archive.read(prefix + "pyproject.toml")) != runtime(project):
                raise UpdateError(
                    "This update changes the Python runtime requirements. "
                    "Install a new desktop build to use it."
                )
            if archive.testzip() is not None:
                raise UpdateError("The downloaded update is corrupt.")
    except (BadZipFile, KeyError, ValueError, TypeError) as exc:
        raise UpdateError("The downloaded update is incomplete or incompatible.") from exc


class Bundle:
    def __init__(self, directory, active, project):
        self.directory = directory
        self.active = active
        self.project = project

    def current(self):
        return revision(self.active)

    def install(self, update, client):
        sha = revision(update.target)
        current = revision(update.current)
        if self.current() != current:
            raise UpdateError("The active build changed. Check for updates again.")
        pointer = self.directory / "current"
        if pointer.exists() and pointer.read_text().strip() != current:
            raise UpdateError("Another update is active. Restart Papercraft before updating.")
        comparison = client.get(f"{API}/compare/{current}...{sha}", params={"per_page": 1})
        comparison.raise_for_status()
        if comparison.json().get("status") != "ahead":
            raise UpdateError("This commit is not a forward update of the installed build.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
            archive = Path(tmp) / "download.zip"
            url = f"https://codeload.github.com/{REPOSITORY}/zip/{sha}"
            with client.stream("GET", url) as response, archive.open("wb") as output:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    if output.tell() + len(chunk) > MAX_ARCHIVE:
                        raise UpdateError("The update exceeds the download limit.")
                    output.write(chunk)
            validate_archive(archive, sha, self.project.read_bytes())
            archive.replace(self.directory / (sha + ".zip"))
            result = subprocess.run(
                [sys.executable, "--smoke-test", "--test-update", sha],
                env={
                    **os.environ,
                    "QT_QPA_PLATFORM": "offscreen",
                    "PYINSTALLER_RESET_ENVIRONMENT": "1",
                },
                timeout=120,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if result.returncode:
                raise UpdateError(
                    "The new code failed its desktop self-test. "
                    "The previous version is still active."
                )
            if pointer.exists() and pointer.read_text().strip() != current:
                raise UpdateError("Another instance changed the active update. Restart Papercraft.")
            pending = Path(tmp) / "current"
            pending.write_text(sha, encoding="ascii")
            pending.replace(pointer)


def backend():
    if getattr(sys, "frozen", False):
        return Bundle(
            sys._papercraft_updates, sys._papercraft_revision, Path(sys._MEIPASS) / "pyproject.toml"
        )
    return Checkout(Path(__file__).resolve().parents[2])


def execute(install=None):
    """Run only on the update worker. No paper, folder or chat data leaves the device."""
    try:
        target = backend()
        with httpx.Client(
            timeout=httpx.Timeout(20, connect=6), headers={"User-Agent": "Papercraft-Desktop"}
        ) as client:
            if install:
                target.install(install, client)
                return install
            current = target.current()
            sha, subject = latest(client)
            if current == sha:
                return None
            update = Update(current, sha, subject)
            if isinstance(target, Checkout):
                target.verify(update)
            return update
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (403, 429):
            raise UpdateError("GitHub is rate limiting requests. Try again later.") from exc
        raise UpdateError("GitHub could not provide this update. Try again later.") from exc
    except (httpx.HTTPError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("Update connection failed or timed out. Check your connection.") from exc
    except OSError as exc:
        raise UpdateError(
            "Could not access the update files. Check free space and permissions."
        ) from exc

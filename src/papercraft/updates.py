"""Release updates: installers link to the newest release, checkouts fast-forward to its tag."""

import html
import os
import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from papercraft import __version__

REPOSITORY = "aritroCoder/papercraft"
API = f"https://api.github.com/repos/{REPOSITORY}"
RELEASES = f"https://github.com/{REPOSITORY}/releases/"
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?")
FEED_LINK = re.compile(r'<link[^>]*rel="alternate"[^>]*href="([^"]+)"')


class UpdateError(Exception):
    """A message suitable for display without Git output, credentials or HTTP bodies."""


@dataclass(frozen=True)
class Update:
    version: str
    tag: str
    url: str
    current: str = ""
    target: str = ""


def version_key(text):
    """Sortable form of `1.2.3` or `v1.2.3-rcN`; a final release sorts after its candidates."""
    match = VERSION.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    major, minor, patch, candidate = match.groups()
    return int(major), int(minor), int(patch), candidate is None, int(candidate or 0)


def revision(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise UpdateError("Could not verify the GitHub commit ID.")
    return value


def feed_releases(client):
    """Published releases from the Atom feed, which isn't under the API's hourly limit."""
    response = client.get(RELEASES.removesuffix("/") + ".atom")
    response.raise_for_status()
    return [
        {"tag_name": url.rsplit("/", 1)[-1], "html_url": url, "draft": False, "prerelease": False}
        for url in map(html.unescape, FEED_LINK.findall(response.text))
    ]


def newest_release(client, current):
    """The newest published release above `current`. Final builds skip prereleases."""
    mine = version_key(current)
    if mine is None:
        raise UpdateError(f"Version {current} can't be compared with releases.")
    response = client.get(f"{API}/releases", params={"per_page": 30})
    fallback = response.status_code in (403, 429)
    if fallback:
        listed = feed_releases(client)
    else:
        response.raise_for_status()
        listed = response.json()
    candidates = []
    try:
        for item in listed:
            key = version_key(item["tag_name"])
            if item["draft"] or key is None or not item["html_url"].startswith(RELEASES):
                continue
            if mine[3] and (item["prerelease"] or not key[3]):
                continue
            candidates.append((key, item))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise UpdateError("GitHub returned unreadable release information.") from exc
    key, item = max(candidates, key=lambda c: c[0], default=(None, None))
    if key is None or key <= mine:
        if fallback:
            raise UpdateError("GitHub is rate limiting requests. Try again later.")
        return None
    tag = item["tag_name"]
    return Update(tag.removeprefix("v"), tag, item["html_url"])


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
            raise UpdateError("Use a Papercraft Git checkout to install updates.")
        if git(self.root, "branch", "--show-current") != "main":
            raise UpdateError("Switch to the main branch before updating.")
        remote = git(self.root, "remote", "get-url", "origin").removesuffix(".git").casefold()
        if remote not in {
            prefix + REPOSITORY.casefold()
            for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
        }:
            raise UpdateError(f"This checkout's origin must point to github.com/{REPOSITORY}.")
        return revision(git(self.root, "rev-parse", "HEAD"))

    def tag_commit(self, tag):
        if version_key(tag) is None:
            raise UpdateError("Could not verify the release tag.")
        peeled = f"refs/tags/{tag}^{{}}"
        listed = git(self.root, "ls-remote", "origin", f"refs/tags/{tag}", peeled, timeout=30)
        refs = {ref: sha for sha, _, ref in (line.partition("\t") for line in listed.splitlines())}
        return revision(refs.get(peeled) or refs.get(f"refs/tags/{tag}"))

    def verify(self, update):
        if self.current() != update.current:
            raise UpdateError("The checkout changed. Check for updates again.")
        if git(self.root, "status", "--porcelain", "--untracked-files=normal"):
            raise UpdateError(
                "This checkout has local changes. Commit or move them before "
                "updating. Papercraft will leave your files untouched."
            )

    def install(self, update):
        if version_key(update.tag) is None:
            raise UpdateError("Could not verify the release tag.")
        self.verify(update)
        git(
            self.root,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "origin",
            f"refs/tags/{update.tag}",
            timeout=90,
        )
        if git(self.root, "rev-parse", "FETCH_HEAD^{commit}") != revision(update.target):
            raise UpdateError("The release tag changed since the check. Check again to review it.")
        try:
            git(self.root, "merge-base", "--is-ancestor", update.current, update.target)
        except UpdateError as exc:
            raise UpdateError(
                "Local main is ahead of this release or has diverged. "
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


def execute(install=None, installed=False):
    """Run only on the update worker. No paper, folder or chat data leaves the device."""
    try:
        with httpx.Client(
            timeout=httpx.Timeout(20, connect=6), headers={"User-Agent": "Papercraft-Desktop"}
        ) as client:
            if installed:
                return newest_release(client, __version__)
            target = Checkout(Path(__file__).resolve().parents[2])
            if install:
                target.install(install)
                return install
            current = target.current()
            release = newest_release(client, __version__)
            if not release:
                return None
            commit = target.tag_commit(release.tag)
            if commit == current:
                return None
            update = replace(release, current=current, target=commit)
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

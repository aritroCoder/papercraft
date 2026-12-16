from dataclasses import replace

import httpx
import pytest

from papercraft import updates
from papercraft.updates import Checkout, Update, UpdateError, git, newest_release, version_key

PAGE = updates.RELEASES + "tag/"


def commit(root, value):
    (root / "feature.txt").write_text(value)
    git(root, "add", "feature.txt")
    git(root, "-c", "user.name=Demo", "-c", "user.email=test@example.org", "commit", "-m", value)
    return git(root, "rev-parse", "HEAD")


def tag(root, name, force=False):
    git(
        root,
        "-c",
        "user.name=Demo",
        "-c",
        "user.email=test@example.org",
        "tag",
        *(["-f"] if force else []),
        "-a",
        name,
        "-m",
        name,
    )


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "-b", "main")
    base = commit(remote, "original")
    local = tmp_path / "client"
    git(tmp_path, "clone", str(remote), str(local))
    tip = commit(remote, "update")
    tag(remote, "v1.0.0")

    # Keep the transport local while exercising all actual Git history and worktree checks.
    def run(root, *args, **kwargs):
        if args == ("remote", "get-url", "origin"):
            return "git@github.com:aritroCoder/papercraft.git"
        return git(root, *args, **kwargs)

    monkeypatch.setattr(updates, "git", run)
    change = Update("1.0.0", "v1.0.0", PAGE + "v1.0.0", base, tip)
    return Checkout(local), remote, change


def test_checkout_fast_forwards_to_the_release_tag(checkout):
    target, remote, change = checkout
    commit(remote, "unreleased")
    target.install(change)
    assert target.current() == change.target
    assert (target.root / "feature.txt").read_text() == "update"


@pytest.mark.parametrize("case", ["dirty", "untracked", "branch", "retagged", "diverged", "tag"])
def test_checkout_preserves_unexpected_local_or_remote_state(checkout, case):
    target, remote, change = checkout
    root = target.root
    if case == "dirty":
        (root / "feature.txt").write_text("local edits")
    elif case == "untracked":
        (root / "loose.txt").write_text("mine")
    elif case == "branch":
        git(root, "checkout", "-b", "work")
    elif case == "retagged":
        commit(remote, "moved")
        tag(remote, "v1.0.0", force=True)
    elif case == "diverged":
        change = replace(change, current=commit(root, "local commit"))
    elif case == "tag":
        change = replace(change, tag="--upload-pack=evil")
    before = (root / "feature.txt").read_bytes()
    with pytest.raises(UpdateError):
        target.install(change)
    assert git(root, "rev-parse", "HEAD") == change.current
    assert (root / "feature.txt").read_bytes() == before
    if case == "untracked":
        assert (root / "loose.txt").read_text() == "mine"


def test_check_rejects_unrelated_origin(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "remote", "add", "origin", "https://example.org/aritroCoder/papercraft.git")
    with pytest.raises(UpdateError, match="origin"):
        Checkout(tmp_path).current()


def test_versions_order_candidates_before_their_release():
    ordered = ["0.0.1-rc2", "v0.0.1-rc10", "0.0.1", "0.0.2-rc1", "0.1.0"]
    assert sorted(ordered, key=version_key) == ordered
    assert version_key("main") is None
    assert version_key("1.0.0-beta") is None


def release(tag, prerelease=False, draft=False, url=None):
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "html_url": url or PAGE + tag,
    }


def newest(current, items):
    def handler(request):
        assert request.url.path == "/repos/aritroCoder/papercraft/releases"
        return httpx.Response(200, json=items)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return newest_release(client, current)


def test_newest_release_skips_drafts_and_unexpected_pages():
    items = [
        release("v0.0.1-rc30", prerelease=True, draft=True),
        release("v0.0.1-rc25", prerelease=True, url="https://example.org/v0.0.1-rc25"),
        release("nightly", prerelease=True),
        release("v0.0.1-rc22", prerelease=True),
        release("v0.0.1-rc18", prerelease=True),
    ]
    found = newest("0.0.1-rc20", items)
    assert (found.version, found.tag) == ("0.0.1-rc22", "v0.0.1-rc22")
    assert (found.url, found.current, found.target) == (PAGE + "v0.0.1-rc22", "", "")


def test_newest_release_ignores_older_or_equal_releases():
    items = [release("v0.0.1-rc20", prerelease=True), release("v0.0.1-rc18", prerelease=True)]
    assert newest("0.0.1-rc20", items) is None
    assert newest("0.0.1-rc21", items) is None


def test_final_builds_skip_prereleases_and_candidates_take_finals():
    items = [release("v0.2.0-rc1", prerelease=True), release("v0.1.0"), release("v0.0.9")]
    assert newest("0.0.9", items).version == "0.1.0"
    assert newest("0.1.0-rc3", items).version == "0.2.0-rc1"
    assert newest("0.1.0", items) is None


def test_unreadable_versions_and_releases_raise_update_errors():
    with pytest.raises(UpdateError, match="compared"):
        newest("dev", [])
    with pytest.raises(UpdateError, match="unreadable"):
        newest("0.0.1", [{"tag_name": "v0.0.2"}])


def test_rate_limited_checks_read_the_release_feed():
    feed = f"""<feed>
      <link type="text/html" rel="alternate" href="{updates.RELEASES.removesuffix("/")}"/>
      <entry><link rel="alternate" type="text/html" href="{PAGE}v0.2.0-rc1"/></entry>
      <entry><link rel="alternate" type="text/html" href="{PAGE}v0.1.0"/></entry>
      <entry><link rel="alternate" type="text/html" href="https://example.org/v9.0.0"/></entry>
    </feed>"""

    def handler(request):
        if request.url.path.endswith("/releases"):
            return httpx.Response(403, json={"message": "API rate limit exceeded"})
        assert str(request.url) == updates.RELEASES.removesuffix("/") + ".atom"
        return httpx.Response(200, text=feed)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        final = newest_release(client, "0.0.9")
        candidate = newest_release(client, "0.1.0-rc2")
        with pytest.raises(UpdateError, match="rate limiting"):
            newest_release(client, "0.2.0")
    assert (final.version, final.url) == ("0.1.0", PAGE + "v0.1.0")
    assert candidate.version == "0.2.0-rc1"


def test_tag_commit_reads_the_tagged_commit_from_origin(checkout):
    target, _, change = checkout
    assert target.tag_commit("v1.0.0") == change.target
    with pytest.raises(UpdateError):
        target.tag_commit("v2.0.0")
    with pytest.raises(UpdateError):
        target.tag_commit("--upload-pack=evil")

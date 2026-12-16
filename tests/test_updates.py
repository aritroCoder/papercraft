import httpx
import pytest

from papercraft import updates
from papercraft.updates import Checkout, Update, UpdateError, git

NEXT = "b" * 40


def commit(root, value):
    (root / "feature.txt").write_text(value)
    git(root, "add", "feature.txt")
    git(root, "-c", "user.name=Demo", "-c", "user.email=test@example.org", "commit", "-m", value)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "-b", "main")
    base = commit(remote, "original")
    local = tmp_path / "client"
    git(tmp_path, "clone", str(remote), str(local))
    tip = commit(remote, "update")

    # Keep the transport local while exercising all actual Git history and worktree checks.
    def run(root, *args, **kwargs):
        if args == ("remote", "get-url", "origin"):
            return "git@github.com:aritroCoder/papercraft.git"
        return git(root, *args, **kwargs)

    monkeypatch.setattr(updates, "git", run)
    return Checkout(local), remote, Update(base, tip, "update")


def test_checkout_fast_forward_to_exact_commit(checkout):
    target, _, change = checkout
    target.install(change, None)
    assert target.current() == change.target
    assert (target.root / "feature.txt").read_text() == "update"


@pytest.mark.parametrize("case", ["dirty", "untracked", "branch", "advanced", "diverged"])
def test_checkout_preserves_unexpected_local_or_remote_state(checkout, case):
    target, remote, change = checkout
    root = target.root
    if case == "dirty":
        (root / "feature.txt").write_text("local edits")
    elif case == "untracked":
        (root / "loose.txt").write_text("mine")
    elif case == "branch":
        git(root, "checkout", "-b", "work")
    elif case == "advanced":
        commit(remote, "too new")
    elif case == "diverged":
        change = Update(commit(root, "local commit"), change.target, "update")
    before = (root / "feature.txt").read_bytes()
    with pytest.raises(UpdateError):
        target.install(change, None)
    assert git(root, "rev-parse", "HEAD") == change.current
    assert (root / "feature.txt").read_bytes() == before
    if case == "untracked":
        assert (root / "loose.txt").read_text() == "mine"


def test_check_rejects_unrelated_origin(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "remote", "add", "origin", "https://example.org/aritroCoder/papercraft.git")
    with pytest.raises(UpdateError, match="origin"):
        Checkout(tmp_path).current()


def test_latest_uses_main_and_validates_id():
    def handler(request):
        assert str(request.url) == updates.API + "/commits/main"
        return httpx.Response(200, json={"sha": NEXT, "commit": {"message": "First line\n\nBody"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert updates.latest(client) == (NEXT, "First line")
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, json={"sha": "../unexpected", "commit": {"message": "text"}}
            )
        )
    ) as client:
        with pytest.raises(UpdateError):
            updates.latest(client)

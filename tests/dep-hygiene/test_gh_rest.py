"""Tests for the shared REST fallback helpers in plugins/dep-hygiene/lib/gh_rest.py.

Loads the module by path and stubs subprocess. No git, gh, or network.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "plugins/dep-hygiene/lib/gh_rest.py"
REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API"
PROXY = "http://local_proxy@127.0.0.1:41234/git/ryanspletzer/dotfiles\n"
URL = "https://github.com/ryanspletzer/dotfiles/pull/7"


@pytest.fixture(scope="module")
def rest() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gh_rest", MODULE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refusal_is_recognised(rest: ModuleType) -> None:
    assert rest.graphql_refused(REFUSAL)
    assert not rest.graphql_refused("HTTP 401: Bad credentials")
    assert not rest.graphql_refused(None)


@pytest.mark.parametrize(
    "url",
    ["https://github.com/ryanspletzer/dotfiles.git", "git@github.com:ryanspletzer/dotfiles", PROXY],
)
def test_remote_repo(rest: ModuleType, url: str) -> None:
    assert rest.remote_repo(url) == "ryanspletzer/dotfiles"


def test_pull_path(rest: ModuleType) -> None:
    assert rest.pull_path(URL) == "repos/ryanspletzer/dotfiles/pulls/7"
    assert rest.pull_path("not a url") is None


def stub(
    monkeypatch: pytest.MonkeyPatch, rest: ModuleType, gh_create: tuple[int, str]
) -> list[list[str]]:
    """Stub subprocess.run; ``gh_create`` is (returncode, stderr) of gh pr create."""
    calls = []

    def fake(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "create"]:
            code, err = gh_create
            if code:
                raise subprocess.CalledProcessError(code, cmd, "", err)
            return subprocess.CompletedProcess(cmd, 0, f"{URL}\n", "")
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, PROXY, "")
        return subprocess.CompletedProcess(cmd, 0, f"{URL}\n", "")

    monkeypatch.setattr(rest.subprocess, "run", fake)
    return calls


def test_create_pr_uses_gh_pr_create_when_it_works(
    rest: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub(monkeypatch, rest, (0, ""))
    assert rest.create_pr(Path("/repo"), "chore/x", "main", "chore: x", "Body.") == URL
    assert len(calls) == 1


def test_create_pr_falls_back_to_rest_on_the_refusal(
    rest: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub(monkeypatch, rest, (1, REFUSAL))
    assert rest.create_pr(Path("/repo"), "chore/x", "main", "chore: x", "Body.") == URL
    assert calls[-1] == [
        *("gh", "api", "--method", "POST", "repos/ryanspletzer/dotfiles/pulls"),
        *("-f", "title=chore: x", "-f", "head=chore/x", "-f", "base=main"),
        *("-f", "body=Body.", "--jq", ".html_url"),
    ]


def test_create_pr_raises_other_failures(rest: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub(monkeypatch, rest, (1, "HTTP 401: Bad credentials"))
    with pytest.raises(subprocess.CalledProcessError):
        rest.create_pr(Path("/repo"), "chore/x", "main", "chore: x", "Body.")
    assert len(calls) == 1

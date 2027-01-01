"""Tests for the release-date fallback to anonymous git.

Dates are read from real repositories built in a temporary directory and
fetched over file://; gh is stubbed. No network.
"""

import importlib.util
import os
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "plugins/dep-hygiene/skills"
SCRIPT = SKILLS / "merge-dependabot-prs/scripts/merge_dependabot_prs.py"

COMMITTED = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TAGGED = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
GIT_TAG = datetime(2026, 10, 25, tzinfo=UTC)


@pytest.fixture(scope="module")
def merge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("merge_dependabot_prs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def check(merge: ModuleType) -> Iterator[ModuleType]:
    """The triage module as the merge script imports it, with no dates cached."""
    merge.check.release_date.cache_clear()
    yield merge.check
    merge.check.release_date.cache_clear()


def git(repo: Path, *args: str, date: datetime = COMMITTED) -> str:
    stamp = date.isoformat()
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
    }
    command = ["git", "-C", str(repo), *args]
    return subprocess.run(
        command, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A repository with an annotated, a backdated annotated, and a lightweight tag."""
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "uploadpack.allowFilter", "true")
    git(tmp_path, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(tmp_path, "commit", "--quiet", "--allow-empty", "-m", "one")
    git(tmp_path, "tag", "-a", "v1.0.0", "-m", "v1.0.0", date=TAGGED)
    git(tmp_path, "tag", "-a", "v1.0.1", "-m", "v1.0.1", date=COMMITTED - timedelta(days=90))
    git(tmp_path, "tag", "v1.0.2")
    return tmp_path


class TestGitDate:
    @pytest.mark.parametrize(
        ("tag", "expected"),
        [("v1.0.0", TAGGED), ("v1.0.1", COMMITTED), ("v1.0.2", COMMITTED)],
        ids=["tagged-later", "tagger-backdated", "lightweight"],
    )
    def test_later_of_tagger_and_committer_date(
        self, check: ModuleType, remote: Path, tag: str, expected: datetime
    ) -> None:
        assert check.git_date(remote.as_uri(), f"refs/tags/{tag}") == expected

    def test_commit_by_full_sha(self, check: ModuleType, remote: Path) -> None:
        assert check.git_date(remote.as_uri(), git(remote, "rev-parse", "HEAD")) == COMMITTED

    def test_missing_tag_is_none(self, check: ModuleType, remote: Path) -> None:
        assert check.git_date(remote.as_uri(), "refs/tags/v9") is None

    def test_missing_repo_is_none(self, check: ModuleType, tmp_path: Path) -> None:
        assert check.git_date((tmp_path / "nope").as_uri(), "refs/tags/v1") is None

    @pytest.mark.parametrize(
        "error", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 60)]
    )
    def test_git_that_cannot_run_is_none(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        def fail(*args: object, **kwargs: object) -> None:
            raise error

        monkeypatch.setattr(check.subprocess, "run", fail)
        assert check.git_date("https://github.com/acme/widget", "refs/tags/v1") is None


def refuse(check: ModuleType) -> Callable[[str], None]:
    def fake(path: str) -> None:
        raise check.GhLookupError("HTTP 403: not enabled for this session")

    return fake


def stub_git(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, dates: dict[str, datetime]
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake(url: str, ref: str) -> datetime | None:
        calls.append((url, ref))
        return dates.get(ref)

    monkeypatch.setattr(check, "git_date", fake)
    return calls


class TestReleaseDateFallback:
    def test_refused_api_uses_the_git_tag(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "run_gh_rest", refuse(check))
        calls = stub_git(check, monkeypatch, {"refs/tags/v1.0.0": GIT_TAG})
        assert check.release_date("acme/widget", "1.0.0") == (GIT_TAG, "git-tag")
        assert calls == [("https://github.com/acme/widget", "refs/tags/v1.0.0")]

    def test_tag_without_a_v_is_tried_next(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "run_gh_rest", refuse(check))
        stub_git(check, monkeypatch, {"refs/tags/1.0.0": GIT_TAG})
        assert check.release_date("acme/widget", "1.0.0") == (GIT_TAG, "git-tag")

    def test_not_found_over_the_api_does_not_reach_git(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "run_gh_rest", lambda path: None)
        calls = stub_git(check, monkeypatch, {})
        assert check.release_date("acme/widget", "1.0.0") is None
        assert calls == []

    @pytest.mark.parametrize(
        ("tag_dates", "expected"),
        [
            ({"refs/tags/v1.0.0": GIT_TAG}, "github-api"),
            # Nothing dates the tag itself, so the age stays unknown.
            ({}, None),
        ],
    )
    def test_a_known_publication_date_is_kept_when_the_commit_call_fails(
        self,
        check: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tag_dates: dict[str, datetime],
        expected: str | None,
    ) -> None:
        def fake(path: str) -> dict[str, Any]:
            if "/releases/" in path:
                return {"published_at": "2026-10-31T00:00:00Z"}
            raise check.GhLookupError("HTTP 403: rate limited")

        monkeypatch.setattr(check, "run_gh_rest", fake)
        stub_git(check, monkeypatch, tag_dates)
        found = check.release_date("acme/widget", "1.0.0")
        published = datetime(2026, 10, 31, tzinfo=UTC)
        assert found == ((published, expected) if expected else None)

    def test_sha_version(self, check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(check, "run_gh_rest", refuse(check))
        sha = "a" * 40
        calls = stub_git(check, monkeypatch, {sha: COMMITTED})
        assert check.release_date("acme/widget", sha) == (COMMITTED, "git-commit")
        # Git cannot fetch an abbreviated SHA, and would read it as a branch name.
        assert check.release_date("acme/widget", sha[:7]) is None
        assert len(calls) == 1

    def test_version_that_would_alter_the_refspec_is_not_fetched(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "run_gh_rest", refuse(check))
        calls = stub_git(check, monkeypatch, {})
        assert check.release_date("acme/widget", "1:refs/heads/x") is None
        assert check.release_date("acme/widget", "1.*") is None
        assert calls == []


def make_pr(**overrides: object) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "repository": {"nameWithOwner": "ryanspletzer/dotfiles"},
        "number": 7,
        "title": "ci: bump acme/widget from 1.0.0 to 1.0.1",
        "url": "https://github.com/ryanspletzer/dotfiles/pull/7",
        "isDraft": False,
        "createdAt": "2026-10-26T00:00:00Z",
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": None,
        "baseRefName": "main",
        "headRefName": "dependabot/github_actions/acme/widget-1.0.1",
        "body": "Bumps [acme/widget](https://github.com/acme/widget) from 1.0.0 to 1.0.1.",
        "commits": {"nodes": []},
    }
    pr.update(overrides)
    return pr


NOTE = "note: acme/widget 1.0.1 dated 2026-10-25 from the git tag; release publication date unknown"


@pytest.mark.parametrize(
    ("age_days", "verdict"), [(10, "READY"), (1, "COOLING_DOWN")], ids=["old", "new"]
)
def test_both_reports_say_the_date_came_from_git(
    merge: ModuleType,
    check: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    age_days: int,
    verdict: str,
) -> None:
    monkeypatch.setattr(check, "run_gh_rest", refuse(check))
    stub_git(check, monkeypatch, {"refs/tags/v1.0.1": GIT_TAG})
    monkeypatch.setattr(merge, "allowed_merge_methods", lambda repo: ["merge"])

    report = check.build_report(make_pr(), 3, GIT_TAG + timedelta(days=age_days))
    assert report["verdict"] == verdict
    assert [found["source"] for found in report["git_dates"]] == ["git-tag"]

    check.print_human_report([report], "ryanspletzer")
    assert NOTE in capsys.readouterr().out
    merge.print_human_report(merge.process([report], "auto", True), "ryanspletzer", True)
    assert NOTE in capsys.readouterr().out


def test_no_date_from_git_either_fails_closed(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "run_gh_rest", refuse(check))
    stub_git(check, monkeypatch, {})
    report = check.build_report(make_pr(), 3, GIT_TAG + timedelta(days=99))
    assert report["verdict"] == "COOLING_DOWN"
    assert report["cooling_down"][0]["reason"] == "release date unknown"
    assert report["git_dates"] == []


def test_ungated_pr_looks_nothing_up(check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check, "release_date", lambda repo, version: pytest.fail("no lookup"))
    assert check.build_report(make_pr(), 0)["git_dates"] == []
    assert check.build_report(make_pr(headRefName="dependabot/uv/x-1"), 3)["git_dates"] == []

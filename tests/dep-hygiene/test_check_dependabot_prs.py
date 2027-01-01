"""Pure-logic tests for the Dependabot triage script's release-age gate.

Loads plugins/dep-hygiene/skills/check-dependabot-prs/scripts/check_dependabot_prs.py
by path and exercises body parsing, cool-down blocker computation (with the
release-date lookup monkeypatched), and verdict() precedence. No network.
"""

import importlib.util
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/check-dependabot-prs/scripts/check_dependabot_prs.py"

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_dependabot_prs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_pr(**overrides: object) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": None,
        "headRefName": "dependabot/github_actions/actions/checkout-5",
        "body": ("Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 5."),
        "commits": {"nodes": []},
    }
    pr.update(overrides)
    return pr


def api_date(check: ModuleType, days_ago: int) -> Any:
    return check.ReleaseDate(NOW - timedelta(days=days_ago), "github-api")


def failing_rollup() -> dict[str, Any]:
    return {
        "nodes": [
            {
                "commit": {
                    "statusCheckRollup": {
                        "state": "FAILURE",
                        "contexts": {
                            "nodes": [
                                {"__typename": "CheckRun", "name": "ci", "conclusion": "FAILURE"}
                            ]
                        },
                    }
                }
            }
        ]
    }


class TestParseUpdates:
    def test_grouped(self, check: ModuleType) -> None:
        body = (
            "Updates `actions/checkout` from 4.2.2 to 5.0.0\n"
            "Updates `astral-sh/setup-uv` from 6 to 7"
        )
        assert check.parse_updates(body) == [
            ("actions/checkout", "5.0.0"),
            ("astral-sh/setup-uv", "7"),
        ]

    def test_single_with_trailing_period(self, check: ModuleType) -> None:
        body = "Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 5."
        assert check.parse_updates(body) == [("actions/checkout", "5")]

    def test_subpath_action_uses_first_two_segments(self, check: ModuleType) -> None:
        body = "Updates `github/codeql-action/init` from 3 to 4"
        assert check.parse_updates(body) == [("github/codeql-action", "4")]

    def test_duplicates_collapsed(self, check: ModuleType) -> None:
        body = (
            "Updates `github/codeql-action/init` from 3 to 4\n"
            "Updates `github/codeql-action/analyze` from 3 to 4\n"
        )
        assert check.parse_updates(body) == [("github/codeql-action", "4")]

    def test_sha_versions(self, check: ModuleType) -> None:
        body = "Updates `foo/bar` from 1111111 to abcdef0123456789abcdef0123456789abcdef01"
        assert check.parse_updates(body) == [
            ("foo/bar", "abcdef0123456789abcdef0123456789abcdef01")
        ]

    @pytest.mark.parametrize("body", ["", None, "Nothing to see here"])
    def test_empty_body(self, check: ModuleType, body: str | None) -> None:
        assert check.parse_updates(body) == []


class TestCooldownBlockers:
    def test_old_enough(self, check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(check, "release_date", lambda repo, version: api_date(check, 10))
        assert check.cooldown_blockers(make_pr(), 3, NOW) == []

    def test_too_new(self, check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        released = NOW - timedelta(days=1)
        monkeypatch.setattr(check, "release_date", lambda repo, version: api_date(check, 1))
        blockers = check.cooldown_blockers(make_pr(), 3, NOW)
        assert len(blockers) == 1
        assert blockers[0]["dependency"] == "actions/checkout"
        assert blockers[0]["version"] == "5"
        assert blockers[0]["released_at"] == released.isoformat()
        assert blockers[0]["eligible_at"] == (released + timedelta(days=3)).isoformat()

    def test_unknown_date_fails_closed(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "release_date", lambda repo, version: None)
        blockers = check.cooldown_blockers(make_pr(), 3, NOW)
        assert len(blockers) == 1
        assert blockers[0]["released_at"] is None
        assert "unknown" in blockers[0]["reason"]

    def test_zero_parsed_updates_fails_closed(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "release_date", lambda repo, version: pytest.fail("no lookup"))
        blockers = check.cooldown_blockers(make_pr(body="no updates here"), 3, NOW)
        assert len(blockers) == 1
        assert blockers[0]["dependency"] is None

    def test_non_actions_pr_untouched(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "release_date", lambda repo, version: pytest.fail("no lookup"))
        pr = make_pr(headRefName="dependabot/uv/requests-2.0", body="")
        assert check.cooldown_blockers(pr, 3, NOW) == []

    def test_cooldown_zero_disables(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(check, "release_date", lambda repo, version: pytest.fail("no lookup"))
        assert check.cooldown_blockers(make_pr(body=""), 0, NOW) == []


class TestVerdict:
    BLOCKER = (
        {
            "dependency": "a/b",
            "version": "1",
            "released_at": None,
            "eligible_at": None,
            "reason": "release date unknown",
        },
    )

    def test_blocker_overrides_ready(self, check: ModuleType) -> None:
        assert check.verdict(make_pr(), self.BLOCKER) == ("COOLING_DOWN", [])

    def test_no_blockers_is_ready(self, check: ModuleType) -> None:
        assert check.verdict(make_pr()) == ("READY", [])

    def test_blocker_never_overrides_checks_failing(self, check: ModuleType) -> None:
        pr = make_pr(commits=failing_rollup())
        assert check.verdict(pr, self.BLOCKER) == ("CHECKS_FAILING", ["ci"])

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"isDraft": True}, "DRAFT"),
            ({"mergeable": "CONFLICTING"}, "CONFLICTS"),
            ({"reviewDecision": "CHANGES_REQUESTED"}, "CHANGES_REQUESTED"),
            ({"reviewDecision": "REVIEW_REQUIRED"}, "NEEDS_APPROVAL"),
            ({"mergeStateStatus": "BEHIND"}, "BEHIND_BASE"),
            ({"mergeable": "UNKNOWN"}, "UNKNOWN"),
        ],
    )
    def test_blocker_never_overrides_other_verdicts(
        self, check: ModuleType, overrides: dict[str, str | bool], expected: str
    ) -> None:
        assert check.verdict(make_pr(**overrides), self.BLOCKER)[0] == expected

    def test_precedence_places_cooling_down_before_ready(self, check: ModuleType) -> None:
        order = check.VERDICT_PRECEDENCE
        assert order[-2:] == ["COOLING_DOWN", "READY"]
        assert order[-3] == "UNKNOWN"


class TestParseUpdatesAnchoring:
    def test_quoted_release_notes_are_ignored(self, check: ModuleType) -> None:
        body = (
            "Updates `astral-sh/setup-uv` from 10.3.0 to 10.3.3\n"
            "<li>Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 5.</li>\n"
            "<p>Updates `evil/too-new` from 1 to 2</p>"
        )
        assert check.parse_updates(body) == [("astral-sh/setup-uv", "10.3.3")]


class TestLookupFailures:
    def test_not_found_is_none(self, check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        check.release_date.cache_clear()
        monkeypatch.setattr(check, "run_gh_rest", lambda path: None)
        assert check.release_date("nope/nope", "1.0.0") is None

    def test_failed_release_lookup_does_not_fall_back_to_commit_date(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check.release_date.cache_clear()

        def fake(path: str) -> dict[str, Any]:
            if "/releases/" in path:
                raise check.GhLookupError("HTTP 403: rate limited")
            return {"commit": {"committer": {"date": "2020-01-01T00:00:00Z"}}}

        monkeypatch.setattr(check, "run_gh_rest", fake)
        monkeypatch.setattr(check, "git_date", lambda url, ref: None)
        assert check.release_date("acme/widget", "1.0.0") is None
        check.release_date.cache_clear()

    def test_later_of_release_and_commit_date_wins(
        self, check: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check.release_date.cache_clear()

        def fake(path: str) -> dict[str, Any]:
            if "/releases/" in path:
                return {"published_at": "2026-10-28T14:35:19Z"}
            return {"commit": {"committer": {"date": "2026-10-25T00:00:00Z"}}}

        monkeypatch.setattr(check, "run_gh_rest", fake)
        assert check.release_date("acme/widget", "1.0.0") == (
            datetime(2026, 10, 28, 14, 35, 19, tzinfo=UTC),
            "github-api",
        )
        check.release_date.cache_clear()


# --- REST fallback, for sessions that refuse GitHub's GraphQL API ---------

REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API"


def rest_pull(**overrides: object) -> dict[str, Any]:
    pull: dict[str, Any] = {
        "number": 7,
        "title": "ci: bump actions/checkout from 4 to 5",
        "body": "Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 5.",
        "html_url": "https://github.com/ryanspletzer/dotfiles/pull/7",
        "draft": False,
        "created_at": "2026-10-01T00:00:00Z",
        "mergeable": True,
        "mergeable_state": "clean",
        "head": {"ref": "dependabot/github_actions/actions/checkout-5", "sha": "a" * 40},
        "base": {"ref": "main", "repo": {"full_name": "ryanspletzer/dotfiles"}},
    }
    pull.update(overrides)
    return pull


def run_(name: str, conclusion: str | None, status: str = "completed") -> dict[str, str | None]:
    return {"name": name, "status": status, "conclusion": conclusion}


class TestRestMapping:
    def verdict(
        self,
        check: ModuleType,
        pull: dict[str, Any] | None = None,
        runs: Sequence[dict[str, str | None]] = (),
        statuses: Sequence[dict[str, str]] = (),
        reviews: Sequence[dict[str, str]] = (),
    ) -> tuple[str, list[str]]:
        node = check.pr_from_rest(pull or rest_pull(), list(runs), list(statuses), list(reviews))
        return check.verdict(node)

    def test_clean_pull_with_passing_checks_is_ready(self, check: ModuleType) -> None:
        runs = [run_("ci", "success"), run_("opt", "skipped")]
        assert self.verdict(check, runs=runs) == ("READY", [])

    def test_no_checks_is_ready(self, check: ModuleType) -> None:
        node = check.pr_from_rest(rest_pull(), [], [], [])
        assert check.rollup_state(node) is None
        assert check.verdict(node) == ("READY", [])

    def test_failing_run_and_status_are_named(self, check: ModuleType) -> None:
        runs = [run_("lint", "failure"), run_("ok", "success")]
        statuses = [{"context": "ext", "state": "error"}]
        assert self.verdict(check, runs=runs, statuses=statuses) == (
            "CHECKS_FAILING",
            ["lint", "ext"],
        )

    def test_unfinished_run_is_pending(self, check: ModuleType) -> None:
        runs = [run_("slow", None, status="in_progress")]
        assert self.verdict(check, runs=runs) == ("CHECKS_PENDING", [])

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"draft": True}, "DRAFT"),
            ({"mergeable": False, "mergeable_state": "dirty"}, "CONFLICTS"),
            ({"mergeable_state": "behind"}, "BEHIND_BASE"),
            ({"mergeable": None, "mergeable_state": "unknown"}, "UNKNOWN"),
            ({"mergeable_state": "blocked"}, "NEEDS_APPROVAL"),
        ],
    )
    def test_pull_states(
        self, check: ModuleType, overrides: dict[str, str | bool | None], expected: str
    ) -> None:
        assert self.verdict(check, pull=rest_pull(**overrides))[0] == expected

    def test_latest_review_per_person_decides(self, check: ModuleType) -> None:
        changes = {"login": "a", "state": "CHANGES_REQUESTED"}
        approved = {"login": "a", "state": "APPROVED"}
        comment = {"login": "a", "state": "COMMENTED"}
        assert self.verdict(check, reviews=[approved, changes, comment])[0] == "CHANGES_REQUESTED"
        assert self.verdict(check, reviews=[changes, approved])[0] == "READY"


def test_refused_search_is_done_over_rest(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import subprocess

    calls = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[:3] == ["gh", "api", "graphql"]:
            return subprocess.CompletedProcess(command, 1, "", REFUSAL)
        listing = "https://api.github.com/repos/ryanspletzer/dotfiles 7\n"
        return subprocess.CompletedProcess(command, 0, listing, "")

    def fake_rest(path: str, jq: str | None = None) -> dict[str, Any]:
        if path.endswith("/pulls/7"):
            return rest_pull()
        if "/check-runs" in path:
            return {"check_runs": [run_("ci", "success")]}
        if "/status" in path:
            return {"statuses": []}
        assert path.endswith("/pulls/7/reviews?per_page=100")
        return json.loads('{"reviews": []}')

    monkeypatch.setattr(check, "_rest_only", False)
    monkeypatch.setattr(check.subprocess, "run", fake_run)
    monkeypatch.setattr(check, "run_gh_rest", fake_rest)
    [pr] = check.search_dependabot_prs("ryanspletzer")
    assert pr["repository"]["nameWithOwner"] == "ryanspletzer/dotfiles"
    assert check.verdict(pr) == ("READY", [])
    assert calls[1][:6] == ["gh", "api", "--paginate", "--method", "GET", "search/issues"]
    # Later reads skip GraphQL: no second refused call.
    assert check.fetch_pr("ryanspletzer", "dotfiles", 7)["number"] == 7
    assert len(calls) == 2

"""Pure-logic tests for the merge skill's script.

Loads plugins/pr-flow/skills/merge-pr/scripts/merge_pr.py by path and exercises URL
parsing, readiness reasons, method selection, branch-deletion policy, remote
matching, merge argv construction, and post-merge classification. The local
sync runs real git against a local bare origin in a temp directory. No network.
"""

import argparse
import importlib.util
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/merge-pr/scripts/merge_pr.py"

URL = "https://github.com/ryanspletzer/dotfiles/pull/7"


@pytest.fixture(scope="module")
def mp() -> ModuleType:
    spec = importlib.util.spec_from_file_location("merge_pr", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_pr(**overrides: object) -> dict[str, Any]:
    pr = {
        "number": 7,
        "title": "feat: thing",
        "url": URL,
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": None,
        "baseRefName": "main",
        "headRefName": "feat/thing",
        "headRepositoryOwner": {"login": "ryanspletzer"},
        "isCrossRepository": False,
    }
    pr.update(overrides)
    return pr


def check(name: str, bucket: str) -> dict[str, str]:
    return {"name": name, "bucket": bucket}


def test_parse_repo_from_url(mp: ModuleType) -> None:
    assert mp.parse_repo_from_url(URL) == "ryanspletzer/dotfiles"
    assert mp.parse_repo_from_url("https://github.com/o/n/pull/3/files") == "o/n"
    assert mp.parse_repo_from_url("not a url") is None


def test_ready_pr_has_no_reasons(mp: ModuleType) -> None:
    assert (
        mp.readiness_reasons(make_pr(), [check("ci", "pass"), check("s", "skipping")], False) == []
    )


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"state": "MERGED"}, "MERGED"),
        ({"state": "CLOSED"}, "CLOSED"),
        ({"isDraft": True}, "draft"),
        ({"mergeable": "CONFLICTING"}, "conflicts"),
        ({"mergeable": "UNKNOWN"}, "UNKNOWN"),
        ({"mergeStateStatus": "BEHIND"}, "behind its base"),
        ({"reviewDecision": "CHANGES_REQUESTED"}, "changes were requested"),
        ({"reviewDecision": "REVIEW_REQUIRED"}, "review is required"),
    ],
)
def test_each_condition_blocks(mp: ModuleType, overrides: dict[str, object], fragment: str) -> None:
    reasons = mp.readiness_reasons(make_pr(**overrides), [], False)
    assert len(reasons) == 1
    assert fragment in reasons[0]


def test_failed_and_cancelled_checks_block_with_names(mp: ModuleType) -> None:
    checks = [check("lint", "fail"), check("test", "cancel"), check("ok", "pass")]
    reasons = mp.readiness_reasons(make_pr(), checks, False)
    assert len(reasons) == 1
    assert "lint" in reasons[0]
    assert "test" in reasons[0]
    assert "ok" not in reasons[0]


def test_every_reason_is_listed(mp: ModuleType) -> None:
    pr = make_pr(isDraft=True, mergeable="CONFLICTING")
    assert len(mp.readiness_reasons(pr, [check("x", "fail")], False)) == 3


def test_pending_checks_are_not_readiness_reasons(mp: ModuleType) -> None:
    checks = [check("slow", "pending")]
    assert mp.readiness_reasons(make_pr(), checks, False) == []
    assert mp.pending_check_names(checks) == ["slow"]


def test_auto_ignores_review_required_but_not_other_blockers(mp: ModuleType) -> None:
    pr = make_pr(reviewDecision="REVIEW_REQUIRED")
    assert mp.readiness_reasons(pr, [], True) == []
    assert mp.readiness_reasons(make_pr(reviewDecision="CHANGES_REQUESTED"), [], True)
    assert mp.readiness_reasons(make_pr(isDraft=True), [], True)
    assert mp.readiness_reasons(make_pr(), [check("x", "fail")], True)


def test_own_repo_forces_merge(mp: ModuleType) -> None:
    assert mp.choose_method("RyanSpletzer", "ryanspletzer", "auto", ["merge", "squash"]) == (
        "merge",
        None,
    )
    assert (
        mp.choose_method("ryanspletzer", "ryanspletzer", "merge", ["squash", "merge"])[0] == "merge"
    )


def test_own_repo_refuses_squash_and_rebase(mp: ModuleType) -> None:
    for requested in ("squash", "rebase"):
        method, reason = mp.choose_method(
            "ryanspletzer", "ryanspletzer", requested, ["merge", "squash"]
        )
        assert method is None
        assert reason


def test_own_repo_without_merge_commits_is_blocked(mp: ModuleType) -> None:
    method, reason = mp.choose_method("ryanspletzer", "ryanspletzer", "auto", ["squash"])
    assert method is None
    assert reason


def test_foreign_repo_auto_preference_order(mp: ModuleType) -> None:
    pick = mp.choose_method
    assert pick("other", "me", "auto", ["merge", "squash", "rebase"]) == ("merge", None)
    assert pick("other", "me", "auto", ["squash", "rebase"]) == ("squash", None)
    assert pick("other", "me", "auto", ["rebase"]) == ("rebase", None)


def test_foreign_repo_explicit_method(mp: ModuleType) -> None:
    assert mp.choose_method("other", "me", "squash", ["merge", "squash"]) == ("squash", None)
    method, reason = mp.choose_method("other", "me", "rebase", ["merge", "squash"])
    assert method is None
    assert reason


def test_no_method_allowed(mp: ModuleType) -> None:
    method, reason = mp.choose_method("other", "me", "auto", [])
    assert method is None
    assert reason


def test_allowed_methods_from_settings(mp: ModuleType) -> None:
    settings = {"allow_merge_commit": False, "allow_squash_merge": True, "allow_rebase_merge": True}
    assert mp.allowed_methods(settings) == ["squash", "rebase"]


def test_delete_branch_default_and_keep(mp: ModuleType) -> None:
    assert mp.should_delete_branch(make_pr(), "ryanspletzer", False) is True
    assert mp.should_delete_branch(make_pr(), "ryanspletzer", True) is False


@pytest.mark.parametrize("branch", ["main", "master", "develop", "dev", "release/1.0", "release-2"])
def test_long_lived_branches_are_kept(mp: ModuleType, branch: str) -> None:
    assert mp.should_delete_branch(make_pr(headRefName=branch), "ryanspletzer", False) is False


def test_foreign_fork_branch_is_kept(mp: ModuleType) -> None:
    pr = make_pr(isCrossRepository=True, headRepositoryOwner={"login": "someone"})
    assert mp.should_delete_branch(pr, "ryanspletzer", False) is False


def test_own_fork_branch_is_deleted(mp: ModuleType) -> None:
    pr = make_pr(isCrossRepository=True, headRepositoryOwner={"login": "RyanSpletzer"})
    assert mp.should_delete_branch(pr, "ryanspletzer", False) is True


def test_remotes_match_ssh_and_https(mp: ModuleType) -> None:
    ssh = "origin\tgit@github.com:RyanSpletzer/Dotfiles.git (fetch)\n"
    https = "origin\thttps://github.com/ryanspletzer/dotfiles (fetch)\n"
    https_git = "up\thttps://github.com/ryanspletzer/dotfiles.git (push)\n"
    for text in (ssh, https, https_git):
        assert mp.remotes_match(text, "ryanspletzer/dotfiles")


def test_remotes_do_not_match_other_repos(mp: ModuleType) -> None:
    text = (
        "origin\tgit@github.com:ryanspletzer/other.git (fetch)\n"
        "origin\thttps://example.com/x/y (fetch)\n"
    )
    assert not mp.remotes_match(text, "ryanspletzer/dotfiles")
    assert not mp.remotes_match("", "ryanspletzer/dotfiles")


def test_merge_argv_never_has_admin(mp: ModuleType) -> None:
    for method in ("merge", "squash", "rebase"):
        for auto in (False, True):
            for delete in (False, True):
                argv = mp.build_merge_argv(URL, method, auto, delete)
                assert "--admin" not in argv
                assert argv[:4] == ["gh", "pr", "merge", URL]
                assert f"--{method}" in argv


def test_merge_argv_auto_only_when_requested(mp: ModuleType) -> None:
    assert "--auto" not in mp.build_merge_argv(URL, "merge", False, True)
    assert "--auto" in mp.build_merge_argv(URL, "merge", True, True)
    assert "--delete-branch" in mp.build_merge_argv(URL, "merge", False, True)
    assert "--delete-branch" not in mp.build_merge_argv(URL, "merge", False, False)


def test_classify_merged_short_sha(mp: ModuleType) -> None:
    view = {"state": "MERGED", "mergeCommit": {"oid": "abcdef1234567"}}
    assert mp.classify_verification(view, False, 0, "") == ("MERGED", "abcdef1", [], None)


def test_classify_merged_despite_nonzero_exit_keeps_stderr_note(mp: ModuleType) -> None:
    view = {"state": "MERGED", "mergeCommit": {"oid": "abcdef1234567"}}
    outcome, _, notes, error = mp.classify_verification(view, False, 1, "cleanup failed")
    assert outcome == "MERGED"
    assert error is None
    assert "cleanup failed" in notes[0]


def test_classify_queued_requires_auto_and_request(mp: ModuleType) -> None:
    view = {"state": "OPEN", "autoMergeRequest": {"enabledAt": "x"}}
    assert mp.classify_verification(view, True, 0, "")[0] == "QUEUED"
    assert mp.classify_verification(view, False, 0, "")[0] == "FAILED"
    assert (
        mp.classify_verification({"state": "OPEN", "autoMergeRequest": None}, True, 0, "")[0]
        == "FAILED"
    )


def test_classify_failed_carries_stderr_verbatim(mp: ModuleType) -> None:
    outcome, _, _, error = mp.classify_verification({"state": "OPEN"}, False, 1, "boom: nope")
    assert outcome == "FAILED"
    assert error == "boom: nope"


def test_exit_codes(mp: ModuleType) -> None:
    assert mp.EXIT_CODES["BLOCKED"] == 2
    assert mp.EXIT_CODES["FAILED"] == 1
    for name in ("MERGED", "QUEUED", "WOULD_MERGE", "WOULD_QUEUE"):
        assert mp.EXIT_CODES[name] == 0


def _args(mp: ModuleType, *argv: str) -> argparse.Namespace:
    return mp.parse_args(list(argv))


def _runner(
    outcomes: dict[str, str],
) -> tuple[Callable[[argparse.Namespace], dict[str, Any]], list[str]]:
    seen = []

    def fake(args: argparse.Namespace) -> dict[str, Any]:
        seen.append(args.target)
        return {"outcome": outcomes[args.target], "notes": []}

    return fake, seen


def test_no_target_runs_once_for_current_branch(mp: ModuleType) -> None:
    fake, seen = _runner({"": "MERGED"})
    results = mp.run_all(_args(mp), fake)
    assert seen == [""]
    assert [r["outcome"] for r in results] == ["MERGED"]


def test_targets_run_in_order_and_dedupe(mp: ModuleType) -> None:
    fake, seen = _runner({"91": "MERGED", "92": "MERGED"})
    mp.run_all(_args(mp, "91", "92", "91"), fake)
    assert seen == ["91", "92"]


def test_run_stops_at_first_blocked_or_failed(mp: ModuleType) -> None:
    fake, seen = _runner({"91": "MERGED", "92": "BLOCKED", "93": "MERGED"})
    results = mp.run_all(_args(mp, "91", "92", "93"), fake)
    assert seen == ["91", "92"]
    assert [r["outcome"] for r in results] == ["MERGED", "BLOCKED", "NOT_ATTEMPTED"]
    assert "93" in results[2]["notes"][0]


def test_dry_run_evaluates_every_target(mp: ModuleType) -> None:
    fake, seen = _runner({"91": "BLOCKED", "92": "WOULD_MERGE"})
    results = mp.run_all(_args(mp, "--dry-run", "91", "92"), fake)
    assert seen == ["91", "92"]
    assert [r["outcome"] for r in results] == ["BLOCKED", "WOULD_MERGE"]


def test_overall_exit_code(mp: ModuleType) -> None:
    assert mp.overall_exit_code(["MERGED", "QUEUED"]) == 0
    assert mp.overall_exit_code(["MERGED", "BLOCKED", "NOT_ATTEMPTED"]) == 2
    assert mp.overall_exit_code(["MERGED", "FAILED", "NOT_ATTEMPTED"]) == 1


# --- REST fallback, for sessions that refuse GitHub's GraphQL API ---------

REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API"
SHA = "a" * 40


def rest_pull(**overrides: object) -> dict[str, Any]:
    repo = {"full_name": "ryanspletzer/dotfiles", "owner": {"login": "ryanspletzer"}}
    pull = {
        "number": 7,
        "title": "feat: thing",
        "html_url": URL,
        "state": "open",
        "draft": False,
        "merged": False,
        "mergeable": True,
        "mergeable_state": "clean",
        "merged_at": None,
        "merge_commit_sha": None,
        "auto_merge": None,
        "base": {"ref": "main", "repo": repo},
        "head": {"ref": "feat/thing", "sha": SHA, "repo": repo},
    }
    pull.update(overrides)
    return pull


def test_graphql_refusal_is_recognised(mp: ModuleType) -> None:
    assert mp.graphql_refused(REFUSAL)
    assert not mp.graphql_refused("HTTP 403: Resource not accessible by integration")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/ryanspletzer/dotfiles.git",
        "git@github.com:ryanspletzer/dotfiles.git",
        "http://local_proxy@127.0.0.1:41234/git/ryanspletzer/dotfiles\n",
    ],
)
def test_repo_from_remote_url(mp: ModuleType, url: str) -> None:
    assert mp.repo_from_remote_url(url) == "ryanspletzer/dotfiles"


def test_pr_from_rest_matches_the_gh_view_shape(mp: ModuleType) -> None:
    pr = mp.pr_from_rest(rest_pull())
    assert {k: pr[k] for k in make_pr()} == make_pr()
    assert pr["headRefOid"] == SHA
    assert mp.readiness_reasons(pr, [], False) == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"draft": True, "mergeable_state": "draft"}, "draft"),
        ({"mergeable": False, "mergeable_state": "dirty"}, "conflicts"),
        ({"mergeable": None, "mergeable_state": "unknown"}, "UNKNOWN"),
        ({"mergeable_state": "behind"}, "behind its base"),
        ({"state": "closed", "mergeable": None}, "CLOSED"),
        ({"state": "closed", "merged": True, "mergeable": None}, "MERGED"),
    ],
)
def test_rest_pull_conditions_block(
    mp: ModuleType, overrides: dict[str, object], fragment: str
) -> None:
    reasons = mp.readiness_reasons(mp.pr_from_rest(rest_pull(**overrides)), [], False)
    assert len(reasons) == 1
    assert fragment in reasons[0]


def test_pr_from_rest_fork_with_deleted_head_repo(mp: ModuleType) -> None:
    pr = mp.pr_from_rest(rest_pull(head={"ref": "x", "sha": SHA, "repo": None}))
    assert pr["isCrossRepository"] is True
    assert mp.should_delete_branch(pr, "ryanspletzer", False) is False


def test_checks_from_rest_buckets(mp: ModuleType) -> None:
    runs = [
        {"name": "lint", "status": "completed", "conclusion": "success", "html_url": "u"},
        {"name": "test", "status": "completed", "conclusion": "failure"},
        {"name": "old", "status": "completed", "conclusion": "cancelled"},
        {"name": "opt", "status": "completed", "conclusion": "skipped"},
        {"name": "slow", "status": "in_progress", "conclusion": None},
    ]
    statuses = [{"context": "ext", "state": "pending"}, {"context": "ext2", "state": "error"}]
    checks = mp.checks_from_rest(runs, statuses)
    assert [(c["name"], c["bucket"]) for c in checks] == [
        ("lint", "pass"),
        ("test", "fail"),
        ("old", "cancel"),
        ("opt", "skipping"),
        ("slow", "pending"),
        ("ext", "pending"),
        ("ext2", "fail"),
    ]
    assert checks[0]["link"] == "u"


def test_parse_json_stream(mp: ModuleType) -> None:
    assert mp.parse_json_stream('{"a": 1}\n{"a": 2}\n') == [{"a": 1}, {"a": 2}]
    assert mp.parse_json_stream("") == []


def test_pick_branch_pr_prefers_open(mp: ModuleType) -> None:
    pulls = [{"number": 9, "state": "closed"}, {"number": 8, "state": "open"}]
    assert mp.pick_branch_pr(pulls) == 8
    assert mp.pick_branch_pr(pulls[:1]) == 9
    assert mp.pick_branch_pr([]) is None


def test_rest_merge_argv_pins_the_head_and_never_bypasses(mp: ModuleType) -> None:
    argv = mp.build_rest_merge_argv("o/n", 7, "merge", SHA)
    assert argv[:5] == ["gh", "api", "--method", "PUT", "repos/o/n/pulls/7/merge"]
    assert "merge_method=merge" in argv
    assert f"sha={SHA}" in argv


def test_merge_state_from_rest(mp: ModuleType) -> None:
    merged = mp.merge_state_from_rest(
        rest_pull(state="closed", merged=True, merge_commit_sha="b" * 40)
    )
    assert mp.classify_verification(merged, False, 0, "")[:2] == ("MERGED", "b" * 7)
    still_open = mp.merge_state_from_rest(rest_pull())
    assert mp.classify_verification(still_open, False, 1, "not mergeable")[0] == "FAILED"


class Proc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


@pytest.fixture
def cloud(mp: ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A session whose gh refuses GraphQL and answers REST from a small table."""
    import json

    state = {"pull": rest_pull(), "calls": [], "runs": [], "merge": Proc(), "ready": Proc()}

    def fake_gh(args: list[str]) -> Proc:
        state["calls"].append(args)
        if args[0] != "api":
            return Proc(1, stderr=REFUSAL)
        path = next(a for a in args[1:] if a.startswith("repos/"))
        if "PUT" in args:
            if state["merge"].returncode == 0:
                state["pull"].update(state="closed", merged=True, merge_commit_sha="b" * 40)
            return state["merge"]
        if "DELETE" in args:
            return Proc()
        if "POST" in args:
            assert path.endswith("/pulls/7/ccr/ready_for_review")
            if state["ready"].returncode == 0:
                state["pull"].update(draft=False, mergeable_state="clean")
            return state["ready"]
        if path.endswith("/pulls/7"):
            return Proc(stdout=json.dumps(state["pull"]))
        if "/pulls?head=" in path:
            return Proc(stdout=json.dumps([{"number": 7, "state": "open"}]))
        if "/check-runs" in path:
            return Proc(stdout="\n".join(json.dumps(r) for r in state["runs"]))
        if path.endswith("/status?per_page=100"):
            return Proc(stdout=json.dumps({"statuses": []}))
        if path == "repos/ryanspletzer/dotfiles":
            settings = {"default_branch": "main", "allow_merge_commit": True}
            return Proc(stdout=json.dumps(settings))
        raise AssertionError(f"unexpected gh call: {args}")

    def fake_git(args: list[str]) -> Proc:
        if args[:2] == ["remote", "get-url"]:
            return Proc(stdout="http://local_proxy@127.0.0.1:41234/git/ryanspletzer/dotfiles\n")
        if args[0] == "symbolic-ref":
            return Proc(stdout="feat/thing\n")
        raise AssertionError(f"unexpected git call: {args}")

    monkeypatch.setattr(mp, "_rest_only", False)
    monkeypatch.setattr(mp, "run_gh", fake_gh)
    monkeypatch.setattr(mp, "run_git", fake_git)
    monkeypatch.setattr(mp.time, "sleep", lambda _: None)
    return state


def _run(mp: ModuleType, *argv: str) -> dict[str, Any]:
    args = mp.parse_args(["--no-sync", *argv])
    return mp.run_all(args)[0]


def test_refused_graphql_merges_the_current_branch_pr_over_rest(
    mp: ModuleType, cloud: dict[str, Any]
) -> None:
    result = _run(mp)
    assert result["outcome"] == "MERGED"
    assert result["method"] == "merge"
    assert result["merge_commit"] == "b" * 7
    assert result["notes"][0] == mp.REST_NOTE
    assert "deleted branch feat/thing on GitHub" in result["notes"]
    puts = [c for c in cloud["calls"] if "PUT" in c]
    assert len(puts) == 1
    assert f"sha={SHA}" in puts[0]
    # Only the first GraphQL-backed call is tried; the rest go straight to REST.
    assert len([c for c in cloud["calls"] if c[0] != "api"]) == 1


def test_rest_path_takes_a_number_and_a_url(mp: ModuleType, cloud: dict[str, Any]) -> None:
    assert _run(mp, "--dry-run", "7")["outcome"] == "WOULD_MERGE"
    result = _run(mp, "--dry-run", URL)
    assert result["outcome"] == "WOULD_MERGE"
    assert "repos/ryanspletzer/dotfiles/pulls/7/merge" in result["command"]
    assert not [c for c in cloud["calls"] if "PUT" in c or "DELETE" in c]


def test_rest_path_blocks_a_draft_without_merging(mp: ModuleType, cloud: dict[str, Any]) -> None:
    cloud["pull"].update(draft=True, mergeable_state="draft")
    result = _run(mp, "7")
    assert result["outcome"] == "BLOCKED"
    assert result["blockers"] == ["pull request is a draft"]
    assert not [c for c in cloud["calls"] if "PUT" in c]


def _draft(cloud: dict[str, Any]) -> None:
    cloud["pull"].update(draft=True, mergeable_state="draft")


def _posts(cloud: dict[str, Any]) -> list[list[str]]:
    return [c for c in cloud["calls"] if "POST" in c]


def test_ready_marks_a_draft_ready_then_merges(mp: ModuleType, cloud: dict[str, Any]) -> None:
    _draft(cloud)
    result = _run(mp, "--ready", "7")
    assert result["outcome"] == "MERGED"
    assert "marked ready for review" in result["notes"]
    writes = [c for c in cloud["calls"] if "POST" in c or "PUT" in c]
    assert ["POST" in c for c in writes] == [True, False]
    assert "repos/ryanspletzer/dotfiles/pulls/7/ccr/ready_for_review" in writes[0]


def test_ready_leaves_a_ready_pull_request_alone(mp: ModuleType, cloud: dict[str, Any]) -> None:
    assert _run(mp, "--ready", "7")["outcome"] == "MERGED"
    assert not _posts(cloud)


def test_ready_dry_run_changes_nothing(mp: ModuleType, cloud: dict[str, Any]) -> None:
    _draft(cloud)
    result = _run(mp, "--ready", "--dry-run", "7")
    assert result["outcome"] == "WOULD_MERGE"
    assert any("would mark it ready" in note for note in result["notes"])
    assert not _posts(cloud)


@pytest.mark.parametrize(
    ("run", "extra"),
    [
        ({"name": "lint", "status": "completed", "conclusion": "failure"}, []),
        ({"name": "slow", "status": "queued", "conclusion": None}, ["--no-wait"]),
    ],
)
def test_ready_leaves_an_otherwise_blocked_draft_a_draft(
    mp: ModuleType, cloud: dict[str, Any], run: dict[str, str | None], extra: list[str]
) -> None:
    _draft(cloud)
    cloud["runs"] = [run]
    result = _run(mp, "--ready", *extra, "7")
    assert result["outcome"] == "BLOCKED"
    assert mp.DRAFT_REASON in result["blockers"]
    assert any("left as a draft" in note for note in result["notes"])
    assert not _posts(cloud)


def test_ready_that_fails_is_failed_without_merging(mp: ModuleType, cloud: dict[str, Any]) -> None:
    _draft(cloud)
    cloud["ready"] = Proc(1, stderr="gh: Not Found (HTTP 404)")
    result = _run(mp, "--ready", "7")
    assert result["outcome"] == "FAILED"
    assert result["error"].endswith("gh: Not Found (HTTP 404)")
    assert not [c for c in cloud["calls"] if "PUT" in c]


def test_mark_ready_uses_gh_pr_ready_where_graphql_works(
    mp: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    monkeypatch.setattr(mp, "_rest_only", False)
    monkeypatch.setattr(mp, "run_gh", lambda args: calls.append(args) or Proc())
    mp.mark_ready("ryanspletzer/dotfiles", 7, URL)
    assert calls == [["pr", "ready", URL]]


def test_rest_path_blocks_failed_and_pending_checks(mp: ModuleType, cloud: dict[str, Any]) -> None:
    cloud["runs"] = [
        {"name": "lint", "status": "completed", "conclusion": "failure"},
        {"name": "slow", "status": "queued", "conclusion": None},
    ]
    result = _run(mp, "--no-wait", "7")
    assert result["outcome"] == "BLOCKED"
    assert any("failed checks: lint" in b for b in result["blockers"])
    assert any("pending: slow" in b for b in result["blockers"])


def test_rest_path_cannot_queue_auto_merge(mp: ModuleType, cloud: dict[str, Any]) -> None:
    result = _run(mp, "--auto", "7")
    assert result["outcome"] == "BLOCKED"
    assert any("GraphQL" in b for b in result["blockers"])
    assert not [c for c in cloud["calls"] if "PUT" in c]


def test_rest_merge_refused_by_github_is_failed_verbatim(
    mp: ModuleType, cloud: dict[str, Any]
) -> None:
    cloud["merge"] = Proc(1, stderr="gh: Pull Request is not mergeable (HTTP 405)")
    result = _run(mp, "7")
    assert result["outcome"] == "FAILED"
    assert result["error"] == "gh: Pull Request is not mergeable (HTTP 405)"
    assert not [c for c in cloud["calls"] if "DELETE" in c]


def test_other_gh_errors_do_not_switch_to_rest(
    mp: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mp, "_rest_only", False)
    monkeypatch.setattr(mp, "run_gh", lambda args: Proc(1, stderr="HTTP 401: Bad credentials"))
    pr, err = mp.read_pr("7")
    assert pr is None
    assert err == "HTTP 401: Bad credentials"
    assert mp.rest_mode() is False


# --- Local sync, with real git --------------------------------------------

HEAD = "feat/thing"


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def clone(mp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone of a local bare origin, on main, with a merged feat/thing branch."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    (tmp_path / "gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
    )
    git(tmp_path, "init", "--bare", "origin.git")
    git(tmp_path, "clone", "origin.git", "demo")
    path = tmp_path / "demo"
    git(path, "commit", "--allow-empty", "-m", "chore: start")
    git(path, "push", "-u", "origin", "main")
    git(path, "branch", HEAD)
    # A local path is not a GitHub URL, so say the remote is the PR's repo.
    monkeypatch.setattr(mp, "remotes_match", lambda text, repo: True)
    return path


def sync(mp: ModuleType, monkeypatch: pytest.MonkeyPatch, cwd: Path) -> list[dict[str, Any]]:
    monkeypatch.chdir(cwd)
    return mp.sync_local("ryanspletzer/demo", "main", HEAD)


def texts(log: list[dict[str, Any]]) -> list[str]:
    return [entry["text"] for entry in log]


def test_sync_on_the_head_branch_switches_pulls_and_deletes(
    mp: ModuleType, clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(clone, "switch", HEAD)
    log = sync(mp, monkeypatch, clone)
    assert [entry["ok"] for entry in log] == [True, True, True, True]
    assert texts(log)[0] == "git switch main"
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(clone, "branch", "--list", HEAD) == ""


def test_sync_in_a_worktree_leaves_the_base_another_worktree_holds(
    mp: ModuleType, clone: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    git(clone, "worktree", "add", str(linked), HEAD)
    log = sync(mp, monkeypatch, linked)

    assert all(entry["ok"] is not False for entry in log)
    base, branch, fetch = texts(log)
    assert base.startswith("main is checked out in the worktree at ")
    assert base.endswith(f"demo: left this checkout on {HEAD} and did not pull")
    assert branch.startswith(f"local branch {HEAD} is checked out in the worktree at ")
    assert branch.endswith("linked: left in place")
    assert fetch == "git fetch --prune"
    assert git(linked, "symbolic-ref", "--short", "HEAD") == HEAD
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "main"


def test_sync_on_the_base_keeps_a_head_branch_a_worktree_holds(
    mp: ModuleType, clone: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    git(clone, "worktree", "add", str(linked), HEAD)
    log = sync(mp, monkeypatch, clone)

    assert [entry["ok"] for entry in log] == [True, None, True]
    assert texts(log)[0] == "git pull --ff-only"
    assert texts(log)[1].endswith("linked: left in place")
    assert git(clone, "branch", "--list", HEAD) != ""


def test_sync_in_a_worktree_switches_to_a_base_no_worktree_holds(
    mp: ModuleType, clone: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    git(clone, "worktree", "add", str(linked), HEAD)
    git(clone, "switch", "--detach")
    log = sync(mp, monkeypatch, linked)

    assert [entry["ok"] for entry in log] == [True, True, True, True]
    assert git(linked, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(clone, "branch", "--list", HEAD) == ""


def test_branch_worktree_is_none_outside_a_repo(
    mp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    monkeypatch.chdir(tmp_path)
    assert mp.branch_worktree("main") is None
